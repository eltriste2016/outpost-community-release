"""Minimal community navigation entry point. No network or cloud services."""
import argparse
import json
import sqlite3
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
        state = gps.snapshot()
        print(json.dumps(state, allow_nan=False), flush=True)
        time.sleep(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="Run an offline synthetic navigation demo")
    live = commands.add_parser("gps", help="Read a connected PA1010D receiver")
    live.add_argument("--seconds", type=int, default=15)
    maps = commands.add_parser("map", help="View local raster MBTiles in a browser")
    maps.add_argument("archive", type=Path)
    maps.add_argument("--attribution", required=True)
    maps.add_argument("--data-dir", type=Path, default=Path("data"))
    maps.add_argument("--port", type=int, default=8765)
    maps.add_argument("--live-gps", action="store_true")
    dashboard = commands.add_parser("dashboard", help="Run the local OUTPOST dashboard")
    dashboard.add_argument("--archive", type=Path)
    dashboard.add_argument("--attribution")
    dashboard.add_argument("--data-dir", type=Path, default=Path("data"))
    dashboard.add_argument("--port", type=int, default=8765)
    dashboard.add_argument("--live-gps", action="store_true")
    waypoint = commands.add_parser("waypoint", help="Manage local saved waypoints")
    waypoint.add_argument("--data-dir", type=Path, default=Path("data"))
    actions = waypoint.add_subparsers(dest="action", required=True)
    actions.add_parser("list")
    add = actions.add_parser("add")
    add.add_argument("name")
    add.add_argument("lat", type=float)
    add.add_argument("lon", type=float)
    remove = actions.add_parser("remove")
    remove.add_argument("name")
    args = parser.parse_args()
    if args.command == "demo":
        demo()
    elif args.command == "map":
        from drivers.map_server import serve
        if not 1 <= args.port <= 65535:
            parser.error("port must be between 1 and 65535")
        try:
            serve(args.archive, args.attribution, args.data_dir, args.port, args.live_gps)
        except (OSError, ValueError, sqlite3.Error):
            parser.exit(1, "Could not open local map or start viewer. Check archive, attribution and port.\n")
    elif args.command == "dashboard":
        from drivers.map_server import serve_dashboard
        if not 1 <= args.port <= 65535:
            parser.error("port must be between 1 and 65535")
        if args.archive is not None and not args.attribution:
            parser.error("archive requires attribution")
        try:
            serve_dashboard(args.archive, args.attribution, args.data_dir, args.port, args.live_gps)
        except (OSError, ValueError, sqlite3.Error):
            parser.exit(1, "Dashboard could not start or save local data. Check archive, port and storage.\n")
    elif args.command == "waypoint":
        from drivers.offline_maps import change_waypoint, read_waypoints
        try:
            if args.action == "list":
                points = read_waypoints(args.data_dir)
            else:
                points = change_waypoint(args.data_dir, args.name, getattr(args, "lat", None),
                                         getattr(args, "lon", None), remove=args.action == "remove")
            print(json.dumps(points, ensure_ascii=False, allow_nan=False))
        except (OSError, ValueError):
            parser.exit(1, "Waypoint operation failed. Check coordinates, name and local data.\n")
    else:
        if not 1 <= args.seconds <= 300:
            parser.error("seconds must be between 1 and 300")
        try:
            gps_status(args.seconds)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
