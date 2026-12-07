"""Dashboard recording, privacy boundaries and local HTTP regression tests."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from drivers.dashboard import Dashboard
from drivers.map_server import make_server
from drivers.offline_maps import read_waypoints, directory_lock


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.fix = {'ok': True, 'fix': True, 'lat': 0., 'lon': 0., 'sats': 8,
                    'hdop': 1., 'snr': 40, 'speed_kmh': 5.}
        self.gps = SimpleNamespace(snapshot=lambda: dict(self.fix))
        self.dashboard = Dashboard(self.directory, self.gps)
        self.addCleanup(self.dashboard.close)

    def test_opt_in_recording_and_resume_segment(self):
        d = self.dashboard
        d.sample()
        self.assertEqual(d.track.summary()['n'], 0)
        d.set_recording(True)
        d.sample()
        self.fix['lon'] = .0002
        d.sample()
        d.set_recording(False)
        self.assertEqual(d.track.summary()['n'], 2)
        self.assertTrue((self.directory/'track.json').exists())
        d.set_recording(True)
        d.sample()  # even if stationary at the previous location, start a new segment
        d.set_recording(False)
        self.assertEqual(d.track.points[-1][4], 1)
        self.assertEqual(d.track.summary()['n'], 3)
        self.assertEqual(Dashboard(self.directory).track.summary()['n'], 3)

    def test_no_fix_no_record(self):
        self.dashboard.set_recording(True)
        self.fix['fix'] = False
        self.dashboard.sample()
        self.assertEqual(self.dashboard.track.summary()['n'], 0)
        self.assertIsNone(self.dashboard.navigation()['fix'])

    def test_no_hardware_recording_rejected(self):
        d = Dashboard(self.directory)
        with self.assertRaises(ValueError):
            d.set_recording(True)
        self.assertFalse(d.navigation()['recording'])

    def test_stationary_flush(self):
        d = self.dashboard
        d.set_recording(True)
        d.sample()
        d.track.dirty_t -= 61
        d.sample()
        self.assertIsNone(d.track.dirty_t)
        self.assertTrue((self.directory/'track.json').exists())

    def test_save_failure_stops_recording(self):
        d = self.dashboard
        d.set_recording(True)
        d.sample()
        d.track.dirty_t -= 61
        with patch.object(d.track, 'save', return_value=False):
            d.sample()
            self.assertFalse(d.recording)
            self.assertIsNotNone(d.error)
            with self.assertRaises(OSError):
                d.set_recording(False)
        d.set_recording(False)
        self.assertIsNone(d.error)

    def test_corrupt_track_preserved(self):
        p = self.directory/'track.json'
        p.write_text('{bad')
        with self.assertRaises(ValueError):
            Dashboard(self.directory)
        self.assertEqual(p.read_text(), '{bad')

    def test_corrupt_waypoint_does_not_hide_gps(self):
        (self.directory/'waypoints.json').write_text('{bad')
        state = self.dashboard.navigation()
        self.assertTrue(state['waypoint_error'])
        self.assertEqual(state['fix'], {'lat':0.,'lon':0.})
        with self.assertRaises(ValueError):
            self.dashboard.waypoint({'name':'Example','lat':0,'lon':0})

    def test_cooperating_waypoint_writers_locked(self):
        with directory_lock(self.directory, '.waypoints-lock'):
            with self.assertRaises(OSError):
                self.dashboard.waypoint({'name':'Example','lat':0,'lon':0})
        self.dashboard.waypoint({'name':'Example','lat':0,'lon':0})
        self.assertEqual(len(read_waypoints(self.directory)),1)

    def test_fix_loss_starts_new_segment(self):
        d = self.dashboard
        d.set_recording(True)
        d.sample()
        self.fix['fix'] = False
        d.sample()
        self.fix['fix'] = True
        d.sample()
        self.assertEqual([p[4] for p in d.track.points], [0,1])

    def test_http_dashboard(self):
        d = self.dashboard
        server = make_server(None, self.directory, self.gps, port=0, dashboard=d)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def cleanup():
            server.shutdown(); server.server_close(); thread.join(2)
        self.addCleanup(cleanup)
        origin = f'http://127.0.0.1:{server.server_port}'
        headers = {'Origin':origin,'Content-Type':'application/json','X-Outpost-Token':d.token}
        def req(path, body=None, hdr=None):
            conn = http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=3)
            try:
                conn.request('GET' if body is None else 'POST',path,body=body,headers=hdr or {})
                r=conn.getresponse()
                return r.status,dict(r.getheaders()),r.read()
            finally:
                conn.close()
        self.assertIn(b'Community Dashboard',req('/')[2])
        self.assertEqual(req('/dashboard.js')[0],200)
        self.assertEqual(req('/dashboard.css')[0],200)
        self.assertTrue(json.loads(req('/api/map')[2])['blank'])
        self.assertEqual(req('/tiles/1/0/0')[0],404)
        self.assertEqual(req('/api/session',hdr={'Origin':'https://invalid.example'})[0],403)
        self.assertEqual(json.loads(req('/api/session')[2])['token'],d.token)
        for h in [{}, {**headers,'Origin':'https://invalid.example'}, {**headers,'X-Outpost-Token':'wrong'}, {**headers,'Sec-Fetch-Site':'cross-site'}]:
            self.assertEqual(req('/api/recording','{"enabled":true}',h)[0],403)
        self.assertFalse(d.recording)
        for body in ['[]','{"enabled":1}','{"enabled":true,"extra":1}','{bad',' '*4097]:
            self.assertEqual(req('/api/recording',body,headers)[0],400)
        self.assertEqual(req('/api/recording','{"enabled":true}',headers)[0],200)
        d.sample()
        self.assertTrue(json.loads(req('/api/navigation')[2])['recording'])
        self.assertEqual(req('/api/recording','{"enabled":false}',headers)[0],200)
        self.assertFalse(d.recording)
        self.assertEqual(req('/api/waypoint','{"name":"Example","lat":0,"lon":0}',headers)[0],200)
        self.assertEqual(len(read_waypoints(self.directory)),1)
        self.assertEqual(req('/api/waypoint','{"name":"Example"}',headers)[0],200)
        self.assertEqual(read_waypoints(self.directory),[])
        status,h,body=req('/api/track.gpx')
        self.assertEqual(status,200)
        self.assertIn('attachment',h['Content-Disposition'])
        self.assertIn(b'<trkpt',body)


if __name__ == '__main__':
    unittest.main()
