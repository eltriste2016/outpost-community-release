# OUTPOST Community Edition

**Intelligence beyond connectivity.**

OUTPOST is a portable field computing project for offline operation, accessible hardware and resilient infrastructure. This repository is a deliberately small community edition of a larger privately developed field tablet. It does not contain the production deployment or its history.

## Current preview

- GPS receiver driver for the Adafruit PA1010D over I2C.
- Satellite status, approximate accuracy and stationary position averaging.
- Local track recording library with quality filters, persistence and GPX export.
- A synthetic offline navigation demo that needs no hardware, account or network.
- Hardware-independent unit tests.
- Local raster MBTiles viewer with saved waypoints, track overlays and optional live GPS.
- Integrated local dashboard with opt-in track recording, waypoint editing, GPX export and basic system status.

The larger project also explores offline knowledge libraries, local AI, lawful mesh messaging, power monitoring and an integrated field tablet UI. These are roadmap items for this edition, not implemented community features yet.

## Quick start

Python 3.10 or later is recommended. From the repository root:

```sh
python3 fieldtablet.py demo
python3 -m unittest discover -s tests -v
```

For optional GPS hardware on a Raspberry Pi with I2C enabled, create a virtual environment and install the optional dependencies:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python fieldtablet.py gps --seconds 15
```

The GPS command prints status locally and does not save a track. The demo uses synthetic coordinates and temporary storage. The hardware driver has not yet been independently validated in this community edition.

## Offline maps

Supply a licensed local raster MBTiles archive (PNG or JPEG) and its required attribution. No map imagery is bundled or downloaded by OUTPOST.

```sh
python3 fieldtablet.py map /path/to/map.mbtiles --attribution "Your map provider attribution"
```

Open the printed loopback URL in a browser on the same device. Use `--live-gps` only when you want to display the connected receiver's position. The viewer reads `data/track.json` and `data/waypoints.json` if present; it does not record a new track. See [offline map documentation](docs/OFFLINE_MAPS.md) for setup, limitations and waypoint commands.

## Community dashboard

```sh
python3 fieldtablet.py dashboard
```

Open the printed local URL. Add `--archive` and `--attribution` for offline imagery, and `--live-gps` for a connected receiver. Recording is off by default. See [dashboard documentation](docs/DASHBOARD.md) for controls, privacy and limitations. Linux and macOS are supported by the local advisory file locks.

## Privacy and safety

No production addresses, account tokens, personal tracks, deployment scripts, interference functionality or private Git history are intentionally included. Real location data is sensitive; keep it private and do not publish GPX exports without reviewing them. This is an experimental project, not a certified navigation or emergency communications system. Carry independent navigation and communication equipment.

## Roadmap

1. Review and test the navigation preview.
2. Improve the integrated field tablet interface and validate it on hardware.
3. Add offline reference libraries and optional local AI.
4. Add read-only power monitoring and lawful mesh communications.
5. Expand installation documentation, hardware tests and community contribution guidance.

## License and status

OUTPOST Community Edition is an experimental navigation
preview released under the MIT license for original
project code.

See LICENSE and THIRD_PARTY_NOTICES.md.

Contributions are welcome. See CONTRIBUTING.md and
SECURITY.md for guidance.

Hardware validation and additional capabilities remain
under development.
