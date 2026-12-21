# DCS C-130J Route Editor

A small local web tool to plan and edit the saved routes of the **DCS C-130J Hercules** mod outside the game. It reads and writes the mod's own route database, shows the route on a map, lets you pull airports and navaids from your installed DCS maps, and estimates the fuel you need.

> Unofficial fan tool. Not affiliated with Eagle Dynamics or the C-130J mod authors. It edits a game file, so read **Safety** below.

![C-130J Route Editor](docs/screenshot.png)

## Features

- Loads your saved C-130J routes automatically and lists them in a **Load existing** dropdown.
- **New Route**, **Duplicate** and **Delete** routes.
- Edit waypoints: name, latitude/longitude, altitude (ft ASL) and speed (kt). Drag markers on the map, Shift+click the map to add a waypoint, reorder or remove waypoints.
- Scans your installed DCS maps and lists their **airports, ILS, NDB, VOR/TACAN** and other navaids in tabs. Picking a saved route selects its map automatically; if that map is not installed you get a message.
- **Fuel estimate** with cargo weight, per-leg speeds, contingency and reserve, and a warning if you go over max takeoff weight.
- **Terrain and safe altitude** (night / IMC planning): samples the ground along every leg and in a corridor either side, then shows the highest ground, the safe altitude and a terrain profile. Legs turn green or red on the map depending on whether your planned altitude is safe.
- **Hold pattern**: enter the hold fix, inbound course, turn direction, leg length and width and the racetrack is drawn on the map (with direction arrows, apex coordinates and the values for the CNI's RTE HOLD page). It is also checked against the threat rings.
- **Threats and no-go rings**: enter a threat position (MGRS, degrees-minutes or decimal) and a ring radius, see it drawn on the map, and get a warning for every leg that enters a ring. The panel also lists what to type into the CNI's TACTICAL PLOT page.
- Automatic, timestamped backup of the database before every change.

## Requirements

- Windows with DCS World and the C-130J mod, run at least once so `user_data.db` exists.
- [Python 3.8+](https://www.python.org/downloads/). No extra packages needed.
- Internet access in the browser for the map tiles and the Leaflet library (they load from public CDNs).

## Install and run

1. Download or clone this repository.
2. **Close DCS.** (The game rewrites the database; the tool refuses to save while `DCS.exe` is running.)
3. Double-click `run.bat`, or run:

   ```powershell
   python server.py
   ```

4. Your browser opens at <http://127.0.0.1:8130>. Set a different port with the `PORT` environment variable.

The server only listens on `127.0.0.1` (your own PC).

## DCS paths (Settings)

The tool looks for two things:

| What | Looks for | Auto-detected from |
|---|---|---|
| DCS install | the folder containing `Mods\terrains` | `DCS World*` folders on every drive, `Program Files\Eagle Dynamics`, Steam |
| Saved Games | `DCS.C130J\user_data.db` | `%USERPROFILE%\Saved Games` and its OneDrive copy |

If auto-detect fails, or you have several installs, open **Settings: DCS paths** at the top of the page, type the folders and press **Apply**. You can enter the install folder or its `Mods\terrains` folder, and the Saved Games folder, the `DCS.C130J` folder or the `user_data.db` file itself. Leave a box blank to auto-detect. Valid choices are remembered in `config.json` next to `server.py`.

## How to use

1. Pick a route under **Load existing**, or press **New Route** (it reuses the airports of the route you have open, or of your first saved route).
2. Edit the waypoints in the table or on the map. The **kt** box can be left empty for "auto" (the game chooses).
3. Add navaids or airports: choose the map, open a tab (Airports, ILS, NDB, VOR/TACAN), search and click an entry. It is inserted before the destination.
4. Adjust cargo and the other values in **Fuel estimate**.
5. Press **Save to DCS** and start the game. Open the route in the C-130J planner to check it.

## Fuel estimate: what it is

A rough planning aid, not simulator data. Burn rate scales with aircraft weight (default 5,200 lb/h at 120,000 lb) and is integrated leg by leg, because each leg can have its own speed (the average of its two waypoints' speeds, or the default speed where none is set). The fuel you load adds to the weight, so the result is solved iteratively. Reserve is flown at landing weight. Empty weight (75,000 lb), reference weight and max takeoff weight (164,000 lb) are editable estimates. Climb, descent and wind are ignored. Calibrate the burn rate with what you see in the sim.

## Terrain and safe altitude: what it is

Press **Check terrain**. For each leg the tool takes a point every 2 nm (wider spacing on very long routes) along the track and at ±corridor nm either side (default 5 nm), asks the free [OpenTopoData](https://www.opentopodata.org/) service for the real-world ground height (SRTM 30 m, ASTER 30 m where SRTM has no data), and takes the highest value. Safe altitude = that height + clearance (default 1,000 ft, 2,000 ft where the ground is above 5,000 ft), rounded up to 100 ft. **Raise to safe altitude** lifts editable waypoints that are lower than needed (it never lowers anything); then review and Save.

Limits: it needs an internet connection (route coordinates are sent to opentopodata.org, nothing else); the data is real-world, and the DCS terrain can differ by tens of metres, so keep a margin; it ignores obstacles and the turns between waypoints; waypoints that are procedure fixes (names starting with `*`) cannot be edited, so their legs show "no alt". It is a planning aid, not a navigation instrument.

## Threats and no-go rings: what it is

In **Threats and no-go rings**, give each threat a name, a position and a radius in nautical miles. Positions can be MGRS (`37S CU 07005 10356`), degrees-minutes (`N34°25.0' E036°54.0'`) or decimal (`34.4167, 36.9`), or use **Pick on map**. Each threat is drawn as a red ring, and every leg that enters a ring is listed under the route summary with the distance inside the ring and the closest approach, and drawn as a red dashed line. A radius of 0 shows the threat as a labelled marker only, with no ring and no warnings (useful for AAA). Threats are saved in `threats.json` next to the server (not in the DCS database).

The C-130J CNI can only draw a red ring with a label (nav-radar and digital map, with the tactical overlay on); it does not route around it or warn you. **What to type in the CNI** lists the values for each threat: on the mission computer's **TACTICAL PLOT** page, R1 is the label, L3 the centre (MGRS works) and L4 the radius. This is from the manual and has not been tested in the sim.

## Safety

- Every save, copy or delete first copies the database to `user_data.db.bak-YYYYMMDD-HHMMSS` in the same folder. To undo, close DCS and copy a backup over `user_data.db`.
- The tool never writes while DCS is running.
- Waypoints you do not touch are rewritten byte for byte; only the fields you change are modified.
- Airports (first and last waypoints) cannot be moved, and a new route reuses existing airports, because airport and runway fields are not decoded.

## Database notes (reverse engineered)

`user_data.db` is SQLite. The `routes` table has one row per route; `main_pts` holds waypoints as `(f0|f1|...),(...)`. Known fields (0-based):

| Index | Meaning |
|---|---|
| 0 | name |
| 1 | type (2 origin, 1 destination, 0 other) |
| 2, 3 | latitude, longitude (decimal degrees) |
| 4 | speed in kt (`-999` = auto) |
| 6 | altitude, ft ASL |
| 39 | second copy of the altitude; the game updates it when it saves a waypoint (the editor writes both) |

Other fields (runway, SID/STAR, transition data) are preserved untouched. This format may change with mod updates; if routes look wrong in the game, restore a backup and open an issue.

## Files

- `server.py`: local web server, database access, map scanning.
- `index.html`: the whole interface (Leaflet map).
- `run.bat`: launcher.

## License

Dual-licensed: you may use this project under either the [MIT license](LICENSE) or the [BSD 3-Clause license](LICENSE-BSD), at your option.
