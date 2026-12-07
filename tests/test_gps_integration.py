"""Exercise the actual optional NMEA parser without opening an I2C device."""
import importlib.util
import json
import unittest
from datetime import datetime, timezone

from drivers.gps import GPS


def sentence(body):
    checksum = 0
    for char in body:
        checksum ^= ord(char)
    return f'${body}*{checksum:02X}'


@unittest.skipUnless(importlib.util.find_spec('pynmea2'), 'optional pynmea2 not installed')
class GPSParserIntegrationTests(unittest.TestCase):
    def setUp(self):
        import pynmea2
        self.parser = pynmea2
        self.gps = GPS(start=False)

    def test_real_gga(self):
        self.gps._parse(sentence('GPGGA,120000,1230.000,S,04515.000,W,1,08,1.2,10.0,M,0,M,,'), self.parser)
        state = self.gps.snapshot()
        self.assertTrue(state['fix'])
        self.assertEqual((state['lat'], state['lon']), (-12.5, -45.25))
        self.assertEqual(state['sats'], 8)
        json.dumps(state, allow_nan=False)

    def test_real_rmc(self):
        self.gps._parse(sentence('GPRMC,120000,A,0000.000,N,00000.000,E,5.0,90.0,010126,,,A'), self.parser)
        state = self.gps.snapshot()
        self.assertEqual(state['speed_kmh'], 9.3)
        self.assertEqual(state['heading'], 90.0)
        self.assertEqual(self.gps.utc[0], datetime(2026, 1, 1, 12, tzinfo=timezone.utc).timestamp())

    def test_real_parser_invalid_fix(self):
        self.gps._parse(sentence('GPGGA,120000,0000.000,N,00000.000,E,1,08,1.0,0,M,0,M,,'), self.parser)
        self.assertTrue(self.gps.snapshot()['fix'])
        self.gps._parse(sentence('GPRMC,120000,V,0000.000,N,00000.000,E,0,0,010126,,,N'), self.parser)
        self.assertFalse(self.gps.snapshot()['fix'])
        self.assertIsNone(self.gps.snapshot()['lat'])


if __name__ == '__main__':
    unittest.main()
