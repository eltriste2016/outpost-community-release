"""Read-only raster MBTiles and local navigation data helpers."""
import json
import math
import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

MAX_ZOOM = 22
MAX_TILE_BYTES = 2 * 1024 * 1024
MAX_TRACK_BYTES = 16 * 1024 * 1024
MAX_WAYPOINT_BYTES = 1024 * 1024
MAX_WAYPOINTS = 1000
MERCATOR_LIMIT = 85.05112878


def coordinates(lat, lon):
    try:
        return (type(lat) in (int, float) and type(lon) in (int, float)
                and math.isfinite(lat) and math.isfinite(lon)
                and -MERCATOR_LIMIT <= lat <= MERCATOR_LIMIT and -180 <= lon <= 180)
    except OverflowError:
        return False


def tile_coordinates(z, x, y):
    return (all(type(v) is int for v in (z, x, y)) and 0 <= z <= MAX_ZOOM
            and 0 <= x < 2 ** z and 0 <= y < 2 ** z)


class MBTiles:
    """Open only a user-selected, trusted local raster archive; never modify it."""
    def __init__(self, path, attribution):
        self.path = Path(path).resolve(strict=True)
        if not self.path.is_file():
            raise ValueError('Map archive must be a regular file')
        if not isinstance(attribution, str) or not attribution.strip() or len(attribution) > 1000:
            raise ValueError('Supply the map provider attribution (1 to 1000 characters)')
        self.attribution = attribution.strip()
        with closing(self._connect()) as db:
            # Standard MBTiles permits tables or views. Disable trusted schema
            # and extension loading; only fixed, parameterized queries are used.
            rows = db.execute("SELECT name,value FROM metadata WHERE name IN ('format','minzoom','maxzoom','center') AND length(value)<=1000 LIMIT 16").fetchall()
            meta = dict(rows)
            fmt = str(meta.get('format', '')).lower()
            if fmt not in ('png', 'jpg', 'jpeg'):
                raise ValueError('Only raster PNG/JPEG MBTiles are supported')
            self.mime = 'image/png' if fmt == 'png' else 'image/jpeg'
            self.minzoom = int(meta.get('minzoom', 0))
            self.maxzoom = int(meta.get('maxzoom', MAX_ZOOM))
            if not 0 <= self.minzoom <= self.maxzoom <= MAX_ZOOM:
                raise ValueError('Invalid map zoom range')
            self.center = [0.0, 0.0, self.minzoom]
            try:
                lon, lat, z = map(float, str(meta.get('center', '')).split(','))
                if coordinates(lat, lon) and math.isfinite(z):
                    self.center = [lat, lon, max(self.minzoom, min(self.maxzoom, int(z)))]
            except (ValueError, OverflowError):
                pass
            db.execute('SELECT zoom_level,tile_column,tile_row FROM tiles LIMIT 1').fetchone()

    def _connect(self):
        db = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=1)
        try:
            db.execute('PRAGMA query_only=ON')
            db.execute('PRAGMA trusted_schema=OFF')
            # Bound expensive queries against malformed archives.
            budget = 0
            def progress():
                nonlocal budget
                budget += 1
                return int(budget > 2000)
            db.set_progress_handler(progress, 1000)
            return db
        except Exception:
            db.close()
            raise

    def info(self):
        return {'minzoom': self.minzoom, 'maxzoom': self.maxzoom,
                'center': self.center, 'attribution': self.attribution}

    def tile(self, z, x, y):
        if not tile_coordinates(z, x, y) or not self.minzoom <= z <= self.maxzoom:
            return None
        # Browser XYZ rows run north to south; MBTiles uses TMS rows.
        row = (2 ** z - 1) - y
        with closing(self._connect()) as db:
            result = db.execute('SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND tile_row=? AND length(tile_data)<=? LIMIT 1',
                                (z, x, row, MAX_TILE_BYTES)).fetchone()
        if not result or not isinstance(result[0], bytes):
            return None
        data = result[0]
        if self.mime == 'image/png' and data.startswith(b'\x89PNG\r\n\x1a\n'):
            return data
        if self.mime == 'image/jpeg' and data.startswith(b'\xff\xd8\xff'):
            return data
        return None


def _read_json(path, limit, default):
    try:
        with Path(path).open('rb') as f:
            data = f.read(limit + 1)
    except FileNotFoundError:
        return default
    if len(data) > limit:
        raise ValueError('Local navigation file exceeds size limit')
    try:
        return json.loads(data)
    except RecursionError as exc:
        raise ValueError("Local navigation file is too deeply nested") from exc


def read_track(directory):
    """Return validated display points, preserving gaps; never write a track."""
    doc = _read_json(Path(directory) / 'track.json', MAX_TRACK_BYTES, {'points': []})
    if not isinstance(doc, dict) or not isinstance(doc.get('points'), list) or len(doc['points']) > 50000:
        raise ValueError('Invalid track snapshot')
    points = []
    gap = 0
    previous = None
    for p in doc['points']:
        if not isinstance(p, list) or len(p) != 5 or type(p[4]) is not int or p[4] < 0:
            raise ValueError('Invalid track point')
        lon, lat, _, _, seg = p
        if not coordinates(lat, lon):
            gap += 1
            previous = None
            continue
        if previous is None or seg != previous[2] or abs(lon - previous[0]) > 180:
            gap += 1
        points.append([lon, lat, gap])
        previous = (lon, lat, seg)
    return points


def _waypoint(name, lat, lon):
    if not isinstance(name, str) or not name.strip() or len(name) > 80 or any(ord(c) < 32 for c in name):
        raise ValueError('Waypoint name must contain 1 to 80 printable characters')
    if not coordinates(lat, lon):
        raise ValueError('Invalid waypoint coordinates for Web Mercator')
    return {'name': name.strip(), 'lat': lat, 'lon': lon}


def read_waypoints(directory):
    data = _read_json(Path(directory) / 'waypoints.json', MAX_WAYPOINT_BYTES, [])
    if not isinstance(data, list) or len(data) > MAX_WAYPOINTS:
        raise ValueError('Invalid waypoint file')
    result = []
    for item in data:
        if not isinstance(item, dict):
            raise ValueError('Invalid waypoint')
        result.append(_waypoint(item.get('name'), item.get('lat'), item.get('lon')))
    if len({p['name'] for p in result}) != len(result):
        raise ValueError('Duplicate waypoint names')
    return result


@contextmanager
def directory_lock(directory, filename):
    import fcntl  # Local writers are supported on Linux and macOS.
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(directory / filename, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def change_waypoint(directory, name, lat=None, lon=None, remove=False):
    """Serialize cooperating local writers and replace the file atomically."""
    with directory_lock(directory, '.waypoints-lock'):
        return _change_waypoint(Path(directory), name, lat, lon, remove)


def _change_waypoint(directory, name, lat, lon, remove):
    points = read_waypoints(directory)
    if remove:
        remaining = [p for p in points if p['name'] != name]
        if len(remaining) == len(points):
            raise ValueError('Waypoint not found')
        points = remaining
    else:
        point = _waypoint(name, lat, lon)
        if any(p['name'] == point['name'] for p in points):
            raise ValueError('Waypoint name already exists')
        if len(points) >= MAX_WAYPOINTS:
            raise ValueError('Waypoint limit reached')
        points.append(point)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=directory, prefix='.waypoints-', delete=False) as f:
            tmp = f.name
            os.fchmod(f.fileno(), 0o600)
            json.dump(points, f, ensure_ascii=False, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, directory / 'waypoints.json')
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
    return points
