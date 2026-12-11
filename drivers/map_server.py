"""Loopback-only, read-only offline map viewer. Not a multi-user web server."""
import hmac
import json
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from drivers.offline_maps import MBTiles, read_track, read_waypoints, coordinates, directory_lock

WEB = Path(__file__).resolve().parent.parent / 'web'
TILE = re.compile(r'/tiles/([0-9]{1,2})/([0-9]{1,7})/([0-9]{1,7})')


def make_server(archive, directory, gps=None, port=8765, dashboard=None):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def log_message(self, *args):
            pass  # Never log tile requests or local location data.

        def reply(self, status, data=b'', mime='text/plain; charset=utf-8', download=False):
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(data)))
            if download:
                self.send_header('Content-Disposition', 'attachment; filename=outpost-track.gpx')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
            self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(data)

        def json_reply(self, value):
            self.reply(200, json.dumps(value, allow_nan=False).encode(), 'application/json')

        def allowed(self):
            host = f'127.0.0.1:{self.server.server_port}'
            return (self.headers.get_all('Host') == [host]
                    and self.headers.get('Sec-Fetch-Site') in (None, 'none', 'same-origin')
                    and self.headers.get('Origin') in (None, 'http://' + host))

        def do_GET(self):
            if not self.allowed():
                self.reply(403, b'Forbidden')
                return
            try:
                assets = {'/': ('map.html', 'text/html; charset=utf-8'),
                          '/map.js': ('map.js', 'text/javascript; charset=utf-8'),
                          '/map.css': ('map.css', 'text/css; charset=utf-8')}
                if dashboard is not None:
                    assets.update({'/': ('dashboard.html', 'text/html; charset=utf-8'),
                                   '/dashboard.js': ('dashboard.js', 'text/javascript; charset=utf-8'),
                                   '/dashboard.css': ('dashboard.css', 'text/css; charset=utf-8')})
                if self.path in assets:
                    name, mime = assets[self.path]
                    self.reply(200, (WEB / name).read_bytes(), mime)
                elif self.path == '/api/map':
                    self.json_reply(archive.info() if archive is not None else
                                    {'minzoom': 0, 'maxzoom': 18, 'center': [0, 0, 2],
                                     'attribution': 'No map archive loaded', 'blank': True})
                elif dashboard is not None and self.path == '/api/session':
                    self.json_reply({'token': dashboard.token})
                elif dashboard is not None and self.path == '/api/track.gpx':
                    with dashboard.lock:
                        self.reply(200, dashboard.track.gpx().encode(), 'application/gpx+xml', download=True)
                elif self.path == '/api/navigation' and dashboard is not None:
                    self.json_reply(dashboard.navigation())
                elif self.path == '/api/navigation':
                    state = gps.snapshot() if gps is not None else {}
                    fix = None
                    if state.get('ok') is True and state.get('fix') is True and coordinates(state.get('lat'), state.get('lon')):
                        fix = {'lat': state['lat'], 'lon': state['lon']}
                    self.json_reply({'gps_enabled': gps is not None, 'fix': fix,
                                     'track': read_track(directory), 'waypoints': read_waypoints(directory)})
                elif (match := TILE.fullmatch(self.path)):
                    data = archive.tile(*map(int, match.groups())) if archive is not None else None
                    self.reply(200, data, archive.mime) if data is not None else self.reply(404)
                else:
                    self.reply(404)
            except (OSError, ValueError, sqlite3.Error):
                self.reply(503, b'Local map data unavailable')

        def do_POST(self):
            if dashboard is None:
                self.reply(405)
                return
            host = f'http://127.0.0.1:{self.server.server_port}'
            token = self.headers.get('X-Outpost-Token', '')
            if (not self.allowed() or self.headers.get_all('Origin') != [host]
                    or not token.isascii() or not hmac.compare_digest(token, dashboard.token)):
                self.reply(403, b'Forbidden')
                return
            if self.path not in ('/api/recording', '/api/waypoint'):
                self.reply(404)
                return
            try:
                lengths = self.headers.get_all('Content-Length') or []
                if (len(lengths) != 1 or not re.fullmatch(r'[0-9]{1,4}', lengths[0])
                        or not 1 <= int(lengths[0]) <= 4096 or self.headers.get('Transfer-Encoding')
                        or self.headers.get_content_type() != 'application/json'):
                    self.reply(400, b'Invalid request body')
                    return
                raw = self.rfile.read(int(lengths[0]))
                if len(raw) != int(lengths[0]):
                    raise ValueError('Incomplete body')
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError('Expected object')
                if self.path == '/api/recording':
                    if set(data) != {'enabled'} or type(data['enabled']) is not bool:
                        raise ValueError('Expected boolean')
                    dashboard.set_recording(data['enabled'])
                else:
                    dashboard.waypoint(data)
                self.json_reply({'ok': True})
            except (ValueError, RecursionError):
                self.reply(400, b'Invalid operation or local data')
            except OSError:
                self.reply(503, b'Local storage unavailable')

    return HTTPServer(('127.0.0.1', port), Handler)


def serve(path, attribution, directory, port, live_gps=False):
    archive = MBTiles(path, attribution)
    gps = None
    if live_gps:
        from drivers.gps import GPS
        gps = GPS()
    with make_server(archive, directory, gps, port) as server:
        print(f'Offline map: http://127.0.0.1:{server.server_port}/', flush=True)
        print('Local browser only. Press Ctrl+C to stop.', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def serve_dashboard(path, attribution, directory, port, live_gps=False):
    from drivers.dashboard import Dashboard
    archive = MBTiles(path, attribution) if path is not None else None
    gps = None
    if live_gps:
        from drivers.gps import GPS
        gps = GPS()
    with directory_lock(directory, ".outpost-dashboard.lock"):
        _run_dashboard(archive, directory, gps, port, Dashboard)


def _run_dashboard(archive, directory, gps, port, dashboard_class):
    dashboard = dashboard_class(directory, gps)
    try:
        with make_server(archive, directory, gps, port, dashboard) as server:
            dashboard.start_worker()
            print(f'OUTPOST dashboard: http://127.0.0.1:{server.server_port}/', flush=True)
            print('Local browser only. Recording starts only on request. Ctrl+C to stop.', flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    finally:
        dashboard.close()
