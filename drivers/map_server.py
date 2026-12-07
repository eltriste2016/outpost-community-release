"""Loopback-only, read-only offline map viewer. Not a multi-user web server."""
import json
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from drivers.offline_maps import MBTiles, read_track, read_waypoints, coordinates

WEB = Path(__file__).resolve().parent.parent / 'web'
TILE = re.compile(r'/tiles/([0-9]{1,2})/([0-9]{1,7})/([0-9]{1,7})')


def make_server(archive, directory, gps=None, port=8765):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def log_message(self, *args):
            pass  # Never log tile requests or local location data.

        def reply(self, status, data=b'', mime='text/plain; charset=utf-8'):
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(data)))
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

        def do_GET(self):
            host = f'127.0.0.1:{self.server.server_port}'
            if (self.headers.get_all('Host') != [host]
                    or self.headers.get('Sec-Fetch-Site') not in (None, 'none', 'same-origin')
                    or self.headers.get('Origin') not in (None, 'http://' + host)):
                self.reply(403, b'Forbidden')
                return
            try:
                assets = {'/': ('map.html', 'text/html; charset=utf-8'),
                          '/map.js': ('map.js', 'text/javascript; charset=utf-8'),
                          '/map.css': ('map.css', 'text/css; charset=utf-8')}
                if self.path in assets:
                    name, mime = assets[self.path]
                    self.reply(200, (WEB / name).read_bytes(), mime)
                elif self.path == '/api/map':
                    self.json_reply(archive.info())
                elif self.path == '/api/navigation':
                    state = gps.snapshot() if gps is not None else {}
                    fix = None
                    if state.get('ok') is True and state.get('fix') is True and coordinates(state.get('lat'), state.get('lon')):
                        fix = {'lat': state['lat'], 'lon': state['lon']}
                    self.json_reply({'gps_enabled': gps is not None, 'fix': fix,
                                     'track': read_track(directory), 'waypoints': read_waypoints(directory)})
                elif (match := TILE.fullmatch(self.path)):
                    data = archive.tile(*map(int, match.groups()))
                    self.reply(200, data, archive.mime) if data is not None else self.reply(404)
                else:
                    self.reply(404)
            except (OSError, ValueError, sqlite3.Error):
                self.reply(503, b'Local map data unavailable')

        def do_POST(self):
            self.reply(405)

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
