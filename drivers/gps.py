"""Adafruit PA1010D GPS over I2C (STEMMA QT -> Pi pins 1/3/5/9). MediaTek MT3333 inside.

Precision settings sent every time the dashboard starts (the module forgets them without its backup cell):
  - satellites from GPS + GLONASS + Galileo (more satellites = better geometry, faster fix under trees)
  - SBAS / WAAS: free correction signals over North America (about 1-2 m better when received)
The receiver confirms each one (PMTK001 ... 3); if it refuses Galileo it falls back to GPS + GLONASS.

Also reported: satellites used and seen per system, an accuracy estimate from HDOP, and an averaged
position while standing still (many fixes averaged: better than any single fix, used when saving a waypoint).
"""
import logging
import math
import threading
import time
from collections import deque
from copy import deepcopy
from datetime import timezone

log = logging.getLogger("gps")

SETUP = [("353", "PMTK353,1,1,1,0,0"),      # GPS + GLONASS + Galileo
         ("313", "PMTK313,1"),              # search for SBAS satellites
         ("301", "PMTK301,2")]              # use SBAS (WAAS) corrections
FALLBACK_353 = "PMTK353,1,1,0,0,0"          # GPS + GLONASS
UERE_M = 3.0             # rough meters of error per unit of HDOP for this receiver: the estimate shown as "±"
SYSTEMS = {"GP": "GPS", "GL": "GLONASS", "GA": "Galileo", "GB": "BeiDou", "BD": "BeiDou"}
NMEA41_ID = {"1": "GPS", "2": "GLONASS", "3": "Galileo", "4": "BeiDou"}
AVG_STILL_KMH = 1.5      # middle of the last 5 speeds below this = standing still
AVG_RESET_M = 40         # a fix this far from the running average means we moved: start over
AVG_MAX = 600            # keep at most the last 10 minutes
AVG_MIN = 10             # fixes needed before an average is offered
FIX_TIMEOUT_S = 5.0      # default for the receiver's approximately 1 Hz output
MOTION_TIMEOUT_S = 5.0
RECEIVER_TIMEOUT_S = 10.0


def _checksum_ok(line):
    """Validate every sentence, including proprietary replies and GSA/GSV."""
    if not isinstance(line, str) or not line.startswith("$") or line.count("*") != 1:
        return False
    body, checksum = line[1:].split("*")
    if not body or len(checksum) != 2 or any(c not in "0123456789abcdefABCDEF" for c in checksum):
        return False
    if any(not 32 <= ord(c) <= 126 or c == "$" for c in body):
        return False
    value = 0
    for c in body:
        value ^= ord(c)
    return value == int(checksum, 16)


def _number(value, minimum=None, maximum=None):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(result) or (minimum is not None and result < minimum) or (maximum is not None and result > maximum):
        return None
    return result


def _coordinate(raw, hemisphere, latitude):
    """NMEA degrees/minutes: do not turn missing or malformed fields into 0."""
    width = 2 if latitude else 3
    limit = 90 if latitude else 180
    if hemisphere not in (('N', 'S') if latitude else ('E', 'W')):
        return None
    whole, dot, fraction = raw.partition('.')
    if len(whole) != width + 2 or not whole.isdigit() or (dot and not fraction.isdigit()):
        return None
    degrees = int(whole[:width])
    minutes = _number(raw[width:], 0, 60)
    if minutes is None or minutes >= 60 or degrees > limit or (degrees == limit and minutes != 0):
        return None
    result = degrees + minutes / 60
    return -result if hemisphere in ('S', 'W') else result


def _sys_of_prn(prn):
    """System from the satellite number (NMEA 4.0 numbering) when the sentence says GN (combined)."""
    if 1 <= prn <= 32: return "GPS"
    if 33 <= prn <= 64: return "SBAS"
    if 65 <= prn <= 96: return "GLONASS"
    if 301 <= prn <= 336: return "Galileo"
    if 401 <= prn <= 437: return "BeiDou"
    return None


def _meters(a1, o1, a2, o2):
    k = 111320.0
    return math.hypot((a2 - a1) * k, (o2 - o1) * k * math.cos(math.radians(a1)))


class GPS:
    def __init__(self, bus=1, address=0x10, start=True):
        self.state = {
            "fix": False, "sats": 0, "lat": None, "lon": None, "alt": None,
            "hdop": None, "speed_kmh": None, "heading": None, "ok": False,
            "acc_m": None, "sbas": False, "systems": {}, "avg": None, "setup": {},
            "snr": None,     # average signal of the 4 strongest satellites (dB-Hz): indoors ~15-25, open sky ~30-45
        }
        self._lock = threading.RLock()
        self._last_fix = self._last_motion = self._last_sentence = None
        self._used, self._seen = {}, {}         # system -> (satellite count, time)
        self._snr = {}                          # (system, satellite) -> (signal dB-Hz, time)
        self._speeds = deque(maxlen=5)
        self._avg = []                          # [(lat, lon)] while standing still
        self._fallback_sent = False
        self.bus_no, self.addr = bus, address
        self.outbox = []            # PMTK commands waiting to be written by the reader thread
        self.utc = None             # (satellite time of the last fix, time.monotonic() when it arrived): sets the clock offline
        if start:
            threading.Thread(target=self._run, daemon=True).start()

    def _clear_motion(self):
        self._last_motion = None
        self.state.update(speed_kmh=None, heading=None, avg=None)
        self.utc = None
        self._speeds.clear()
        self._avg.clear()

    def _invalidate_fix(self):
        self._last_fix = None
        self.state.update(fix=False, lat=None, lon=None, alt=None, hdop=None,
                          acc_m=None, sbas=False, sats=0)
        self._clear_motion()

    def _disconnect(self):
        with self._lock:
            self._last_sentence = None
            self._invalidate_fix()
            self._used.clear()
            self._seen.clear()
            self._snr.clear()
            self.state.update(ok=False, systems={}, snr=None, setup={})
            self.outbox.clear()

    def _expire(self, now):
        if self._last_sentence is None or now - self._last_sentence >= RECEIVER_TIMEOUT_S:
            self.state['ok'] = False
        if self._last_fix is not None and now - self._last_fix >= FIX_TIMEOUT_S:
            self._invalidate_fix()
        if self._last_motion is not None and now - self._last_motion >= MOTION_TIMEOUT_S:
            self._clear_motion()
        self.state['systems'] = self._systems()
        self.state['snr'] = self._signal()

    def snapshot(self):
        """Return a consistent, independent snapshot with stale readings removed."""
        with self._lock:
            now = time.monotonic()
            self._expire(now)
            result = deepcopy(self.state)
            result['fix_age_s'] = (round(now - self._last_fix, 3)
                                   if self._last_fix is not None else None)
            return result

    def _run(self):
        try:
            from smbus2 import SMBus, i2c_msg
            import pynmea2
        except ImportError as e:
            log.warning("GPS disabled: %s", e)
            return
        warned = False
        while True:
            try:
                with SMBus(self.bus_no) as bus:
                    buf = ""
                    connected_at = time.monotonic()
                    self.setup()
                    while True:
                        while True:
                            with self._lock:
                                if not self.outbox:
                                    break
                                cmd = self.outbox.pop(0)
                            bus.i2c_rdwr(i2c_msg.write(self.addr, list(cmd)))
                            time.sleep(0.05)
                        # PA1010D presents a byte stream. A raw I2C read avoids
                        # sending an SMBus register/command byte before each read.
                        msg = i2c_msg.read(self.addr, 32)
                        bus.i2c_rdwr(msg)
                        data = list(msg)
                        with self._lock:
                            now = time.monotonic()
                            self._expire(now)
                            last = self._last_sentence if self._last_sentence is not None else connected_at
                            if now - last >= RECEIVER_TIMEOUT_S:
                                raise OSError("No valid GPS sentences received")
                        chunk = "".join(chr(b) for b in data if b != 0xFF and b < 128)
                        if not chunk.strip():
                            time.sleep(0.05)
                            continue
                        buf = (buf + chunk)[-4096:]
                        while "\n" in buf:
                            line, buf = buf.split("\n", 1)
                            self._parse(line.strip(), pynmea2)
                        with self._lock:
                            if self.state["ok"]:
                                warned = False
            except Exception as e:
                self._disconnect()
                if not warned:
                    log.warning("GPS I2C read failed (%s); retrying", e)
                    warned = True
                time.sleep(3)

    def send(self, body):
        """Queue a MediaTek PMTK command (without $ and checksum), e.g. PMTK740,2026,10,30,12,00,00."""
        cs = 0
        for ch in body.encode():
            cs ^= ch
        with self._lock:
            self.outbox.append(f"${body}*{cs:02X}\r\n".encode())

    def setup(self):
        """Queue the precision settings (written by the reader thread)."""
        with self._lock:
            self._fallback_sent = False
            for key, cmd in SETUP:
                self.state["setup"][key] = "sent"
                self.send(cmd)

    def _reply(self, line):
        """$PMTK001,<cmd>,<flag>: 0 invalid, 1 unsupported, 2 failed, 3 done."""
        f = line.split("*")[0].split(",")
        if len(f) < 3:
            return
        cmd, flag = f[1], f[2]
        if cmd in ("353", "313", "301"):
            self.state["setup"][cmd] = "ok" if flag == "3" else "refused"
            if cmd == "353" and flag != "3" and not self._fallback_sent:
                self._fallback_sent = True           # no Galileo on this firmware: GPS + GLONASS
                self.state["setup"]["353"] = "sent"
                self.send(FALLBACK_353)
                log.info("GPS: Galileo refused, using GPS + GLONASS")

    def _gsa(self, line):
        """Satellites used in the fix, per system."""
        f = line.split("*")[0].split(",")
        if len(f) < 15:
            return
        talker = line[1:3]
        prns = [int(x) for x in f[3:15] if x.strip().isdigit()]
        sysname = SYSTEMS.get(talker) or (NMEA41_ID.get(f[18]) if len(f) > 18 else None)
        now = time.monotonic()
        if sysname:
            self._used[sysname] = (len(prns), now)
        else:
            counts = {}
            for p in prns:
                n = _sys_of_prn(p)
                if n and n != "SBAS":
                    counts[n] = counts.get(n, 0) + 1
            for n, c in counts.items():
                self._used[n] = (c, now)

    def _gsv(self, line):
        f = line.split("*")[0].split(",")
        sysname = SYSTEMS.get(line[1:3])
        if sysname and len(f) > 3 and f[3].strip().isdigit() and 0 <= int(f[3]) <= 99:
            self._seen[sysname] = (int(f[3]), time.monotonic())
        now = time.monotonic()
        for i in range(4, len(f) - 3, 4):           # blocks of: satellite, elevation, azimuth, signal
            prn, snr = f[i].strip(), f[i + 3].strip()
            if prn.isdigit() and snr.isdigit() and 1 <= int(prn) <= 999 and 0 <= int(snr) <= 99:
                self._snr[(sysname, int(prn))] = (int(snr), now)

    def _signal(self):
        now = time.monotonic()
        self._snr = {key: (s, t) for key, (s, t) in self._snr.items() if now - t < 10}
        live = sorted((s for s, t in self._snr.values()), reverse=True)[:4]
        return round(sum(live) / 4, 1) if live else None     # fewer than 4 heard counts as weak

    def _systems(self):
        now = time.monotonic()
        out = {}
        for name in ("GPS", "GLONASS", "Galileo", "BeiDou"):
            u = self._used.get(name); s = self._seen.get(name)
            used = u[0] if u and now - u[1] < 5 else 0
            seen = s[0] if s and now - s[1] < 15 else 0
            if used or seen:
                out[name] = {"used": used, "seen": seen}
        return out

    def _average(self):
        """Average the fixes while standing still. Spread = how far single fixes wander around the average."""
        st = self.state
        spd = st.get("speed_kmh")
        if isinstance(spd, (int, float)):
            self._speeds.append(spd)
        still = spd is not None and len(self._speeds) >= 3 and sorted(self._speeds)[len(self._speeds) // 2] < AVG_STILL_KMH
        if not st["fix"] or not still or (st.get("hdop") or 99) > 5:
            self._avg = []; st["avg"] = None
            return
        lat, lon = st["lat"], st["lon"]
        if self._avg:
            mlat = sum(a for a, _ in self._avg) / len(self._avg); mlon = sum(o for _, o in self._avg) / len(self._avg)
            if _meters(mlat, mlon, lat, lon) > AVG_RESET_M:
                self._avg = []
        self._avg.append((lat, lon))
        del self._avg[:-AVG_MAX]
        n = len(self._avg)
        if n < AVG_MIN:
            st["avg"] = None
            return
        mlat = sum(a for a, _ in self._avg) / n; mlon = sum(o for _, o in self._avg) / n
        spread = math.sqrt(sum(_meters(mlat, mlon, a, o) ** 2 for a, o in self._avg) / n)
        # error of the average: the receiver's error drifts slowly, so n fixes are worth far fewer than n
        # independent ones; count one independent sample per 10 s, and never claim better than 1.5 m
        est = max(1.5, (st.get("acc_m") or spread) / math.sqrt(max(1, n / 10)))
        st["avg"] = {"lat": round(mlat, 7), "lon": round(mlon, 7), "n": n, "spread_m": round(spread, 1), "acc_m": round(est, 1)}

    def _parse(self, line, pynmea2):
        if not _checksum_ok(line):
            return
        with self._lock:
            now = time.monotonic()
            self._expire(now)
            self._last_sentence = now
            self.state['ok'] = True
            if line.startswith("$PMTK001,"):
                self._reply(line)
                return
            kind = line[3:6]
            if kind == "GSA":
                self._gsa(line)
                return
            if kind == "GSV":
                self._gsv(line)
                return
            if kind not in ("GGA", "RMC"):
                return
            fields = line.split('*')[0].split(',')
            try:
                msg = pynmea2.parse(line, check=True)
                if getattr(msg, 'sentence_type', None) != kind:
                    raise ValueError('unexpected sentence type')
                if kind == 'GGA':
                    self._update_fix(fields, now)
                else:
                    self._update_motion(msg, fields, now)
            except Exception:
                # A malformed sentence must not restart the hardware reader.
                if kind == 'GGA':
                    self._invalidate_fix()
                else:
                    self._clear_motion()

    def _update_fix(self, fields, now):
        if len(fields) < 10:
            self._invalidate_fix()
            return
        q = _number(fields[6], 1, 5)
        sats = _number(fields[7], 1, 99)
        lat = _coordinate(fields[2], fields[3], True)
        lon = _coordinate(fields[4], fields[5], False)
        if q is None or not q.is_integer() or sats is None or not sats.is_integer() or lat is None or lon is None:
            self._invalidate_fix()
            return
        hdop = _number(fields[8], 0.01, 99.9)
        alt = _number(fields[9])
        self._last_fix = now
        self.state.update(fix=True, lat=lat, lon=lon, alt=alt, sats=int(sats),
                          sbas=q == 2, hdop=hdop,
                          acc_m=round(hdop * UERE_M * (0.6 if q == 2 else 1), 1) if hdop is not None else None)
        self._average()

    def _update_motion(self, msg, fields, now):
        if len(fields) < 9 or fields[2] != 'A':
            self._invalidate_fix()
            return
        if _coordinate(fields[3], fields[4], True) is None or _coordinate(fields[5], fields[6], False) is None:
            self._invalidate_fix()
            return
        speed = _number(fields[7], 0, 2000)
        heading = _number(fields[8], 0, 360)
        if speed is None:
            self._clear_motion()
            return
        self._last_motion = now
        self.state.update(speed_kmh=round(speed * 1.852, 1), heading=heading)
        self.utc = None
        try:
            dt = msg.datetime
            if dt and dt.year >= 2020:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                self.utc = (dt.timestamp(), now)
        except (AttributeError, TypeError, ValueError, OverflowError, OSError):
            pass
