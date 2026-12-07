import json
import math
import stat
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from drivers.track import Track, _dist


def fix(**overrides):
    return {"fix": True, "lat": 0.0, "lon": 0.0, "sats": 8,
            "hdop": 1, "snr": 40, "speed_kmh": 5, **overrides}


class TrackReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.track = Track(self.directory.name)
        self.path = Path(self.directory.name) / "track.json"

    def test_invalid_fixes_rejected(self):
        for bad in ({"lat": 91}, {"lon": -181}, {"lat": float("nan")},
                    {"lon": float("inf")}, {"lat": "bad"}, {"lat": True},
                    {"hdop": float("nan")}, {"hdop": 0}, {"sats": "8"},
                    {"snr": float("inf")}, {"speed_kmh": -1}, {"ok": False}):
            with self.subTest(bad=bad):
                self.track.add(fix(**bad))
                self.assertEqual(self.track.summary()["n"], 0)

    def test_bad_altitude_does_not_poison_snapshot(self):
        self.track.add(fix(alt=float("nan")))
        self.assertTrue(self.track.save())
        self.assertIsNone(json.loads(self.path.read_text())["points"][0][3])
        ElementTree.fromstring(self.track.gpx())

    def test_corrupt_snapshots_do_not_crash_or_change_file(self):
        for raw in ('[]', '{"points": null}', '{"points": [[0, 0, 1, null, 0], ["bad", 0, 2, null, 0]]}',
                    '{"points": [[0, 0, 999999999999, null, 0]]}', '{"points": [], "rev": -1}'):
            with self.subTest(raw=raw):
                self.path.write_text(raw)
                with self.assertLogs('drivers.track', level='WARNING'):
                    restored = Track(self.directory.name)
                self.assertEqual(restored.summary()["n"], 0)
                self.assertEqual(self.path.read_text(), raw)

    def test_clear_resets_movement_state(self):
        self.track.add(fix())
        self.track.jump = (0.1, 0.1, 0)
        self.track.clear()
        self.assertFalse(self.track.speeds)
        self.assertIsNone(self.track.jump)
        self.assertEqual(Track(self.directory.name).summary()["n"], 0)

    def test_clear_reports_failed_persistence(self):
        self.track.add(fix())
        self.assertTrue(self.track.save())
        with patch('drivers.track.os.replace', side_effect=OSError('test')):
            with self.assertLogs('drivers.track', level='WARNING'):
                with self.assertRaises(OSError):
                    self.track.clear()
        self.assertEqual(Track(self.directory.name).summary()["n"], 1)
        self.assertTrue(self.track.save())
        self.assertEqual(Track(self.directory.name).summary()["n"], 0)

    def test_concurrent_add_save_and_summary(self):
        def record(i):
            self.track.add(fix(lon=i / 1000))
            self.track.save()
            self.track.since(0)
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(record, range(100)))
        self.assertTrue(self.track.save())
        restored = Track(self.directory.name)
        self.assertEqual(restored.summary()["n"], self.track.summary()["n"])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_clock_rollback_starts_new_segment(self):
        with patch('drivers.track.time.time', return_value=1000):
            self.track.add(fix())
        with patch('drivers.track.time.time', return_value=900):
            self.track.add(fix(lon=0.001))
        self.assertEqual(self.track.points[-1][4], 1)
        self.assertEqual(self.track.summary()["km"], 0)

    def test_antipodal_distance(self):
        self.assertAlmostEqual(_dist(0, 0, 0, 180), math.pi * 6371000)

    def test_normal_persistence_and_export(self):
        self.track.add(fix())
        self.track.add(fix(lon=0.0002))
        self.assertTrue(self.track.save())
        restored = Track(self.directory.name)
        self.assertEqual(restored.summary()["n"], 2)
        self.assertGreater(restored.summary()["km"], 0)
        root = ElementTree.fromstring(restored.gpx('Example & test'))
        self.assertEqual(len(root.findall('.//{http://www.topografix.com/GPX/1/1}trkpt')), 2)


if __name__ == '__main__':
    unittest.main()
