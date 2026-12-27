#!/usr/bin/env python3
"""Radio stream recorder and HTTP streamer for podcast-relay."""

import argparse
import os
import sys
import subprocess
import threading
import time
import signal
from datetime import datetime
import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db import Database


class RadioStreamer:
    def __init__(self, config: dict):
        self.config = config
        self.db = Database(config['db_path'])
        self.radio_config = config.get('radio', {})
        self.streams = self.radio_config.get('streams', [])
        self.running = False
        self.processes = {}
        
    def start_stream(self, stream: dict):
        """Start recording a single radio stream."""
        name = stream['name']
        url = stream['url']
        
        # Generate output filename with timestamp
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        safe_name = name.replace(' ', '_').replace('/', '-')
        filename = f"{safe_name}_{timestamp}.opus"
        output_path = os.path.join(self.config['data_dir'], 'radio', filename)
        
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        
        # Add to database
        recording_id = self.db.add_recording(name, url, output_path)
        
        # Build ffmpeg command
        bitrate = self.radio_config.get('opus_bitrate', '32k')
        sample_rate = self.radio_config.get('opus_sample_rate', '22050')
        channels = self.radio_config.get('opus_channels', '2')
        
        cmd = [
            'ffmpeg',
            '-i', url,
            '-acodec', 'libopus',
            '-b:a', bitrate,
            '-ar', str(sample_rate),
            '-ac', str(channels),
            '-f', 'ogg',
            '-y',
            output_path
        ]
        
        print(f"Starting stream: {name}")
        print(f"  URL: {url}")
        print(f"  Output: {output_path}")
        
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                preexec_fn=lambda: os.nice(10)
            )
            self.processes[recording_id] = {
                'proc': proc,
                'name': name,
                'output_path': output_path,
                'started': time.time()
            }
            
            # Monitor in background
            monitor_thread = threading.Thread(
                target=self._monitor_stream,
                args=(recording_id, proc, output_path),
                daemon=True
            )
            monitor_thread.start()
            
            return recording_id
        except Exception as e:
            print(f"Error starting stream {name}: {e}")
            return None
    
    def _monitor_stream(self, recording_id: int, proc: subprocess.Popen, output_path: str):
        """Monitor a running stream and update database when done."""
        stdout, stderr = proc.communicate()
        
        if proc.returncode == 0:
            file_size = os.path.getsize(output_path) if os.path.exists(output_path) else 0
            self.db.update_recording_stopped(recording_id, file_size)
            print(f"Stream {recording_id} completed: {output_path} ({file_size} bytes)")
        else:
            print(f"Stream {recording_id} failed with code {proc.returncode}")
            print(f"stderr: {stderr.decode()[:500]}")
        
        if recording_id in self.processes:
            del self.processes[recording_id]
    
    def start_all(self):
        """Start all configured streams."""
        self.running = True
        
        if not self.streams:
            print("No radio streams configured. Add streams to config.yml")
            return
        
        for stream in self.streams:
            self.start_stream(stream)
        
        print(f"\nStarted {len(self.processes)} radio stream(s)")
        print("Press Ctrl+C to stop")
        
        try:
            while self.running:
                time.sleep(1)
        except KeyboardInterrupt:
            self.stop_all()
    
    def stop_all(self):
        """Stop all running streams."""
        print("\nStopping all streams...")
        self.running = False
        
        for recording_id, info in list(self.processes.items()):
            proc = info['proc']
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
        
        print("All streams stopped")


def main():
    parser = argparse.ArgumentParser(description='Radio stream recorder')
    parser.add_argument('--config', default='/srv/podcast-relay/config.yml', help='Config file path')
    args = parser.parse_args()
    
    config = load_config(args.config)
    streamer = RadioStreamer(config)
    streamer.start_all()


def load_config(config_path: str) -> dict:
    with open(config_path, 'r') as f:
        return yaml.safe_load(f)


if __name__ == '__main__':
    main()
