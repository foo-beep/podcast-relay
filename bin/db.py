#!/usr/bin/env python3
"""Database helper for podcast-relay."""

import sqlite3
import os
from datetime import datetime
from typing import Optional, List, Dict, Any


class Database:
    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._init_db()

    def _init_db(self):
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Podcast feeds table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS feeds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT UNIQUE NOT NULL,
                title TEXT,
                added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_checked TIMESTAMP
            )
        ''')
        
        # Podcast episodes table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS episodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                feed_id INTEGER,
                guid TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                download_url TEXT NOT NULL,
                cover_url TEXT,
                local_path TEXT,
                status TEXT DEFAULT 'pending',
                file_size INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                downloaded_at TIMESTAMP,
                converted_at TIMESTAMP,
                served_count INTEGER DEFAULT 0,
                first_served_at TIMESTAMP,
                FOREIGN KEY (feed_id) REFERENCES feeds(id)
            )
        ''')

        cursor.execute("PRAGMA table_info(episodes)")
        episode_columns = {row[1] for row in cursor.fetchall()}
        if 'cover_url' not in episode_columns:
            cursor.execute('ALTER TABLE episodes ADD COLUMN cover_url TEXT')
        
        # Radio recordings table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS recordings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                stream_name TEXT NOT NULL,
                stream_url TEXT NOT NULL,
                local_path TEXT NOT NULL,
                status TEXT DEFAULT 'recording',
                file_size INTEGER,
                started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                stopped_at TIMESTAMP
            )
        ''')
        
        # HTTP access log for tracking downloads
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS http_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                episode_id INTEGER,
                path TEXT NOT NULL,
                served_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (episode_id) REFERENCES episodes(id)
            )
        ''')
        
        conn.commit()
        conn.close()

    def get_connection(self):
        return sqlite3.connect(self.db_path)

    # Feed operations
    def add_feed(self, url: str, title: str = None) -> int:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT OR IGNORE INTO feeds (url, title) VALUES (?, ?)",
            (url, title)
        )
        feed_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return feed_id

    def get_feeds(self) -> List[Dict[str, Any]]:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM feeds")
        feeds = [dict(zip([col[0] for col in cursor.description], row)) for row in cursor.fetchall()]
        conn.close()
        return feeds

    def update_feed_checked(self, feed_id: int):
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE feeds SET last_checked = CURRENT_TIMESTAMP WHERE id = ?",
            (feed_id,)
        )
        conn.commit()
        conn.close()

    # Episode operations
    def add_episode(self, feed_id: int, guid: str, title: str, download_url: str, cover_url: str = None) -> int:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """INSERT OR IGNORE INTO episodes (feed_id, guid, title, download_url, cover_url)
               VALUES (?, ?, ?, ?, ?)""",
            (feed_id, guid, title, download_url, cover_url)
        )
        episode_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return episode_id

    def get_pending_episodes(self) -> List[Dict[str, Any]]:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM episodes WHERE status = 'pending'")
        episodes = [dict(zip([col[0] for col in cursor.description], row)) for row in cursor.fetchall()]
        conn.close()
        return episodes

    def update_episode_status(self, episode_id: int, status: str, local_path: str = None):
        conn = self.get_connection()
        cursor = conn.cursor()
        if local_path:
            cursor.execute(
                "UPDATE episodes SET status = ?, local_path = ?, converted_at = CURRENT_TIMESTAMP WHERE id = ?",
                (status, local_path, episode_id)
            )
        else:
            cursor.execute(
                "UPDATE episodes SET status = ? WHERE id = ?",
                (status, episode_id)
            )
        conn.commit()
        conn.close()

    def get_episodes_for_feed(self, limit: int = 50) -> List[Dict[str, Any]]:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """SELECT * FROM episodes WHERE status = 'converted' 
               ORDER BY converted_at DESC LIMIT ?""",
            (limit,)
        )
        episodes = [dict(zip([col[0] for col in cursor.description], row)) for row in cursor.fetchall()]
        conn.close()
        return episodes

    def log_http_serve(self, episode_id: int, path: str):
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO http_log (episode_id, path) VALUES (?, ?)",
            (episode_id, path)
        )
        # Update episode served count
        cursor.execute(
            """UPDATE episodes SET 
                   served_count = served_count + 1,
                   first_served_at = COALESCE(first_served_at, CURRENT_TIMESTAMP)
               WHERE id = ?""",
            (episode_id,)
        )
        conn.commit()
        conn.close()

    def get_episodes_to_delete(self, grace_hours: int) -> List[Dict[str, Any]]:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """SELECT * FROM episodes 
               WHERE status = 'converted'
               AND served_count > 0
               AND first_served_at < datetime('now', '-{} hours')""".format(grace_hours)
        )
        episodes = [dict(zip([col[0] for col in cursor.description], row)) for row in cursor.fetchall()]
        conn.close()
        return episodes

    def mark_episode_deleted(self, episode_id: int):
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE episodes SET status = 'deleted' WHERE id = ?",
            (episode_id,)
        )
        conn.commit()
        conn.close()

    # Recording operations
    def add_recording(self, stream_name: str, stream_url: str, local_path: str) -> int:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """INSERT INTO recordings (stream_name, stream_url, local_path) 
               VALUES (?, ?, ?)""",
            (stream_name, stream_url, local_path)
        )
        recording_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return recording_id

    def update_recording_stopped(self, recording_id: int, file_size: int):
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """UPDATE recordings SET status = 'completed', stopped_at = CURRENT_TIMESTAMP,
                   file_size = ? WHERE id = ?""",
            (file_size, recording_id)
        )
        conn.commit()
        conn.close()

    def get_old_recordings(self, max_age_hours: int) -> List[Dict[str, Any]]:
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            """SELECT * FROM recordings 
               WHERE status = 'completed'
               AND started_at < datetime('now', '-{} hours')""".format(max_age_hours)
        )
        recordings = [dict(zip([col[0] for col in cursor.description], row)) for row in cursor.fetchall()]
        conn.close()
        return recordings

    def mark_recording_deleted(self, recording_id: int):
        conn = self.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE recordings SET status = 'deleted' WHERE id = ?",
            (recording_id,)
        )
        conn.commit()
        conn.close()


if __name__ == '__main__':
    # Test database initialization
    import sys
    db_path = sys.argv[1] if len(sys.argv) > 1 else '/tmp/test.db'
    db = Database(db_path)
    print(f"Database initialized at {db_path}")
