#!/usr/bin/env python3
"""Generate RSS feed for converted podcasts."""

import argparse
import os
import sys
from datetime import datetime
from xml.sax.saxutils import escape
import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db import Database


def generate_rss_feed(db: Database, config: dict) -> str:
    """Generate RSS 2.0 feed XML."""
    feed_config = config.get('podcast', {}).get('feed', {})
    base_url = config.get('http', {}).get('base_url', 'http://localhost:8080')
    max_episodes = feed_config.get('max_episodes', 50)
    
    episodes = db.get_episodes_for_feed(max_episodes)
    
    feed_title = escape(feed_config.get('title', 'My Podcast Relay'))
    feed_desc = escape(feed_config.get('description', 'Personal podcast collection'))
    feed_lang = feed_config.get('language', 'en')
    
    # Build RSS XML
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">',
        '  <channel>',
        f'    <title>{feed_title}</title>',
        f'    <description>{feed_desc}</description>',
        f'    <language>{feed_lang}</language>',
        f'    <link>{escape(base_url)}</link>',
        f'    <lastBuildDate>{datetime.utcnow().strftime("%a, %d %b %Y %H:%M:%S +0000")}</lastBuildDate>',
        f'    <itunes:author>{feed_title}</itunes:author>',
        f'    <itunes:summary>{feed_desc}</itunes:summary>',
    ]
    
    for ep in episodes:
        if not ep['local_path']:
            continue
        
        # Build download URL
        filename = os.path.basename(ep['local_path'])
        download_url = f"{base_url}/podcasts/{filename}"
        
        # Format publication date
        pub_date = ep['converted_at'] or ep['created_at']
        if pub_date:
            try:
                dt = datetime.fromisoformat(pub_date.replace('Z', '+00:00'))
                pub_date_str = dt.strftime("%a, %d %b %Y %H:%M:%S +0000")
            except:
                pub_date_str = datetime.utcnow().strftime("%a, %d %b %Y %H:%M:%S +0000")
        else:
            pub_date_str = datetime.utcnow().strftime("%a, %d %b %Y %H:%M:%S +0000")
        
        title = escape(ep['title'])
        guid = escape(ep['guid'])
        cover_url = ep.get('cover_url')
        
        item_lines = [
            '    <item>',
            f'      <title>{title}</title>',
            f'      <guid isPermaLink="false">{guid}</guid>',
            f'      <pubDate>{pub_date_str}</pubDate>',
            f'      <enclosure url="{escape(download_url)}" length="0" type="audio/ogg"/>',
            f'      <itunes:title>{title}</itunes:title>',
        ]
        if cover_url:
            item_lines.append(f'      <itunes:image href="{escape(cover_url)}"/>')
        item_lines.append('    </item>')
        lines.extend(item_lines)
    
    lines.extend([
        '  </channel>',
        '</rss>',
    ])
    
    return '\n'.join(lines)


def cmd_generate(args):
    """Generate and optionally save the RSS feed."""
    config = load_config(args.config)
    db = Database(config['db_path'])
    
    rss_content = generate_rss_feed(db, config)
    
    if args.output:
        with open(args.output, 'w') as f:
            f.write(rss_content)
        print(f"RSS feed written to: {args.output}")
    else:
        print(rss_content)


def load_config(config_path: str) -> dict:
    with open(config_path, 'r') as f:
        return yaml.safe_load(f)


def main():
    parser = argparse.ArgumentParser(description='Generate RSS feed for podcasts')
    parser.add_argument('--config', default='/srv/podcast-relay/config.yml', help='Config file path')
    parser.add_argument('--output', '-o', help='Output file path (default: stdout)')
    args = parser.parse_args()
    
    cmd_generate(args)


if __name__ == '__main__':
    main()
