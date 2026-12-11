# Community dashboard preview

Run on Linux or macOS with Python 3.10 or later. No browser framework, external network or additional runtime dependency is needed. The optional GPS hardware packages are required only for the connected receiver. The dashboard is a local single-user preview, not a remote management service.

```sh
python3 fieldtablet.py dashboard
python3 fieldtablet.py dashboard --archive /path/to/map.mbtiles --attribution "Required provider attribution"
python3 fieldtablet.py dashboard --archive /path/to/map.mbtiles --attribution "Required provider attribution" --live-gps
```

Open the printed `http://127.0.0.1:8765/` address on the same machine. Without an archive the map displays overlays only and explicitly indicates that no imagery is loaded. See [offline maps](OFFLINE_MAPS.md) for supported archives and licensing. The existing `map` command remains read-only. `--data-dir` selects the navigation directory; use a private, trusted directory. `--port` selects a different loopback port.

## Controls and recording

- Pan using drag or arrow keys, zoom using the buttons or wheel, center on the map or current GPS fix. Saved waypoint buttons center the map on that waypoint.
- Add a named waypoint with manually entered coordinates or the current GPS fix. Remove a waypoint only after confirming. Duplicate names and invalid coordinates are rejected. Corrupt waypoint files are not overwritten.
- Recording is off at startup, including after a restart. With `--live-gps`, explicitly select Start recording. The server samples once per second, using existing track quality filters. A new recording session or loss of GPS fix starts a new segment when a valid point returns. No live position is recorded in the track until recording is enabled; saving a GPS waypoint is a separate explicit action.
- Stop / save flushes pending points. The worker also flushes dirty points about once per minute even if stationary. Closing the browser does not stop recording; stop it explicitly or terminate the server with Ctrl+C. A crash or power loss can lose unsaved points. A storage error stops recording and is displayed; Stop / save retries the pending write. A failed shutdown save is reported by the CLI. Export GPX includes current in-memory points, even if not yet saved. Review exports before sharing them.
- Receiver status, satellite counts, estimated accuracy, speed, HDOP and altitude come from the existing driver. Unknown values remain unknown. Storage is free space on the data filesystem, load is the OS one-minute load average, and uptime is the dashboard session duration. No battery, temperature or power readings are fabricated.

## Local security and data ownership

The server binds to IPv4 loopback only. Host and browser origin checks remain enabled. Mutations additionally require the exact loopback Origin, a random per-process token and a bounded JSON body. No cross-origin access is enabled. These checks protect against ordinary cross-origin browser requests, not other local users or processes. Do not expose, proxy or forward the port. The token is not a login or multi-user authorization system. No third-party scripts or map requests are made.

Track recording uses an advisory directory lock to prevent two cooperating dashboard processes from recording to the same directory. Waypoint CLI and dashboard writes share a separate advisory lock. Do not manually modify track files or use older writers while the dashboard is running. A corrupt or oversized track prevents dashboard startup rather than silently overwriting it. The dashboard uses existing track and waypoint files; back them up privately before changing versions. Lock files can remain after shutdown; the OS releases the advisory lock when the process exits. Do not remove lock files while any writer is active.

## Verification and scope

Run `python3 -m unittest discover -s tests -v`, `python3 fieldtablet.py demo`, `node --check web/map.js` and `node --check web/dashboard.js`. Tests use synthetic fixes, temporary files and local HTTP requests. For an interactive smoke test, start the dashboard without hardware in a temporary data directory, open it in a local browser, check zoom, pan, waypoint add/center/remove and GPX export, resize to a narrow viewport, and verify no network requests leave loopback. For recording, use a real receiver with a valid fix and a private test directory; verify start, stop, persistence and segment gaps. Actual touchscreen performance, hardware recovery and large map archives still require device testing.

Offline knowledge, local AI, mesh messaging and power monitoring are roadmap modules only. No routing, emergency guarantee or remote access is provided.

An optional synthetic browser smoke test is provided in `tools/dashboard_browser_smoke.py`. In a separate development virtual environment, install Playwright (`python -m pip install playwright`) and its Chromium browser (`python -m playwright install chromium`), then run `python tools/dashboard_browser_smoke.py` from the repository root. These are development tools only, not dashboard runtime dependencies. The smoke test rejects external browser requests and uses temporary data, not real tracks.
