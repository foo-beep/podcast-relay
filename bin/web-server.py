#!/usr/bin/env python3
"""HTTP server for podcast-relay: serves RSS feed, podcast files, and radio stream."""

import argparse
import os
import sys
import json
import re
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, unquote
import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db import Database
from feed_generator import generate_rss_feed


class PodcastRelayHandler(BaseHTTPRequestHandler):
    config = None
    db = None
    base_path = ''  # Path prefix from base_url (e.g., '/secret123')
    
    def log_message(self, format, *args):
        # Custom logging - write to our log file
        pass
    
    def do_GET(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        
        # Strip base path prefix if configured
        if self.base_path and path.startswith(self.base_path):
            path = path[len(self.base_path):] or '/'
        
        # Serve RSS feed
        if path == '/feed.xml' or path == '/rss.xml':
            self.serve_rss_feed()
        
        # Serve podcast files
        elif path.startswith('/podcasts/'):
            self.serve_podcast_file(path)
        
        # Radio stream placeholder (handled separately by radio-streamer)
        elif path == '/radio/live':
            self.serve_radio_placeholder()
        
        # Health check
        elif path == '/health':
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'status': 'ok'}).encode())
        
        else:
            self.send_error(404, 'Not Found')
    
    def serve_rss_feed(self):
        """Generate and serve the RSS feed."""
        try:
            rss_content = generate_rss_feed(self.db, self.config)
            self.send_response(200)
            self.send_header('Content-Type', 'application/rss+xml')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(rss_content.encode('utf-8'))
        except Exception as e:
            self.send_error(500, str(e))
    
    def serve_podcast_file(self, path: str):
        """Serve a podcast audio file and log the access."""
        # Extract filename from path
        filename = os.path.basename(path)
        file_path = os.path.join(self.config['data_dir'], 'podcasts', filename)
        
        if not os.path.exists(file_path):
            self.send_error(404, 'File not found')
            return
        
        # Find episode in database to log the serve
        conn = self.db.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id FROM episodes WHERE local_path LIKE ?",
            (f'%{filename}',)
        )
        row = cursor.fetchone()
        episode_id = row[0] if row else None
        conn.close()
        
        if episode_id:
            self.db.log_http_serve(episode_id, path)
        
        # Serve file
        try:
            with open(file_path, 'rb') as f:
                content = f.read()
            
            self.send_response(200)
            self.send_header('Content-Type', 'audio/ogg')
            self.send_header('Content-Length', str(len(content)))
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Accept-Ranges', 'bytes')
            self.end_headers()
            self.wfile.write(content)
        except Exception as e:
            self.send_error(500, str(e))
    
    def serve_radio_placeholder(self):
        """Placeholder for radio stream - actual streaming handled by radio-streamer."""
        self.send_response(200)
        self.send_header('Content-Type', 'text/plain')
        self.end_headers()
        self.wfile.write(b"Radio stream endpoint - connect to radio-streamer service\n")


def load_config(config_path: str) -> dict:
    with open(config_path, 'r') as f:
        return yaml.safe_load(f)


def main():
    parser = argparse.ArgumentParser(description='HTTP server for podcast-relay')
    parser.add_argument('--config', default='/srv/podcast-relay/config.yml', help='Config file path')
    args = parser.parse_args()
    
    config = load_config(args.config)
    
    # Initialize shared state
    PodcastRelayHandler.config = config
    PodcastRelayHandler.db = Database(config['db_path'])
    
    http_config = config.get('http', {})
    host = http_config.get('host', '0.0.0.0')
    port = http_config.get('port', 8080)
    base_url = http_config.get('base_url', '')
    
    # Extract path from base_url for obfuscation support
    if base_url:
        parsed_base = urlparse(base_url)
        PodcastRelayHandler.base_path = parsed_base.path.rstrip('/')
    
    server = HTTPServer((host, port), PodcastRelayHandler)
    print(f"Starting HTTP server on {host}:{port}")
    if PodcastRelayHandler.base_path:
        print(f"  Base path: {PodcastRelayHandler.base_path}")
        print(f"  RSS feed: http://{host}:{port}{PodcastRelayHandler.base_path}/feed.xml")
        print(f"  Podcasts: http://{host}:{port}{PodcastRelayHandler.base_path}/podcasts/")
    else:
        print(f"  RSS feed: http://{host}:{port}/feed.xml")
        print(f"  Podcasts: http://{host}:{port}/podcasts/")
    
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.shutdown()


if __name__ == '__main__':
    main()
