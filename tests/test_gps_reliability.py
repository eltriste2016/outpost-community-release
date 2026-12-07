"""Hardware independent GPS regression tests with synthetic NMEA sentences."""
import datetime
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from drivers.gps import GPS, FIX_TIMEOUT_S, RECEIVER_TIMEOUT_S, _checksum_ok


def sentence(body):
    checksum = 0
    for char in body:
        checksum ^= ord(char)
    return f'${body}*{checksum:02X}'


class Parser:
    """Stub the optional NMEA parser; driver checksum and fields are real."""
    @staticmethod
    def parse(line, check=False):
        if not check or not _checksum_ok(line):
            raise ValueError('invalid checksum')
        return SimpleNamespace(sentence_type=line[3:6],
                               datetime=datetime.datetime(2026, 1, 1, 12))


class GPSReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.gps = GPS(start=False)
        self.now = 100.0
        clock = patch('drivers.gps.time.monotonic', side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def feed(self, body):
        self.gps._parse(sentence(body), Parser)

    def gga(self, lat='0000.000', ns='N', lon='00000.000', ew='E',
            quality='1', sats='8', hdop='1.2', alt='10.0'):
        self.feed(f'GPGGA,120000,{lat},{ns},{lon},{ew},{quality},{sats},{hdop},{alt},M,0,M,,')

    def rmc(self, status='A', speed='0.0', heading='90.0'):
        self.feed(f'GPRMC,120000,{status},0000.000,N,00000.000,E,{speed},{heading},010126,,,A')

    def test_valid_zero_coordinates(self):
        self.gga()
        state = self.gps.snapshot()
        self.assertTrue(state['ok'])
        self.assertTrue(state['fix'])
        self.assertEqual((state['lat'], state['lon']), (0.0, 0.0))
        self.assertEqual(state['acc_m'], 3.6)
        self.assertEqual(state['fix_age_s'], 0)

    def test_stale_fix_expires_without_receiver_error(self):
        self.gga()
        self.now += FIX_TIMEOUT_S
        self.feed('GPGSV,1,1,01,01,45,100,40')
        state = self.gps.snapshot()
        self.assertTrue(state['ok'])
        self.assertFalse(state['fix'])
        self.assertIsNone(state['lat'])
        self.assertIsNone(state['acc_m'])
        self.assertIsNone(state['fix_age_s'])

    def test_silent_receiver_and_recovery(self):
        self.gga()
        self.now += RECEIVER_TIMEOUT_S
        self.assertFalse(self.gps.snapshot()['ok'])
        self.assertFalse(self.gps.snapshot()['fix'])
        self.gga(lat='1230.000', ns='S', lon='04515.000', ew='W')
        state = self.gps.snapshot()
        self.assertTrue(state['ok'])
        self.assertEqual((state['lat'], state['lon']), (-12.5, -45.25))

    def test_invalid_gga_clears_position(self):
        for invalid in ({'quality':'0'}, {'quality':'6'}, {'lat':''}, {'lat':'9060.0'},
                        {'lat':'9000.1'}, {'lon':'18100.0'}, {'ns':'X'}, {'sats':'0'},
                        {'sats':'bad'}, {'lon':'00060.0'}):
            with self.subTest(invalid=invalid):
                self.gga()
                self.gga(**invalid)
                self.assertFalse(self.gps.snapshot()['fix'])
                self.assertIsNone(self.gps.snapshot()['lon'])

    def test_bad_optional_numbers_never_produce_nonfinite_json(self):
        self.gga(hdop='nan', alt='inf')
        state = self.gps.snapshot()
        self.assertTrue(state['fix'])
        self.assertIsNone(state['hdop'])
        self.assertIsNone(state['alt'])
        self.assertIsNone(state['acc_m'])
        json.dumps(state, allow_nan=False)

    def test_checksum_rejected_for_all_sentence_types(self):
        for body in ('GPGGA,120000,0000.000,N,00000.000,E,1,8,1,0,M,0,M,,',
                     'GPGSV,1,1,01,01,45,100,40', 'GPGSA,A,3,01,,,,,,,,,,,,1,1,1', 'PMTK001,353,3'):
            valid = sentence(body)
            invalid = valid[:-2] + ('00' if valid[-2:] != '00' else '01')
            self.gps._parse(invalid, Parser)
            self.gps._parse(valid.split('*')[0], Parser)
        state = self.gps.snapshot()
        self.assertFalse(state['ok'])
        self.assertFalse(state['fix'])
        self.assertEqual(state['setup'], {})
        self.assertIsNone(state['snr'])
        self.assertEqual(state['systems'], {})

    def test_satellite_expiry_and_invalid_signal(self):
        self.feed('GPGSV,1,1,02,01,45,100,40,02,45,100,999')
        self.assertEqual(self.gps.snapshot()['snr'], 10.0)
        self.now += 16
        self.assertIsNone(self.gps.snapshot()['snr'])
        self.assertEqual(self.gps.snapshot()['systems'], {})
        self.assertEqual(self.gps._snr, {})

    def test_rmc_void_invalidates_position_and_motion(self):
        self.gga()
        self.rmc(speed='5.0')
        self.assertEqual(self.gps.snapshot()['speed_kmh'], 9.3)
        self.rmc(status='V')
        state = self.gps.snapshot()
        self.assertFalse(state['fix'])
        self.assertIsNone(state['speed_kmh'])
        self.assertIsNone(self.gps.utc)

    def test_motion_expires_independently(self):
        self.rmc(speed='5.0')
        self.gga()
        self.now += 4
        self.gga()
        self.now += 2
        state = self.gps.snapshot()
        self.assertTrue(state['fix'])
        self.assertIsNone(state['speed_kmh'])
        self.assertIsNone(state['heading'])
        self.assertIsNone(self.gps.utc)

    def test_bad_motion_and_missing_heading(self):
        self.rmc(heading='90')
        self.rmc(heading='')
        self.assertIsNone(self.gps.snapshot()['heading'])
        self.rmc(speed='nan')
        self.assertIsNone(self.gps.snapshot()['speed_kmh'])

    def test_disconnect_clears_all_navigation_state(self):
        self.gga()
        self.rmc()
        self.feed('GPGSV,1,1,01,01,45,100,40')
        self.gps.setup()
        self.gps._disconnect()
        state = self.gps.snapshot()
        self.assertFalse(state['ok'])
        self.assertFalse(state['fix'])
        self.assertIsNone(state['lat'])
        self.assertIsNone(state['snr'])
        self.assertEqual(state['setup'], {})
        self.assertEqual(self.gps.outbox, [])
        self.gga()
        self.assertTrue(self.gps.snapshot()['fix'])

    def test_valid_setup_reply_and_fallback(self):
        self.gps.setup()
        self.feed('PMTK001,353,2')
        self.assertTrue(self.gps._fallback_sent)
        self.assertEqual(len(self.gps.outbox), 4)
        self.feed('PMTK001,353,2')
        self.assertEqual(len(self.gps.outbox), 4)
        self.feed('PMTK001,353,3')
        self.assertEqual(self.gps.snapshot()['setup']['353'], 'ok')

    def test_valid_gsa_satellites_expire(self):
        body = ','.join(['GPGSA', 'A', '3', '01', '02'] + [''] * 10 + ['1.0', '1.0', '1.0'])
        self.feed(body)
        self.assertEqual(self.gps.snapshot()['systems']['GPS']['used'], 2)
        self.now += 5
        self.assertEqual(self.gps.snapshot()['systems'], {})

    def test_snapshot_is_independent(self):
        self.gps.setup()
        snapshot = self.gps.snapshot()
        snapshot['setup']['353'] = 'changed'
        self.assertEqual(self.gps.snapshot()['setup']['353'], 'sent')

    def test_bad_hdop_clears_average(self):
        for _ in range(12):
            self.rmc()
            self.gga()
            self.now += 1
        self.assertIsNotNone(self.gps.snapshot()['avg'])
        self.gga(hdop='8')
        self.assertIsNone(self.gps.snapshot()['avg'])

    def test_utc_is_timezone_independent(self):
        self.rmc()
        expected = datetime.datetime(2026, 1, 1, 12, tzinfo=datetime.timezone.utc).timestamp()
        self.assertEqual(self.gps.utc, (expected, self.now))

    def test_parser_exception_does_not_escape(self):
        self.gga()
        broken = SimpleNamespace(parse=lambda *a, **k: (_ for _ in ()).throw(ValueError('bad')))
        self.gps._parse(sentence('GPGGA,broken'), broken)
        self.assertFalse(self.gps.snapshot()['fix'])


if __name__ == '__main__':
    unittest.main()
