"""My track: the path walked, saved on the tablet so it survives page reloads, restarts and power-offs.

A point is added on a real GPS fix when GPS says the tablet is moving (the middle value of the last
SPEED_N speed readings is MOVING_KMH or faster, so a one-second speed blip doesn't count), the fix is a good one
(MIN_SATS satellites or more, HDOP MAX_HDOP or less), and it is
at least MIN_MOVE_M from the last point. Standing still adds nothing: indoors the fix wanders 30 m or
more while GPS reports 0 km/h, and that must not draw a path. A jump of JUMP_M or more counts even at
0 km/h (the fix coming back somewhere else, e.g. after a drive). A gap of more than
GAP_S starts a new segment, so a drive home doesn't draw a straight line across the map.
Saved to track.json at most every SAVE_S and on shutdown. Export: GPX 1.1.
"""
import json
import logging
import math
import os
import threading
import tempfile
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

log = logging.getLogger(__name__)

MIN_MOVE_M = 10
MOVING_KMH = 1.5        # walking is about 5 km/h; GPS reads 0-1 when still
JUMP_M = 150             # indoor drift reached 32 m from the true spot (64 m edge to edge) on 2026-11-01
SPEED_N = 5             # indoors GPS gives single-second 4.3 km/h blips while still (2026-11-01)
UNKNOWN_SPEED_M = 25    # no speed from GPS: be stricter
MAX_HDOP = 3           # weaker fixes wander tens of meters: skip them
MIN_SNR = 25           # signal of the 4 strongest satellites, dB-Hz. Indoors 17-26 drew a path on 2026-11-01 even
                       # with 5+ satellites and good HDOP; outdoors it is 30-45.
JUMP_HOLD_S = 30       # a jump counts only once the new spot has held this long...
JUMP_HOLD_M = 40       # ...within this distance (indoor jumps come back within seconds)
MIN_SATS = 5           # indoors on 4 satellites GPS read 12 km/h for seconds while still (2026-11-01)
GAP_S = 600
SAVE_S = 60
MAX_POINTS = 50000          # about 500 km at 10 m spacing; oldest dropped first


def _dist(a1, o1, a2, o2):
    r = 6371000
    p1, p2 = math.radians(a1), math.radians(a2)
    dp, dl = p2 - p1, math.radians(o2 - o1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(max(0.0, min(1.0, h))))


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _coordinates(lat, lon):
    return _finite(lat) and _finite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180


def _valid_point(point):
    if not isinstance(point, list) or len(point) != 5:
        return False
    lon, lat, stamp, alt, seg = point
    return (_coordinates(lat, lon) and type(stamp) is int
            and 0 <= stamp <= 253402300799
            and (alt is None or _finite(alt))
            and type(seg) is int and seg >= 0)


class Track:
    def __init__(self, data_dir):
        self.file = Path(data_dir) / "track.json"
        self.lock = threading.RLock()
        self.points = []            # [lon, lat, t, alt, seg]
        self.rev = 1                # changes when the track is cleared, so screens reload it
        self.dirty_t = None
        self.km = 0.0
        self.speeds = deque(maxlen=SPEED_N)
        self.jump = None            # (lat, lon, t): a far-away fix while standing still, waiting to hold
        try:
            d = json.loads(self.file.read_text())
            if not isinstance(d, dict) or not isinstance(d.get("points"), list):
                raise ValueError("invalid track structure")
            points = d["points"]
            # Reject the entire invalid snapshot rather than silently joining
            # positions across a corrupt record. Leave the file untouched.
            if not all(_valid_point(p) for p in points):
                raise ValueError("invalid track point")
            rev = d.get("rev", 1)
            if type(rev) is not int or rev < 1:
                raise ValueError("invalid track revision")
            self.points = points[-MAX_POINTS:]
            self.rev = rev
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            log.warning("Could not load track snapshot; starting with an empty track")
        self.km = self._length()

    def _length(self):
        km = 0.0
        for a, b in zip(self.points, self.points[1:]):
            if a[4] == b[4]:
                km += _dist(a[1], a[0], b[1], b[0]) / 1000
        return km

    def add(self, gps, *, new_segment=False, autosave=True):
        """Called about once a second with the GPS state."""
        if not isinstance(gps, dict) or gps.get("fix") is not True or gps.get("ok") is False:
            return
        if not _coordinates(gps.get("lat"), gps.get("lon")):
            return
        hdop, sats, snr = gps.get("hdop"), gps.get("sats"), gps.get("snr")
        if hdop is not None and (not _finite(hdop) or not 0 < hdop <= MAX_HDOP):
            return
        if sats is not None and (type(sats) is not int or sats < MIN_SATS):
            return
        if snr is not None and (not _finite(snr) or snr < MIN_SNR):
            return
        lat, lon, now = float(gps["lat"]), float(gps["lon"]), int(time.time())
        tick = time.monotonic()
        spd = gps.get("speed_kmh")
        if spd is not None and (not _finite(spd) or spd < 0):
            return
        with self.lock:
            if isinstance(spd, (int, float)):
                self.speeds.append(float(spd))
                spd = sorted(self.speeds)[len(self.speeds) // 2]
            last = self.points[-1] if self.points else None
            if last and new_segment:
                seg = last[4] + 1
            elif last:
                moved = _dist(last[1], last[0], lat, lon)
                moving = isinstance(spd, (int, float)) and spd >= MOVING_KMH
                if moving:
                    need = MIN_MOVE_M
                elif isinstance(spd, (int, float)):
                    need = JUMP_M
                else:
                    need = UNKNOWN_SPEED_M
                if moved < need:
                    self.jump = None
                    return
                jumped = False
                if not moving:                 # standing still but far away: wait until the new spot holds
                    c = self.jump
                    if c is None or _dist(c[0], c[1], lat, lon) > JUMP_HOLD_M:
                        self.jump = (lat, lon, tick); return
                    if tick - c[2] < JUMP_HOLD_S:
                        return
                    self.jump, jumped = None, True
                seg = last[4] + 1 if jumped or not 0 <= now - last[2] <= GAP_S else last[4]     # a jump: we didn't see the path
                if seg == last[4]:
                    self.km += moved / 1000
            else:
                seg = 0
            alt = gps.get("alt")
            self.points.append([round(lon, 6), round(lat, 6), now, round(alt, 1) if _finite(alt) else None, seg])
            if len(self.points) > MAX_POINTS:
                del self.points[:len(self.points) - MAX_POINTS]
                self.km = self._length()
            if self.dirty_t is None:
                self.dirty_t = tick
            if autosave and tick - self.dirty_t >= SAVE_S:
                self.save()

    def save(self):
        """Serialize writes and keep newly written location files owner-only."""
        with self.lock:
            if self.dirty_t is None:
                return True
            data = json.dumps({"rev": self.rev, "points": self.points}, separators=(",", ":"), allow_nan=False)
            tmp = None
            try:
                with tempfile.NamedTemporaryFile(mode="w", dir=self.file.parent,
                                                 prefix=".track-", delete=False) as f:
                    tmp = f.name
                    os.fchmod(f.fileno(), 0o600)
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.file)
                self.dirty_t = None
                return True
            except OSError:
                if tmp:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
                self.dirty_t = time.monotonic()
                log.warning("Could not save track snapshot")
                return False

    def clear(self):
        with self.lock:
            self.points, self.km = [], 0.0
            self.rev += 1
            self.speeds.clear()
            self.jump = None
            self.dirty_t = time.monotonic()
            if not self.save():
                raise OSError("Track cleared in memory but could not persist deletion")
            return self.summary()

    def summary(self):
        with self.lock:
            p = self.points
            return {"rev": self.rev, "n": len(p), "km": round(self.km, 2),
                    "since": p[0][2] if p else None, "last_t": p[-1][2] if p else None}

    def since(self, n=0):
        with self.lock:
            return {**self.summary(), "from": n, "points": [x[:2] + [x[4]] for x in self.points[max(0, n):]]}

    def gpx(self, name="OUTPOST track"):
        with self.lock:
            pts = list(self.points)
        out = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<gpx version="1.1" creator="OUTPOST field tablet" xmlns="http://www.topografix.com/GPX/1/1">',
               f'<trk><name>{escape(name)}</name>']
        seg = None
        for lon, lat, t, alt, s in pts:
            if s != seg:
                if seg is not None:
                    out.append("</trkseg>")
                out.append("<trkseg>"); seg = s
            when = datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            ele = f"<ele>{alt}</ele>" if alt is not None else ""
            out.append(f'<trkpt lat="{lat}" lon="{lon}">{ele}<time>{when}</time></trkpt>')
        if seg is not None:
            out.append("</trkseg>")
        out.append("</trk></gpx>")
        return "\n".join(out) + "\n"
