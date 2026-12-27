#!/usr/bin/env python3

import argparse
import json
import os
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db import Database
from feed_generator import generate_rss_feed
from radio import RadioError, RadioManager


class PodcastRelayHandler(BaseHTTPRequestHandler):
    config = None
    db = None
    radio_manager = None
    base_path = ''

    def log_message(self, format, *args):
        pass

    def do_GET(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)

        if self.base_path and path.startswith(self.base_path):
            path = path[len(self.base_path):] or '/'

        if path == '/feed.xml' or path == '/rss.xml':
            self.serve_rss_feed()
        elif path.startswith('/podcasts/'):
            self.serve_podcast_file(path)
        elif path == '/radio' or path == '/radio/':
            self.serve_radio_index()
        elif path.startswith('/radio/'):
            self.serve_radio(path[len('/radio/'):])
        elif path == '/health':
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'status': 'ok'}).encode())
        else:
            self.send_error(404, 'Not Found')

    def serve_rss_feed(self):
        try:
            rss_content = generate_rss_feed(self.db, self.config)
            self.send_response(200)
            self.send_header('Content-Type', 'application/rss+xml')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(rss_content.encode('utf-8'))
        except Exception as exc:
            self.send_error(500, str(exc))

    def serve_podcast_file(self, path):
        filename = os.path.basename(path)
        file_path = os.path.join(self.config['data_dir'], 'podcasts', filename)

        if not os.path.exists(file_path):
            self.send_error(404, 'File not found')
            return

        conn = self.db.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            'SELECT id FROM episodes WHERE local_path LIKE ?',
            (f'%{filename}',),
        )
        row = cursor.fetchone()
        episode_id = row[0] if row else None
        conn.close()

        if episode_id:
            self.db.log_http_serve(episode_id, path)

        try:
            with open(file_path, 'rb') as file:
                content = file.read()

            self.send_response(200)
            self.send_header('Content-Type', 'audio/ogg')
            self.send_header('Content-Length', str(len(content)))
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Accept-Ranges', 'bytes')
            self.end_headers()
            self.wfile.write(content)
        except Exception as exc:
            self.send_error(500, str(exc))

    def serve_radio_index(self):
        stations = [
            {
                'name': station['name'],
                'stream': f"{self.base_path}/radio/{slug}",
            }
            for slug, station in self.radio_manager.stations.items()
        ]
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        self.wfile.write(json.dumps({'stations': stations}).encode())

    def serve_radio(self, slug):
        slug = slug.strip('/')
        if not slug or '/' in slug or self.radio_manager.get_station(slug) is None:
            self.send_error(404, 'Unknown radio station')
            return

        try:
            session, subscriber, snapshot = self.radio_manager.subscribe(slug)
        except RadioError as exc:
            print(f'Radio subscription failed: {exc}', file=sys.stderr)
            self.send_error(502, 'Could not start radio stream')
            return

        try:
            if (not session.ready or not session.active) and not session.wait_ready():
                print(f'Radio session failed: {session.error}', file=sys.stderr)
                self.send_error(502, 'Radio stream did not start')
                return

            self.close_connection = True
            self.send_response(200)
            self.send_header('Content-Type', 'audio/ogg')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()

            if snapshot:
                self.wfile.write(snapshot)
                self.wfile.flush()

            while True:
                chunk = subscriber.get()
                if chunk is None:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, socket.timeout, OSError):
            pass
        finally:
            self.radio_manager.unsubscribe(session, subscriber)


def load_config(config_path):
    with open(config_path, 'r') as file:
        return yaml.safe_load(file)


def main():
    parser = argparse.ArgumentParser(description='HTTP server for podcast-relay')
    parser.add_argument('--config', default='/srv/podcast-relay/config.yml', help='Config file path')
    args = parser.parse_args()

    config = load_config(args.config)
    db = Database(config['db_path'])
    radio_manager = RadioManager(config, db)

    PodcastRelayHandler.config = config
    PodcastRelayHandler.db = db
    PodcastRelayHandler.radio_manager = radio_manager

    http_config = config.get('http', {})
    host = http_config.get('host', '0.0.0.0')
    port = http_config.get('port', 8080)
    base_url = http_config.get('base_url', '')

    if base_url:
        parsed_base = urlparse(base_url)
        PodcastRelayHandler.base_path = parsed_base.path.rstrip('/')

    server = ThreadingHTTPServer((host, port), PodcastRelayHandler)
    print(f'Starting HTTP server on {host}:{port}')
    if PodcastRelayHandler.base_path:
        print(f'  Base path: {PodcastRelayHandler.base_path}')
    print(f'  RSS feed: http://{host}:{port}{PodcastRelayHandler.base_path}/feed.xml')
    print(f'  Podcasts: http://{host}:{port}{PodcastRelayHandler.base_path}/podcasts/')
    print(f'  Radio: http://{host}:{port}{PodcastRelayHandler.base_path}/radio')

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        radio_manager.close()
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    main()
