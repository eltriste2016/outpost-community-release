"""Minimal community navigation entry point. No network or cloud services."""
import argparse
import json
import tempfile
import time
from pathlib import Path

from drivers.gps import GPS
from drivers.track import Track


def demo():
    """Use synthetic coordinates, never a real device or a persistent file."""
    with tempfile.TemporaryDirectory() as directory:
        track = Track(directory)
        for lat, lon in [(0.0, 0.0), (0.0, 0.0002), (0.0002, 0.0002)]:
            track.add({"fix": True, "lat": lat, "lon": lon, "sats": 8,
                       "hdop": 1.0, "snr": 40, "speed_kmh": 5.0})
        track.save()
        print(json.dumps({"mode": "synthetic demo", **track.summary()}, indent=2))


def gps_status(seconds):
    """Read GPS status without persisting a location history."""
    gps = GPS()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        state = dict(gps.state)
        if not state.get("fix") or not state.get("ok"):
            for key in ("lat", "lon", "alt", "avg"):
                state[key] = None
        print(json.dumps(state), flush=True)
        time.sleep(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="Run an offline synthetic navigation demo")
    live = commands.add_parser("gps", help="Read a connected PA1010D receiver")
    live.add_argument("--seconds", type=int, default=15)
    args = parser.parse_args()
    if args.command == "demo":
        demo()
    else:
        if not 1 <= args.seconds <= 300:
            parser.error("seconds must be between 1 and 300")
        try:
            gps_status(args.seconds)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
