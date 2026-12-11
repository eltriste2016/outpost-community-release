# Offline map preview

## Map archives and attribution

Use a trusted local MBTiles archive containing raster PNG or JPEG tiles in Web Mercator, with standard `metadata` and `tiles` tables or views and TMS row numbering. Indexed tile coordinates are recommended. Vector tiles, routing graphs, online tile downloads and automatic map acquisition are not supported. Missing tiles remain blank; OUTPOST does not contact an online fallback.

Obtain maps from a provider whose terms permit your intended offline use. Do not bulk-download from a public tile service unless its terms explicitly permit that use. Map data and rendered imagery can have separate licenses. For OpenStreetMap-derived data, review the provider's requirements and the [OpenStreetMap copyright and license information](https://www.openstreetmap.org/copyright). Supply all required attribution, including links as plain text if required; if a provider requires interactive links or other presentation not supported here, do not use that archive in this viewer. No map data is included under OUTPOST's MIT code license.

## Run locally

```sh
python3 fieldtablet.py map /path/to/map.mbtiles --attribution "Required provider attribution"
```

Open `http://127.0.0.1:8765/` on the same device. Use `--port` to change the port and `--data-dir` to select an existing local navigation directory. Drag or use arrow keys to pan; use the zoom buttons or mouse wheel. The map starts at the archive's metadata center, or zero coordinates at its minimum zoom if no valid center exists. Use a map with suitable coverage. Add `--live-gps` to show a connected PA1010D receiver; the optional hardware dependencies must be installed. The viewer does not save live fixes. The GPS button centers the map on a current valid fix, not on an expired reading.

The map displays existing `track.json` points in the selected directory and preserves segment gaps. It does not generate routes, record tracks, calculate turn-by-turn directions or import GPX. Points outside the Web Mercator latitude range are not displayed. Lines crossing the antimeridian are split instead of drawing a misleading line across the world.

## Waypoints

```sh
python3 fieldtablet.py waypoint add "Example" 0.0002 0.0002
python3 fieldtablet.py waypoint list
python3 fieldtablet.py waypoint remove "Example"
```

The example coordinates are synthetic. Specify `--data-dir` before the waypoint subcommand to select another directory. Waypoint names are unique. CLI and dashboard waypoint writers share a local advisory lock; writes replace the JSON file atomically. Do not use older writers or edit the file directly while a writer is active. The viewer refreshes local data periodically and offers buttons to center on saved waypoints. For browser editing and opt-in track recording, see the separate [community dashboard](DASHBOARD.md).

## Privacy and limitations

The viewer binds only to IPv4 loopback and checks the Host and browser origin headers. It has no authentication and is not intended for remote access, reverse proxies, shared machines or multi-user deployments. Other local processes can access it. Do not expose the port or forward it to other devices. Map and navigation responses use no-store headers; browser history and local operating system access are separate privacy considerations. Keep map archives, waypoint files and real tracks out of Git. Use only trusted archives: image signatures and size limits are not full image validation or a sandbox for malicious SQLite files.

No external scripts, fonts, tile services or runtime Python packages are required for the map viewer. The optional GPS packages remain separate. Hardware, touch performance and large regional archives require testing on the actual field device. This is an experimental viewer, not a certified navigation system.
