import os
import queue
import re
import subprocess
import threading
import time
from collections import deque
from datetime import datetime


class RadioError(Exception):
    pass


def station_slug(name):
    slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')
    return slug or 'station'


class RadioManager:
    def __init__(self, config, db):
        self.config = config
        self.db = db
        self.radio_config = config.get('radio', {})
        self.radio_dir = config.get('radio_dir', os.path.join(config['data_dir'], 'radio'))
        self.startup_buffer = float(self.radio_config.get('startup_buffer_seconds', 10))
        self.disconnect_grace = float(self.radio_config.get('disconnect_grace_seconds', 30))
        self.buffer_seconds = float(self.radio_config.get('buffer_seconds', self.startup_buffer))
        self.startup_timeout = self.startup_buffer + 15
        self.stations = {}
        self.sessions = {}
        self.lock = threading.Lock()

        for stream in self.radio_config.get('streams', []):
            name = stream['name']
            slug = station_slug(name)
            if slug in self.stations:
                raise ValueError(f'Duplicate radio station slug: {slug}')
            self.stations[slug] = {
                'name': name,
                'url': stream['url'],
                'slug': slug,
            }

    def get_station(self, slug):
        return self.stations.get(slug)

    def subscribe(self, slug):
        station = self.stations.get(slug)
        if station is None:
            raise RadioError(f'Unknown radio station: {slug}')

        with self.lock:
            session = self.sessions.get(slug)
            if session is None or session.stopping or not session.active:
                session = RadioSession(self, slug, station)
                self.sessions[slug] = session

        subscriber, snapshot = session.subscribe()
        return session, subscriber, snapshot

    def unsubscribe(self, session, subscriber):
        session.unsubscribe(subscriber)

    def _session_finished(self, session):
        with self.lock:
            if self.sessions.get(session.slug) is session:
                del self.sessions[session.slug]

    def close(self):
        with self.lock:
            sessions = list(self.sessions.values())
        for session in sessions:
            session.stop()


class RadioSession:
    def __init__(self, manager, slug, station):
        self.manager = manager
        self.slug = slug
        self.station = station
        self.condition = threading.Condition()
        self.buffer = deque()
        self.subscribers = set()
        self.active = True
        self.started = False
        self.stopping = False
        self.failed = False
        self.ready = False
        self.first_audio_at = None
        self.proc = None
        self.recording_file = None
        self.recording_id = None
        self.output_path = None
        self.stop_timer = None
        self.error = ''
        self.stderr = ''

    def subscribe(self):
        subscriber = queue.Queue(maxsize=128)
        with self.condition:
            if self.stopping or not self.active:
                raise RadioError('Radio session is stopped')
            self._cancel_stop_locked()
            self.subscribers.add(subscriber)
            try:
                if not self.started:
                    self._start_locked()
            except Exception:
                self.subscribers.discard(subscriber)
                raise
            snapshot = b''.join(chunk for _, chunk in self.buffer) if self.ready else b''
            return subscriber, snapshot

    def wait_ready(self):
        with self.condition:
            self.condition.wait_for(
                lambda: self.ready or self.failed or not self.active,
                timeout=self.manager.startup_timeout,
            )
            return self.ready and self.active

    def unsubscribe(self, subscriber):
        with self.condition:
            self.subscribers.discard(subscriber)
            if not self.subscribers and self.active and not self.stopping:
                self._schedule_stop_locked()
            self.condition.notify_all()

    def stop(self):
        with self.condition:
            self.stopping = True
            self._cancel_stop_locked()
            proc = self.proc
        if proc is not None:
            self._terminate(proc)

    def _start_locked(self):
        radio = self.manager.radio_config
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        self.output_path = os.path.join(
            self.manager.radio_dir,
            f'{self.slug}_{timestamp}.opus',
        )
        cmd = [
            'nice', '-n', '10',
            'ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin',
            '-i', self.station['url'],
            '-map', '0:a:0',
            '-vn',
            '-acodec', 'libopus',
            '-b:a', str(radio.get('opus_bitrate', '32k')),
            '-ar', str(radio.get('opus_sample_rate', 24000)),
            '-ac', str(radio.get('opus_channels', 2)),
            '-f', 'ogg',
            'pipe:1',
        ]

        try:
            os.makedirs(os.path.dirname(self.output_path), exist_ok=True)
            self.recording_file = open(self.output_path, 'wb')
            self.proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
            self.recording_id = self.manager.db.add_recording(
                self.station['name'],
                self.station['url'],
                self.output_path,
            )
        except Exception as exc:
            if self.proc is not None and self.proc.poll() is None:
                self._terminate(self.proc)
            if self.recording_file is not None:
                self.recording_file.close()
            self.active = False
            self.failed = True
            self.error = str(exc)
            self.condition.notify_all()
            raise RadioError(f'Could not start radio session: {exc}') from exc

        self.started = True
        threading.Thread(target=self._read_output, args=(self.proc,), daemon=True).start()

    def _read_output(self, proc):
        stderr_thread = threading.Thread(target=self._drain_stderr, args=(proc,), daemon=True)
        stderr_thread.start()
        try:
            while True:
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                try:
                    self.recording_file.write(chunk)
                    self.recording_file.flush()
                except OSError as exc:
                    self.error = str(exc)
                    proc.terminate()
                    break
                self._publish(chunk)
        except (OSError, ValueError) as exc:
            self.error = str(exc)
        finally:
            try:
                proc.stdout.close()
            except OSError:
                pass
            returncode = proc.wait()
            stderr_thread.join(timeout=1)
            self._finalize(returncode)

    def _drain_stderr(self, proc):
        data = proc.stderr.read()
        self.stderr = data.decode('utf-8', errors='replace')[-4000:]
        proc.stderr.close()

    def _publish(self, chunk):
        now = time.monotonic()
        with self.condition:
            if self.first_audio_at is None:
                self.first_audio_at = now
            self.buffer.append((now, chunk))
            while self.buffer and now - self.buffer[0][0] > self.manager.buffer_seconds:
                self.buffer.popleft()
            if not self.ready and now - self.first_audio_at >= self.manager.startup_buffer:
                self.ready = True
                self.condition.notify_all()
            for subscriber in list(self.subscribers):
                self._offer(subscriber, chunk)

    def _finalize(self, returncode):
        with self.condition:
            was_stopping = self.stopping
            self.active = False
            self.stopping = True
            self._cancel_stop_locked()
            if self.error or (returncode != 0 and not was_stopping):
                self.failed = True
                self.error = self.error or self.stderr or f'ffmpeg exited with status {returncode}'
            for subscriber in list(self.subscribers):
                self._offer(subscriber, None)
            self.subscribers.clear()
            self.condition.notify_all()

        if self.recording_file is not None:
            try:
                self.recording_file.close()
            except OSError:
                pass
        file_size = os.path.getsize(self.output_path) if os.path.exists(self.output_path) else 0
        try:
            if self.recording_id is not None:
                self.manager.db.update_recording_stopped(self.recording_id, file_size)
        finally:
            self.manager._session_finished(self)

    def _schedule_stop_locked(self):
        self._cancel_stop_locked()
        self.stop_timer = threading.Timer(self.manager.disconnect_grace, self._stop_if_unused)
        self.stop_timer.daemon = True
        self.stop_timer.start()

    def _cancel_stop_locked(self):
        if self.stop_timer is not None:
            self.stop_timer.cancel()
            self.stop_timer = None

    def _stop_if_unused(self):
        with self.condition:
            if self.subscribers or not self.active or self.stopping:
                return
            self.stopping = True
            self._cancel_stop_locked()
            proc = self.proc
        if proc is not None:
            self._terminate(proc)

    @staticmethod
    def _terminate(proc):
        if proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    @staticmethod
    def _offer(subscriber, item):
        try:
            subscriber.put_nowait(item)
        except queue.Full:
            try:
                subscriber.get_nowait()
            except queue.Empty:
                pass
            try:
                subscriber.put_nowait(item)
            except queue.Full:
                pass
