"""Synthetic local maps and loopback HTTP tests; no external map data."""
import base64
from contextlib import closing
import http.client
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from drivers.offline_maps import (MBTiles, change_waypoint, coordinates, read_track,
                                  read_waypoints, tile_coordinates, MAX_TILE_BYTES)
from drivers.map_server import make_server

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aT1sAAAAASUVORK5CYII=')


def fixture(path, fmt='png'):
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript('CREATE TABLE metadata(name TEXT,value TEXT); CREATE TABLE tiles(zoom_level INTEGER,tile_column INTEGER,tile_row INTEGER,tile_data BLOB); CREATE UNIQUE INDEX tile_idx ON tiles(zoom_level,tile_column,tile_row);')
        db.executemany('INSERT INTO metadata VALUES (?,?)', [('format',fmt),('minzoom','1'),('maxzoom','2'),('center','0,0,1')])
        db.executemany('INSERT INTO tiles VALUES (?,?,?,?)', [(1,0,1,PNG),(1,0,0,b'<svg/>'),(1,1,0,PNG + b'0'*MAX_TILE_BYTES)])


class OfflineMapsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / 'synthetic map #1.mbtiles'
        fixture(self.path)
        self.archive = MBTiles(self.path, 'Synthetic fixture')

    def test_xyz_to_tms(self):
        self.assertEqual(self.archive.tile(1,0,0), PNG)
        self.assertIsNone(self.archive.tile(1,0,1))
        self.assertIsNone(self.archive.tile(1,1,0))
        self.assertIsNone(self.archive.tile(1,1,1))  # oversized

    def test_bounds(self):
        for xyz in [(23,0,0),(-1,0,0),(1,2,0),(1,0,-1),(True,0,0),(1,0,1.0)]:
            self.assertFalse(tile_coordinates(*xyz))
            self.assertIsNone(self.archive.tile(*xyz))
        self.assertIsNone(self.archive.tile(0,0,0))
        self.assertTrue(coordinates(0,0))
        for lat,lon in [(90,0),(0,181),(float('nan'),0),(True,0),(10**1000,0)]:
            self.assertFalse(coordinates(lat,lon))

    def test_read_only_archive(self):
        before = self.path.read_bytes()
        self.archive.tile(1,0,0)
        self.assertEqual(before,self.path.read_bytes())
        db = self.archive._connect()
        try:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute('DELETE FROM tiles')
        finally:
            db.close()

    def test_reject_vector_and_missing_attribution(self):
        other = self.directory / 'vector.mbtiles'
        fixture(other,'pbf')
        with self.assertRaises(ValueError):
            MBTiles(other,'Synthetic')
        with self.assertRaises(ValueError):
            MBTiles(self.path,' ')

    def test_metadata(self):
        self.assertEqual(self.archive.info(), {'minzoom':1,'maxzoom':2,'center':[0.0,0.0,1],'attribution':'Synthetic fixture'})

    def test_waypoints_persist_and_remove(self):
        self.assertEqual(read_waypoints(self.directory),[])
        change_waypoint(self.directory,'Example',0,0)
        self.assertEqual(read_waypoints(self.directory),[{'name':'Example','lat':0,'lon':0}])
        if os.name == 'posix':
            self.assertEqual((self.directory/'waypoints.json').stat().st_mode & 0o777,0o600)
        with self.assertRaises(ValueError):
            change_waypoint(self.directory,'Example',1,1)
        self.assertEqual(change_waypoint(self.directory,'Example',remove=True),[])
        with self.assertRaises(ValueError):
            change_waypoint(self.directory,'Example',remove=True)

    def test_corrupt_waypoints_not_overwritten(self):
        path = self.directory/'waypoints.json'
        path.write_text('{bad')
        with self.assertRaises(ValueError):
            change_waypoint(self.directory,'Example',0,0)
        self.assertEqual(path.read_text(),'{bad')

    def test_invalid_waypoint(self):
        for name,lat,lon in [('',0,0),('bad\nname',0,0),('Example',91,0),('Example',0,float('inf'))]:
            with self.assertRaises(ValueError):
                change_waypoint(self.directory,name,lat,lon)
        self.assertFalse((self.directory/'waypoints.json').exists())

    def test_track_gaps_and_dateline(self):
        points = [[0,0,1,None,0],[1,0,2,None,0],[179,0,3,None,1],[-179,0,4,None,1],[-178,89,5,None,1],[-177,0,6,None,1]]
        (self.directory/'track.json').write_text(json.dumps({'points':points}))
        result = read_track(self.directory)
        self.assertEqual(len(result),5)
        self.assertEqual(result[0][2],result[1][2])
        self.assertNotEqual(result[1][2],result[2][2])
        self.assertNotEqual(result[2][2],result[3][2])
        self.assertNotEqual(result[3][2],result[4][2])

    def test_http_local_viewer(self):
        gps = SimpleNamespace(snapshot=lambda:{'ok':True,'fix':True,'lat':0,'lon':0})
        server = make_server(self.archive,self.directory,gps,port=0)
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        def cleanup():
            server.shutdown(); server.server_close(); thread.join(2)
        self.addCleanup(cleanup)
        self.assertEqual(server.server_address[0],'127.0.0.1')
        def request(path, headers=None, method='GET'):
            conn = http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=3)
            try:
                conn.request(method,path,headers=headers or {})
                r=conn.getresponse()
                return r.status,dict(r.getheaders()),r.read()
            finally:
                conn.close()
        status,headers,body=request('/')
        self.assertEqual(status,200)
        self.assertIn(b'OUTPOST',body)
        self.assertEqual(headers['Cache-Control'],'no-store')
        self.assertIn("default-src 'none'",headers['Content-Security-Policy'])
        self.assertEqual(request('/map.js')[0],200)
        self.assertEqual(request('/map.css')[0],200)
        self.assertEqual(request('/tiles/1/0/0')[2],PNG)
        self.assertEqual(request('/tiles/1/0/1')[0],404)
        self.assertEqual(request('/tiles/99/0/0')[0],404)
        self.assertEqual(request('/../requirements.txt')[0],404)
        self.assertEqual(request('/api/navigation',{'Host':'example.invalid'})[0],403)
        self.assertEqual(request('/api/navigation',{'Sec-Fetch-Site':'cross-site'})[0],403)
        self.assertEqual(request('/api/navigation',{'Origin':'https://example.invalid'})[0],403)
        self.assertEqual(request('/api/navigation',method='POST')[0],405)
        self.assertEqual(json.loads(request('/api/navigation')[2])['fix'],{'lat':0,'lon':0})
        gps.snapshot=lambda:{'ok':True,'fix':False,'lat':0,'lon':0}
        self.assertIsNone(json.loads(request('/api/navigation')[2])['fix'])
        (self.directory/'waypoints.json').write_text('{bad')
        self.assertEqual(request('/api/navigation')[0],503)


if __name__ == '__main__':
    unittest.main()
