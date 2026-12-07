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

    def _run(self):
        try:
            from smbus2 import SMBus, i2c_msg
            import pynmea2
        except ImportError as e:
            log.warning("GPS disabled: %s", e)
            return
        warned = False
        buf = ""
        while True:
            try:
                with SMBus(self.bus_no) as bus:
                    self.setup()
                    while True:
                        while self.outbox:
                            cmd = self.outbox.pop(0)
                            bus.i2c_rdwr(i2c_msg.write(self.addr, list(cmd)))
                            time.sleep(0.05)
                        # PA1010D presents a byte stream. A raw I2C read avoids
                        # sending an SMBus register/command byte before each read.
                        msg = i2c_msg.read(self.addr, 32)
                        bus.i2c_rdwr(msg)
                        data = list(msg)
                        self.state["ok"] = True
                        chunk = "".join(chr(b) for b in data if b != 0xFF and b < 128)
                        if not chunk.strip():
                            time.sleep(0.05)
                            continue
                        buf = (buf + chunk)[-4096:]
                        while "\n" in buf:
                            line, buf = buf.split("\n", 1)
                            self._parse(line.strip(), pynmea2)
            except Exception as e:
                self.state["ok"] = False
                self.state["fix"] = False
                self.state["avg"] = None
                if not warned:
                    log.warning("GPS I2C read failed (%s); retrying", e)
                    warned = True
                time.sleep(3)

    def send(self, body):
        """Queue a MediaTek PMTK command (without $ and checksum), e.g. PMTK740,2026,10,30,12,00,00."""
        cs = 0
        for ch in body.encode():
            cs ^= ch
        self.outbox.append(f"${body}*{cs:02X}\r\n".encode())

    def setup(self):
        """Queue the precision settings (written by the reader thread)."""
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
        now = time.time()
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
        if sysname and len(f) > 3 and f[3].strip().isdigit():
            self._seen[sysname] = (int(f[3]), time.time())
        now = time.time()
        for i in range(4, len(f) - 3, 4):           # blocks of: satellite, elevation, azimuth, signal
            prn, snr = f[i].strip(), f[i + 3].strip()
            if prn.isdigit() and snr.isdigit():
                self._snr[(sysname, prn)] = (int(snr), now)

    def _signal(self):
        now = time.time()
        live = sorted((s for s, t in self._snr.values() if now - t < 10), reverse=True)[:4]
        return round(sum(live) / 4, 1) if live else None     # fewer than 4 heard counts as weak

    def _systems(self):
        now = time.time()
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
        still = len(self._speeds) >= 3 and sorted(self._speeds)[len(self._speeds) // 2] < AVG_STILL_KMH
        if not st["fix"] or not still or (st.get("hdop") or 99) > 5:
            if not still:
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
        if not line.startswith("$"):
            return
        if line.startswith("$PMTK001"):        # receiver's answer to a command: ...,<cmd>,3 = done
            log.info("GPS replied %s", line)
            self._reply(line)
            return
        kind = line[3:6]
        if kind == "GSA":
            self._gsa(line); return
        if kind == "GSV":
            self._gsv(line); return
        try:
            msg = pynmea2.parse(line)
        except Exception:
            return
        # Receivers can emit proprietary/status sentences which pynmea2 parses
        # without a sentence_type. Ignore those instead of dropping the I2C loop.
        t = getattr(msg, "sentence_type", None)
        if t == "GGA":
            q = int(msg.gps_qual or 0)
            self.state["fix"] = q > 0
            self.state["sbas"] = q == 2                 # 2 = corrected (DGPS / WAAS)
            self.state["sats"] = int(msg.num_sats or 0)
            self.state["systems"] = self._systems()
            self.state["snr"] = self._signal()
            if self.state["fix"]:
                self.state["lat"], self.state["lon"] = msg.latitude, msg.longitude
                self.state["alt"] = float(msg.altitude) if msg.altitude else None
                self.state["hdop"] = float(msg.horizontal_dil) if msg.horizontal_dil else None
                h = self.state["hdop"]
                self.state["acc_m"] = round(h * UERE_M * (0.6 if q == 2 else 1), 1) if h else None
            else:
                self.state["acc_m"] = None
            self._average()
        elif t == "RMC" and msg.status == "A":
            try:
                dt = msg.datetime                                   # date + time of this fix, from the satellites (UTC)
                if dt and dt.year >= 2020:
                    self.utc = (dt.timestamp(), time.monotonic())
            except (AttributeError, TypeError, ValueError):
                pass
            self.state["speed_kmh"] = round(float(msg.spd_over_grnd or 0) * 1.852, 1)
            self.state["heading"] = float(msg.true_course) if msg.true_course else self.state["heading"]
