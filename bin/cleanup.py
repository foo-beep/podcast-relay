#!/usr/bin/env python3
"""Cleanup tasks for podcast-relay: delete old podcasts and radio recordings."""

import argparse
import os
import sys
import yaml
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db import Database


def cleanup_podcasts(db: Database, config: dict) -> int:
    """Delete podcasts that have been served and are past grace period."""
    grace_hours = config.get('podcast', {}).get('deletion_grace_hours', 24)
    episodes = db.get_episodes_to_delete(grace_hours)
    
    deleted = 0
    for ep in episodes:
        if ep['local_path'] and os.path.exists(ep['local_path']):
            try:
                os.remove(ep['local_path'])
                db.mark_episode_deleted(ep['id'])
                print(f"Deleted podcast: {ep['title']} ({ep['local_path']})")
                deleted += 1
            except Exception as e:
                print(f"Error deleting {ep['local_path']}: {e}")
    
    return deleted


def cleanup_radio(db: Database, config: dict) -> int:
    """Delete radio recordings older than max age."""
    max_age_hours = config.get('radio', {}).get('deletion_max_age_hours', 8)
    recordings = db.get_old_recordings(max_age_hours)
    
    deleted = 0
    for rec in recordings:
        if os.path.exists(rec['local_path']):
            try:
                os.remove(rec['local_path'])
                db.mark_recording_deleted(rec['id'])
                print(f"Deleted recording: {rec['stream_name']} ({rec['local_path']})")
                deleted += 1
            except Exception as e:
                print(f"Error deleting {rec['local_path']}: {e}")
    
    return deleted


def cmd_cleanup(args):
    config = load_config(args.config)
    db = Database(config['db_path'])
    
    print("Running cleanup tasks...")
    
    podcasts_deleted = cleanup_podcasts(db, config)
    radio_deleted = cleanup_radio(db, config)
    
    print(f"\nCleanup complete: {podcasts_deleted} podcasts, {radio_deleted} recordings deleted")


def load_config(config_path: str) -> dict:
    with open(config_path, 'r') as f:
        return yaml.safe_load(f)


def main():
    parser = argparse.ArgumentParser(description='Cleanup old files')
    parser.add_argument('--config', default='/srv/podcast-relay/config.yml', help='Config file path')
    args = parser.parse_args()
    
    cmd_cleanup(args)


if __name__ == '__main__':
    main()
