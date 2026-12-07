import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from drivers.gps import GPS, _meters, _sys_of_prn
from drivers.track import Track


def fix(lat=0.0, lon=0.0, **overrides):
    return {"fix": True, "lat": lat, "lon": lon, "sats": 8, "hdop": 1,
            "snr": 40, "speed_kmh": 5, **overrides}


class NavigationTests(unittest.TestCase):
    def test_receiver_starts_without_fix(self):
        gps = GPS(start=False)
        self.assertFalse(gps.state["fix"])
        self.assertIsNone(gps.state["lat"])

    def test_command_checksum(self):
        gps = GPS(start=False)
        gps.send("PMTK313,1")
        body, checksum = gps.outbox[0].strip().split(b"*")
        expected = 0
        for byte in body[1:]:
            expected ^= byte
        self.assertEqual(int(checksum, 16), expected)

    def test_satellite_mapping(self):
        self.assertEqual(_sys_of_prn(70), "GLONASS")
        self.assertIsNone(_sys_of_prn(999))
        self.assertAlmostEqual(_meters(0, 0, 0.001, 0), 111.32)

    def test_track_persistence_and_export(self):
        with tempfile.TemporaryDirectory() as directory:
            track = Track(directory)
            track.add(fix())
            track.add(fix(lon=0.0002))
            track.save()
            restored = Track(directory)
            self.assertEqual(restored.summary()["n"], 2)
            self.assertGreater(restored.summary()["km"], 0)
            root = ET.fromstring(restored.gpx("Example & test"))
            ns = {"g": "http://www.topografix.com/GPX/1/1"}
            self.assertEqual(len(root.findall(".//g:trkpt", ns)), 2)
            if os.name == "posix":
                self.assertEqual(stat.S_IMODE((Path(directory) / "track.json").stat().st_mode), 0o600)

    def test_rejects_bad_fixes(self):
        with tempfile.TemporaryDirectory() as directory:
            track = Track(directory)
            track.add(fix(hdop=9))
            track.add(fix(sats=2))
            track.add(fix(snr=10))
            self.assertEqual(track.summary()["n"], 0)

    def test_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            track = Track(directory)
            track.add(fix())
            track.save()
            track.clear()
            self.assertEqual(Track(directory).summary()["n"], 0)

    def test_demo(self):
        result = subprocess.run([sys.executable, "fieldtablet.py", "demo"],
                                capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout)["n"], 3)


if __name__ == "__main__":
    unittest.main()
