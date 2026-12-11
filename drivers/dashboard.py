"""Explicit, local-only navigation recording and dashboard state."""
import os
import secrets
import shutil
import threading
import time
from pathlib import Path

from drivers.offline_maps import (_read_json, MAX_TRACK_BYTES, read_waypoints,
                                  change_waypoint, coordinates)
from drivers.track import Track, _valid_point, MAX_POINTS, SAVE_S


class Dashboard:
    def __init__(self, directory, gps=None):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.gps = gps
        self.lock = threading.RLock()
        self.token = secrets.token_urlsafe(32)
        self.started = time.monotonic()
        self.recording = False
        self.new_segment = False
        self.error = None
        self.stop_event = threading.Event()
        # Do not silently replace a corrupt or oversized existing track.
        doc = _read_json(self.directory / 'track.json', MAX_TRACK_BYTES, {'points': []})
        if (not isinstance(doc, dict) or not isinstance(doc.get('points'), list)
                or len(doc['points']) > MAX_POINTS or not all(_valid_point(p) for p in doc['points'])
                or type(doc.get('rev', 1)) is not int or doc.get('rev', 1) < 1):
            raise ValueError('Invalid existing track; repair it before starting dashboard')
        self.track = Track(self.directory)
        self.worker = None

    def start_worker(self):
        if self.worker is None:
            self.worker = threading.Thread(target=self._run, daemon=True)
            self.worker.start()

    def _run(self):
        while not self.stop_event.wait(1):
            try:
                self.sample()
            except Exception:
                with self.lock:
                    self.recording = False
                    self.error = 'Recording stopped: receiver or storage error'

    def sample(self):
        with self.lock:
            if not self.recording:
                return
            state = self.gps.snapshot()
            before = self.track.points[-1] if self.track.points else None
            if state.get('ok') is True and state.get('fix') is True:
                self.track.add(state, new_segment=self.new_segment, autosave=False)
            else:
                self.new_segment = True
                self.track.speeds.clear()
                self.track.jump = None
            if self.track.points and self.track.points[-1] is not before:
                self.new_segment = False
            # Flush even when the receiver becomes stationary or loses its fix.
            dirty = self.track.dirty_t
            if dirty is not None and time.monotonic() - dirty >= SAVE_S:
                if not self.track.save():
                    self.recording = False
                    self.error = 'Track could not be saved; stop to retry'

    def set_recording(self, enabled):
        with self.lock:
            if enabled:
                if self.gps is None:
                    raise ValueError('Start dashboard with live GPS to record')
                if not self.recording:
                    if not self.track.save():
                        raise OSError('Track could not be saved')
                    self.track.speeds.clear()
                    self.track.jump = None
                    self.new_segment = True
                    self.recording = True
                    self.error = None
            else:
                self.recording = False
                if not self.track.save():
                    self.error = 'Track could not be saved; stop to retry'
                    raise OSError('Track could not be saved')
                self.error = None

    def close(self):
        self.stop_event.set()
        if self.worker is not None:
            self.worker.join()
        self.set_recording(False)

    def navigation(self):
        with self.lock:
            state = self.gps.snapshot() if self.gps is not None else {}
            fix = None
            if state.get('ok') is True and state.get('fix') is True and coordinates(state.get('lat'), state.get('lon')):
                fix = {'lat': state['lat'], 'lon': state['lon']}
            points = []
            gap = 0
            previous = None
            for lon, lat, seg in self.track.since()['points']:
                if not coordinates(lat, lon):
                    previous = None
                    continue
                if previous is None or seg != previous[2] or abs(lon - previous[0]) > 180:
                    gap += 1
                points.append([lon, lat, gap])
                previous = (lon, lat, seg)
            try:
                waypoints = read_waypoints(self.directory)
                waypoint_error = False
            except (OSError, ValueError):
                waypoints = []
                waypoint_error = True
            return {'gps_enabled': self.gps is not None, 'fix': fix, 'track': points,
                    'waypoints': waypoints, 'waypoint_error': waypoint_error,
                    'gps': {k: state.get(k) for k in ('ok', 'fix', 'sats', 'hdop', 'acc_m', 'speed_kmh', 'alt', 'systems', 'fix_age_s')},
                    'recording': self.recording, 'recording_error': self.error,
                    'summary': self.track.summary(), 'unsaved': self.track.dirty_t is not None,
                    'health': {'uptime_s': int(time.monotonic() - self.started),
                               'disk_free_bytes': shutil.disk_usage(self.directory).free,
                               'load_1m': os.getloadavg()[0] if hasattr(os, 'getloadavg') else None}}

    def waypoint(self, data):
        with self.lock:
            if set(data) == {'name', 'lat', 'lon'}:
                return change_waypoint(self.directory, data['name'], data['lat'], data['lon'])
            if set(data) == {'name'} and isinstance(data['name'], str):
                return change_waypoint(self.directory, data['name'], remove=True)
            raise ValueError('Invalid waypoint request')
