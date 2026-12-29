#!/usr/bin/env python3
"""Podcast RSS checker, downloader, and converter for podcast-relay."""

import argparse
import base64
import calendar
import os
import sys
import re
import subprocess
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import urljoin
from mutagen.flac import Picture
from mutagen.oggopus import OggOpus
from PIL import Image
import feedparser
import yaml

# Add bin directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db import Database


def load_config(config_path: str) -> dict:
    with open(config_path, 'r') as f:
        return yaml.safe_load(f)


def sanitize_filename(title: str) -> str:
    """Convert a podcast title to a filesystem-safe filename."""
    # Replace invalid filesystem characters
    sanitized = re.sub(r'[<>:"/\\|?*]', '-', title)
    # Replace multiple spaces/dashes with single dash
    sanitized = re.sub(r'[\s-]+', ' ', sanitized).strip()
    # Replace spaces with underscores
    sanitized = sanitized.replace(' ', '_')
    # Limit length
    if len(sanitized) > 100:
        sanitized = sanitized[:100]
    return sanitized


def download_file(url: str, dest_path: str) -> bool:
    """Download a file from URL to destination path."""
    try:
        result = subprocess.run(
            ['curl', '-L', '-o', dest_path, url],
            capture_output=True,
            timeout=300
        )
        return result.returncode == 0
    except subprocess.TimeoutExpired:
        return False


def get_cover_url(entry: dict, feed: dict) -> Optional[str]:
    for source in (entry, feed):
        image = source.get('itunes_image') or source.get('image')
        if isinstance(image, str) and image:
            return image
        if isinstance(image, dict):
            url = image.get('href') or image.get('url')
            if isinstance(url, str) and url:
                return url
        thumbnails = source.get('media_thumbnail')
        if isinstance(thumbnails, list) and thumbnails:
            thumbnail = thumbnails[0]
            if isinstance(thumbnail, dict):
                url = thumbnail.get('url')
                if isinstance(url, str) and url:
                    return url
    return None


def embed_cover_art(output_path: str, cover_path: str) -> None:
    with Image.open(cover_path) as image:
        mime_type = Image.MIME.get(image.format, 'image/jpeg')
        width, height = image.size
        depth = 8 if image.mode in ('1', 'L', 'P') else 24

    with open(cover_path, 'rb') as file:
        data = file.read()

    picture = Picture()
    picture.type = 3
    picture.mime = mime_type
    picture.width = width
    picture.height = height
    picture.depth = depth
    picture.data = data
    picture.desc = 'Cover (front)'

    audio = OggOpus(output_path)
    audio['metadata_block_picture'] = [base64.b64encode(picture.write()).decode('ascii')]
    audio.save()


def convert_to_opus(input_path: str, output_path: str, config: dict) -> bool:
    """Convert audio file to Opus format using ffmpeg."""
    podcast_config = config.get('podcast', {})
    bitrate = podcast_config.get('opus_bitrate', '16k')
    sample_rate = podcast_config.get('opus_sample_rate', '16000')
    channels = podcast_config.get('opus_channels', '1')
    
    cmd = [
        'ffmpeg',
        '-i', input_path,
        '-acodec', 'libopus',
        '-b:a', bitrate,
        '-ar', str(sample_rate),
        '-ac', str(channels),
        '-y',  # Overwrite output
        output_path
    ]
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            timeout=600,
            # Run at low priority
            preexec_fn=lambda: os.nice(19)
        )
        return result.returncode == 0
    except subprocess.TimeoutExpired:
        return False


def is_recent_entry(entry: dict, now: datetime, recency_days: int) -> bool:
    for key in ('published_parsed', 'updated_parsed', 'created_parsed'):
        parsed = entry.get(key)
        if not parsed:
            continue
        try:
            published = datetime.fromtimestamp(calendar.timegm(parsed), tz=timezone.utc)
        except (TypeError, ValueError, OverflowError):
            continue
        return published >= now - timedelta(days=recency_days)
    return True


def process_feed(feed_url: str, db: Database, config: dict, download_state: Optional[dict] = None) -> int:
    """Process a single RSS feed: check for new episodes, download and convert."""
    if download_state is None:
        download_state = {}
    download_state.setdefault('download_attempts', 0)
    now = download_state.setdefault('now', datetime.now(timezone.utc))
    podcast_config = config.get('podcast', {})
    max_downloads = podcast_config.get('max_downloads_per_check')
    recency_days = podcast_config.get('recency_days')
    if max_downloads is not None and download_state['download_attempts'] >= max_downloads:
        print(f"  Total download limit reached ({max_downloads} overall)")
        return 0

    print(f"Processing feed: {feed_url}")
    
    try:
        feed = feedparser.parse(feed_url)
    except Exception as e:
        print(f"  Error parsing feed: {e}")
        return 0
    
    feed_title = feed.feed.get('title', feed_url)
    
    # Add or get feed in database
    conn = db.get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM feeds WHERE url = ?", (feed_url,))
    row = cursor.fetchone()
    if row:
        feed_id = row[0]
    else:
        feed_id = db.add_feed(feed_url, feed_title)
    conn.close()
    
    processed = 0
    
    for entry in feed.entries:
        if recency_days is not None and not is_recent_entry(entry, now, recency_days):
            continue
        guid = entry.get('id', entry.get('link', ''))
        title = entry.get('title', 'Untitled')
        download_url = entry.get('enclosures', [{}])[0].get('href', '') if entry.get('enclosures') else entry.get('link', '')
        
        if not download_url:
            continue
        
        # Check if episode already exists
        conn = db.get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM episodes WHERE guid = ?", (guid,))
        if cursor.fetchone():
            conn.close()
            continue
        conn.close()
        
        if max_downloads is not None and download_state['download_attempts'] >= max_downloads:
            print(f"  Total download limit reached ({max_downloads} overall)")
            break

        cover_url = get_cover_url(entry, feed.feed)
        if cover_url:
            cover_url = urljoin(feed_url, cover_url)

        # Add episode to database
        episode_id = db.add_episode(feed_id, guid, title, download_url, cover_url)
        download_state['download_attempts'] += 1
        print(f"  New episode: {title}")
        
        # Generate local filename from title
        safe_title = sanitize_filename(title)
        raw_ext = os.path.splitext(download_url)[1] or '.audio'
        raw_filename = f"{safe_title}{raw_ext}"
        opus_filename = f"{safe_title}.opus"
        
        raw_path = os.path.join(config['data_dir'], 'podcasts', 'raw', raw_filename)
        opus_path = os.path.join(config['data_dir'], 'podcasts', opus_filename)
        
        # Ensure directories exist
        os.makedirs(os.path.dirname(raw_path), exist_ok=True)
        
        # Download
        print(f"    Downloading...")
        if not download_file(download_url, raw_path):
            print(f"    Download failed")
            db.update_episode_status(episode_id, 'download_failed')
            continue
        
        db.update_episode_status(episode_id, 'downloaded')
        
        cover_path = None
        cover_ready = False
        try:
            if cover_url:
                cover_path = raw_path + '.cover'
                cover_ready = download_file(cover_url, cover_path)
                if not cover_ready:
                    print("    Cover download failed; continuing without cover")

            print("    Converting to Opus...")
            if not convert_to_opus(raw_path, opus_path, config):
                print("    Conversion failed")
                db.update_episode_status(episode_id, 'conversion_failed')
                continue

            if cover_ready:
                try:
                    embed_cover_art(opus_path, cover_path)
                    print("    Cover embedded")
                except Exception as e:
                    print(f"    Cover embedding failed: {e}")

            os.remove(raw_path)
            db.update_episode_status(episode_id, 'converted', opus_path)
            print(f"    Done: {opus_filename}")
            processed += 1
        finally:
            if cover_path and os.path.exists(cover_path):
                os.remove(cover_path)
    
    db.update_feed_checked(feed_id)
    return processed


def cmd_check(args):
    """Check all feeds for new episodes."""
    config = load_config(args.config)
    db = Database(config['db_path'])
    
    feeds = db.get_feeds()
    if not feeds:
        print("No feeds configured. Add feeds with: podcast-cli.py add-feed <url>")
        return
    
    total = 0
    download_state = {'download_attempts': 0}
    for feed in feeds:
        total += process_feed(feed['url'], db, config, download_state)
    
    print(f"\nProcessed {total} new episodes")


def cmd_add_feed(args):
    """Add a new RSS feed."""
    config = load_config(args.config)
    db = Database(config['db_path'])
    
    feed_id = db.add_feed(args.url, args.title)
    print(f"Added feed: {args.url} (ID: {feed_id})")


def cmd_import_feeds(args):
    config = load_config(args.config)
    db = Database(config['db_path'])
    existing = {feed['url'] for feed in db.get_feeds()}
    added = 0
    skipped = 0

    try:
        file = open(args.file, 'r', encoding='utf-8')
    except OSError as exc:
        print(f"Error reading feed list: {exc}", file=sys.stderr)
        raise SystemExit(1)

    with file:
        for line in file:
            url = line.strip()
            if not url or url.startswith('#'):
                continue
            if url in existing:
                skipped += 1
                continue
            db.add_feed(url)
            existing.add(url)
            added += 1
            print(f"Added feed: {url}")

    print(f"Imported {added} feed(s); skipped {skipped} duplicate(s)")


def cmd_list_feeds(args):
    """List all configured feeds."""
    config = load_config(args.config)
    db = Database(config['db_path'])
    
    feeds = db.get_feeds()
    if not feeds:
        print("No feeds configured.")
        return
    
    print(f"{'ID':<4} {'URL':<50} {'Title':<30} {'Last Checked'}")
    print("-" * 90)
    for feed in feeds:
        print(f"{feed['id']:<4} {feed['url']:<50} {feed['title'] or 'N/A':<30} {feed['last_checked'] or 'Never'}")


def cmd_list_episodes(args):
    """List episodes."""
    config = load_config(args.config)
    db = Database(config['db_path'])
    
    conn = db.get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM episodes ORDER BY created_at DESC LIMIT 20")
    episodes = [dict(zip([col[0] for col in cursor.description], row)) for row in cursor.fetchall()]
    conn.close()
    
    if not episodes:
        print("No episodes found.")
        return
    
    print(f"{'ID':<4} {'Status':<15} {'Title':<40} {'Local Path'}")
    print("-" * 100)
    for ep in episodes:
        title = ep['title'][:37] + '...' if len(ep['title']) > 40 else ep['title']
        print(f"{ep['id']:<4} {ep['status']:<15} {title:<40} {ep['local_path'] or 'N/A'}")


def main():
    parser = argparse.ArgumentParser(description='Podcast RSS checker and converter')
    parser.add_argument('--config', default='/srv/podcast-relay/config.yml', help='Config file path')
    
    subparsers = parser.add_subparsers(dest='command', help='Commands')
    
    # Check feeds
    check_parser = subparsers.add_parser('check', help='Check all feeds for new episodes')
    
    # Add feed
    add_parser = subparsers.add_parser('add-feed', help='Add a new RSS feed')
    add_parser.add_argument('url', help='RSS feed URL')
    add_parser.add_argument('--title', help='Feed title')

    import_parser = subparsers.add_parser('import-feeds', help='Import RSS feeds from a text file')
    import_parser.add_argument('file', help='Text file with one RSS feed URL per line')
    
    # List feeds
    subparsers.add_parser('list-feeds', help='List configured feeds')
    
    # List episodes
    subparsers.add_parser('list-episodes', help='List recent episodes')
    
    args = parser.parse_args()
    
    if args.command == 'check':
        cmd_check(args)
    elif args.command == 'add-feed':
        cmd_add_feed(args)
    elif args.command == 'import-feeds':
        cmd_import_feeds(args)
    elif args.command == 'list-feeds':
        cmd_list_feeds(args)
    elif args.command == 'list-episodes':
        cmd_list_episodes(args)
    else:
        parser.print_help()


if __name__ == '__main__':
    main()
