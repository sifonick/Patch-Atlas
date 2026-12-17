# Patch Atlas Map Exporter

Exports **roads, footpaths, buildings, trees, place names and terrain height** from
**any** DayZ map: the official ones and community maps (Deer Isle, Namalsk, Banov,
Esseker, Takistan, Pripyat and so on). It writes them as a **Patch Atlas map pack**,
which uses the same file formats the website already loads for Chernarus, Livonia,
Nasdara and Sakhal.

It is made of two parts:

1. **In-game exporter** (`Start-Map-Export.bat`): starts a private, password-protected
   DayZ Dedicated Server on your PC with the map's mods loaded. A mission script then
   reads the map from inside the game engine, so the results come from the game itself:
   * terrain height on a regular grid (`SurfaceY`)
   * every placed object, with its class, model, exact position, rotation and model bounds
   * the ground surface under every point (`SurfaceGetType` / `SurfaceGetType3D` /
     `SurfaceRoadY`). Wherever a road, path, bridge or pavement is found, that area is
     resampled at **1 m**
   * place names from the map's `CfgWorlds <world> Names` config
2. **Pack builder** (`Build-Atlas-Pack.bat` / `build_atlas_pack.py`): turns that raw
   export into website files and a zip that can be shared.

The server has no economy, so the export contains no loot, zombies, animals or vehicles,
only what the map maker placed. Nothing is uploaded anywhere, and the server is password
protected and shut down when the export finishes.

## Requirements

* Windows with **DayZ Server** (Steam > Library > Tools > "DayZ Server", free with DayZ)
* The map's mod folders, plus any mods it depends on (usually `@CF`, sometimes building packs)
* **Python 3** with numpy and Pillow (`py -3 -m pip install numpy pillow`).
  `Build-Atlas-Pack.bat` installs them if they're missing.

## Export a map with the app (easiest)

Double-click **`Open Map Exporter.bat`**. It opens the Patch Atlas Map Exporter window:

1. **DayZ Server**: found for you if it's installed through Steam; otherwise press Browse.
2. **Map**: press **Add from Workshop…** and tick the map and the mods it needs (usually CF).
   Map mods are marked, and the world name and map name are filled in from the mod. For an
   official map, leave the list empty and pick `chernarusplus`, `enoch`, `sakhal` or `nasdara`.
   Sakhal and Nasdara are DLC maps that ship with the DayZ Server, so they need no mod either.
   **Add folder…** takes any other mod folder.
3. **Options**: tick *Include map imagery (tiles)* for custom maps, and choose where to save.
   *Satellite image: top-down in-game screenshots* is ticked with it (the app remembers your choice):
   after the export, DayZ opens in a window and photographs the map from straight above (see
   [below](#satellite-image-top-down-in-game-screenshots)). **Leave the PC alone during that pass**:
   anything over the DayZ window ends up in the map. Steam must be running and signed in.
4. Press **Start export**. The window shows each pass (*Sat screenshots* with the shot count and
   the time left), a progress bar and the log. When it's
   done, **Show pack in folder** points at `PatchAtlas-<world>-pack.zip`, ready to upload on the
   website (Settings > General > Install a map pack).

The app runs `Export-Map.ps1` with the same options described below, so everything here
still applies. It needs Python 3 (python.org); the .bat opens the download page if it's
missing, and the app installs numpy, Pillow and mss for the pack builder if they're missing.
**Stop** ends the export and tidies the temporary server files; starting again carries on
from the last finished pass. The **Add shortcuts** button adds Desktop and Start menu shortcuts with the app's own icon
and AppUserModelID (`PatchAtlas.MapExporter`), so it gets its own taskbar button and pin.
Settings are remembered in `%APPDATA%\PatchAtlas\MapExporter`.

## Export a map from the command line

1. Put the map's mod folders where the server can find them. Either copy or link them
   into the DayZ Server folder, or give their full paths. Workshop downloads are in
   `...\steamapps\workshop\content\221100\<id>` and in the DayZ game folder as `!Workshop\@Name`.
2. Find the **world name**: the part after the dot in the map's mission folder name.

   | Mission folder | World name |
   | --- | --- |
   | `dayzOffline.chernarusplus` | `chernarusplus` |
   | `dayzOffline.enoch` | `enoch` |
   | `dayzOffline.sakhal` | `sakhal` |
   | `dayzOffline.nasdara` | `nasdara` |
   | `empty.deerisle` | `deerisle` |
   | `regular.namalsk` | `namalsk` |

3. Double-click `Start-Map-Export.bat` and answer the two questions, or run it with arguments:

   ```bat
   Start-Map-Export.bat -World deerisle -Mods "@CF;@DeerIsle" -MapName "Deer Isle"
   Start-Map-Export.bat -World namalsk -Mods "@CF;D:\Mods\@Namalsk Island;D:\Mods\@Namalsk Survival"
   Start-Map-Export.bat -World chernarusplus -HeightSpacing 2
   ```

   | Option | Default | Meaning |
   | --- | --- | --- |
   | `-World` | asked | terrain world name |
   | `-Mods` | asked | mods to load, separated by `;` (relative to the server folder, or full paths) |
   | `-MapId` / `-MapName` | world name | id used in file names, and the display name |
   | `-HeightSpacing` | 4 | terrain grid spacing in metres (2 = 4x the samples) |
   | `-CoarseSpacing` | 4 | surface scan spacing. Use 2 on maps with many very narrow paths |
   | `-ServerFolder` | auto | folder containing `DayZServer_x64.exe` |
   | `-OutputFolder` | `Exports` | where results go |
   | `-NoBuild` | | export only, skip the pack builder |
   | `-Tiles` | | also build the raster tiles and take the satellite screenshots (`--tiles` works too); without it the pack has no base map |
   | `-SatSource` | `screenshots` | with `-Tiles`: `screenshots` (top-down in-game screenshots), `none` (no satellite layer), or `pbo-private-test` (**private testing only**, see below) |
   | `-CaptureArea` | whole map | testing: only photograph `"X0 Z0 X1 Z1"` (metres) |

   The console shows progress. A 16 km map takes a few hours, mostly the surface pass.
   It is safe to stop: run it again and it continues from the last finished pass
   (heights, then objects, then surfaces, then the satellite screenshots from the last saved shot).

4. With `-Tiles`, the satellite screenshots are taken next (DayZ opens in a window: leave the PC
   alone). They are kept in `Exports\captures\<world>\`, outside the export folder, which is
   replaced on every run. If the capture doesn't finish, the pack is built without a satellite
   layer and the next run carries on.
5. When it's done, the pack builder runs on its own and writes
   `Exports\<world>\PatchAtlas-<id>-pack.zip`. **Note:** each run replaces the whole
   `Exports\<world>\` folder, so move packs you want to keep out of it first.

To rebuild a pack (for example with different rules, or with raster tiles):

```bat
Build-Atlas-Pack.bat "Exports\deerisle" --tiles --map-name "Deer Isle"
```

With satellite screenshots already taken:

```bat
Build-Atlas-Pack.bat "Exports\deerisle" --tiles --map-name "Deer Isle" --sat-from-captures "Exports\captures\deerisle"
```

## Satellite image: top-down in-game screenshots

The satellite layer comes from **top-down in-game screenshots** and nothing else by default.
This is required by the content compliance plan (PAA-derived imagery, converted from the game's
texture files, is excluded), and:

* **The layer is private.** `pack.json` marks it so:
  `provenance.satellite.distribution = "private"`, `provenance.satellite.dataset = "<id>.imagery.2d"`,
  and `privateLayers.sat` names its folder (`maps/atlas/tiles/<id>/sat/`). The manifest entry's `sat`
  layer has `"private": true`. An install must route these tiles to private storage (Cloudflare,
  behind the website's team sign-in), never the public repo or CDN: `build_atlas_pack.py --install`
  skips them.
* **No public rollout** of screenshot imagery without Simon's approval. Screenshots don't come with
  redistribution rights, so keep packs with a satellite layer private.

The export (app or `Export-Map.ps1 -Tiles`) takes the screenshots for you. To run the steps by hand,
`map_capture.py` takes them:

1. Export the map as usual (heights are needed to line the shots up).
2. With Steam running and nothing covering the screen:
   ```
   py -3 map_capture.py capture --export Exports\chernarusplus --launch
   ```
   This starts DayZ offline in a window on a small mission (`map-capture/init.c`) that hides the
   HUD, holds midday and clear weather and points a camera straight down. The script steps it over a
   grid of 400 m cells, 1500 m above the highest ground in each, and saves a screenshot of the game
   window per cell in `<captures folder>\shots\` (the export uses `Exports\captures\<world>\`), with the camera position, exposure reading and
   SHA-256 of each in `shots.jsonl`. It calibrates itself first (moves the camera 60 m east and north
   over land and measures how far the picture moves), then aims for 0.5 m per pixel.
   Chernarus is about 1,500 shots at 3-4 seconds each.
   * Keep the DayZ window uncovered: anything over it ends up in the shots. Windowed/borderless only.
   * To stop: create `STOP.txt` in the captures folder (or Ctrl+C). Run the same command again to carry
     on; shots already saved are skipped. If the game stops answering, `--launch` restarts it.
   * `--area X0 Z0 X1 Z1` captures only part of the map (for a test); `--cell`, `--alt` and `--gsd`
     change the grid, height and detail.
3. Check the shots (the export does this by itself and retakes bad shots up to twice, `-SatRetakes`):
   ```
   py -3 map_capture.py check --captures Exports\captures\chernarusplus --open
   ```
   or drag the captures folder onto `Check-Satellite.bat`. The shots are aligned first (below), then
   each is compared with its neighbours over the ground the map takes from both (the 40 m blend band at
   their shared edge), in 32 m blocks. Tree tops lean a few metres differently in each shot, so a block
   that matches once shifted up to 8 m, or at 4 m detail, is fine. Open-sea shots skip the frozen and
   flat checks (calm sea looks the same from shot to shot).
   * **blurry**: much less sharp than its neighbours there (textures not loaded yet, picture still changing)
   * **mismatch**: shows something different (a window or pop-up over the game, trees or objects not loaded)
   * **frozen / duplicate**: the same picture as the shot before it; **dark / blank**; **missing** cells
   * warnings: **brightness** far off its neighbours, and **seams** still visible after brightness matching
   It writes `qa\report.html` (a grid overview, and each problem shot beside its neighbour over the
   same ground), `qa\qa.json` and `qa\retake.txt`. To fix them:
   ```
   py -3 map_capture.py retake --captures Exports\captures\chernarusplus      (or name shots: r012_c034 ...)
   py -3 map_capture.py capture --export Exports\chernarusplus --out Exports\captures\chernarusplus --launch
   ```
   `retake` moves the shots to `shots-rejected\<time>\` and takes them off `shots.jsonl`, so the capture
   takes only those again. Then check again.

   **Look over the whole map yourself** and pick squares to retake:
   ```
   py -3 map_capture.py review --captures Exports\captures\chernarusplus
   ```
   or drag the captures folder onto `Review-Satellite.bat`, or tick "Let me review the satellite map"
   in the app (`Export-Map.ps1 -ReviewSat`), which opens it after every check. The browser shows the map
   stitched as the pack will have it (zoom in past the pack's detail), with one square per shot. Squares
   the check flagged are coloured and its retakes start marked; click any square to mark or clear it,
   add a note if you like, and Save (`qa\retake.txt`, notes in `qa\review.json`). `retake` and the capture
   then take just those again. `--tiles <pack>\maps\atlas\tiles\<id>\sat` shows built tiles instead of
   stitching on the fly. To look at an area closely:
   `py -3 map_capture.py preview --captures ... --area 6000 1600 7600 3200 --out preview.jpg` (`--grid` draws the shot edges).
4. Build the pack from it (this refuses captures that failed the check; `--accept-sat-qa` uses them
   anyway and says so in `pack.json`, and the website then installs them with a warning; a pack whose
   check failed is never published):
   ```
   py -3 build_atlas_pack.py Exports\chernarusplus --tiles --map-name Chernarus --sat-from-captures Exports\captures\chernarusplus
   ```
   Each output pixel is projected into the shot that covers it using the exported ground height there
   (ortho-rectification), and neighbouring shots are blended over 40 m at their edges. First the shots
   are aligned: the camera's scale is measured once at the start of a capture, and a few percent off
   (3.2% east-west on Chernarus) puts neighbours metres apart at their edges, which the blend turns into
   doubled, smeared ground. Every overlap is matched, and one correction for the set plus a small
   offset for each shot are solved so they agree (`registration.json`; Chernarus: 7.7 m to 0.3 m). Each shot's
   brightness is matched to its neighbours over land, and sea glare is evened out.
   `pack.json` gets a `provenance.satellite` record (method, game version, capture dates, shot count,
   tool commit, processing, hash of `shots.jsonl`), and `report.txt` says where the imagery came from.

Known limits: trees and tall buildings lean slightly outward near shot edges (a few metres at
1500 m up); the sea shows sun glint that changes across each shot, which leaves faint bands on open
water.

## Satellite image from the map's files (PRIVATE TESTING ONLY)

**Never for a pack that is shared or installed.** This route is excluded by the compliance plan and
is off unless asked for explicitly: `Export-Map.ps1 -Tiles -SatSource pbo-private-test`, or
`build_atlas_pack.py --tiles --sat-pbo-private-test`. Such a pack is marked
`"distribution": "private-test-only"` and its report carries a warning.

Every DayZ terrain carries its own satellite image: the map maker's satellite texture is cut into
overlapping squares (`<world>\data\layers\s_XXX_YYY_lco.paa`), and each square's terrain material
(`p_XXX-YYY_lNN.rvmat`) says exactly where it lies on the ground. With `--tiles`, `sat_tiles.py`
finds those files inside the map's PBOs, decodes them (PBO, binarized config, PAA, LZO and DXT are
all read in plain Python, nothing else to install), cuts away the overlaps and writes
`maps/atlas/tiles/<id>/sat/{z}/{x}/{y}.jpg` in the same layout as the official maps.

* `Export-Map.ps1` writes the mod folders it loaded to `mods.txt` in the export folder, and the pack
  builder looks there (only with `--sat-pbo-private-test`). `--sat-from "<folder>;<folder>"` overrides it.
* When the squares' materials can't be read, the layout is worked out from the squares themselves
  (they are assumed to cover the map edge to edge, and the overlap is measured by matching edges).
* Maps whose PBOs are protected (encrypted) can't be read; the report says so and the pack simply
  has no sat layer, as before. The website then shows the topo base instead.
* To check a map's imagery on its own: `py -3 sat_tiles.py "<mod folder>" --world deerisle --size 16384 --preview sat.jpg`.
* Tiles are saved as full-colour JPEG at quality 90 (`--sat-quality` to change). `--sat-sharpen` (or
  *Sharpen the satellite image* in the app, `-SatSharpen` for Export-Map.ps1) lightly sharpens the finest level.
* Detail is capped by the map's own texture: the report gives its metres per pixel. At 1 m/px, zoom 6
  already shows every pixel of a 16 km map.
* A satellite layer adds roughly 70 to 130 MB to a 16 km map's pack.

## What's in a pack

| File | Contents |
| --- | --- |
| `pack.json` | map id, name, size, counts, file list, the rules used |
| `report.txt` | surfaces found and how they were classified, building categories, models without photos |
| `data/buildings/<id>_buildings.json` | building footprints in the official-map schema: `footprintXZ`, `category`, `categoryColors`, `imagePath` (a Patch Atlas photo when the model is known) |
| `data/roads/<id>_smooth.json` | vehicle roads as world-metre polylines, same schema and style as `nasdara_smooth.json`, plus a `pathClasses` array (`main` / `paved` / `gravel` / `dirt`) |
| `data/roads/<id>_footpaths_smooth.json` | footpaths and trails, same schema, with a thinner dashed style |
| `data/trees/<id>_trees.json`, `data/trees/<id>/index.json` + chunks | every tree and bush, `[X, Z, modelId]`, in the same 16 x 16 chunk layout |
| `data/labels/<id>_labels.json` | place names with type and tier (major / minor / village / local) |
| `data/objects/<id>_objects.json.gz` | every placed object (walls, fences, props, rocks too), for future layers |
| `maps/<id>/elevation/terrain/{z}/{x}/{y}.png` | Terrarium height tiles, same as the existing `elevation` folders |
| `maps/<id>/elevation/hillshade/...`, `tile-settings.json` | hillshade overlay and its settings |
| `maps/<id>/elevation/<id>_height16.png` | full-resolution 16-bit heightmap (range in `tile-settings.json`) |
| with `--tiles`: `maps/atlas/tiles/<id>/{topo,sat,roads,buildings}/...` | 256 px XYZ tiles z0-6: a relief and land-cover base map, the satellite image from top-down screenshots (`sat`, **private**), plus road and building overlays |
| with `--tiles`: `maps/atlas/tile-manifest-<id>.json` | the tile-manifest entry for those layers |

Coordinates match the rest of the repo: DayZ metres, X east, Z north, origin south-west;
image Y = worldSize - Z.

## Adding a pack to the site

The pack's folders mirror this repository. Either unzip it into the repo root, or let the
builder do it:

```bat
py -3 build_atlas_pack.py "Exports\deerisle" --tiles --install "C:\path\to\DayZ-Mod-Teamhub"
```

`--install` copies the files and adds the map to `data/buildings/index.json` and
`maps/atlas/tile-manifest.json`. After adding raster tiles, rebuild the blank-tile list
(`python tools/make-empty-tiles.py`) as described in `maps/atlas/README.md`.

## Bridges

Every bridge in a DayZ map is a placed object (`.../roads/bridges/...`, `.../rail/bridges/...`,
or a mod's own bridge models), so `bridges.py` lays each one down from its position, heading
and model size, works out which way it runs (along the road that crosses it, else along its
long side), and joins pieces laid end to end into one bridge. The pack carries the result as
`data/roads/<id>_bridges.json`; the website draws it under the roads as the usual map sign
(pale deck, dark edges, splayed end ticks), and the Road Editor shows it for reference.

The pack builder also drops road pieces that were laid *across* a bridge (a short bar over
the deck), since the road already runs along it. For a map already on the site:

    python bridges.py ../../data/objects/<key>_objects.json.gz ../../data/roads/<key>_bridges.json \
        --roads ../../data/roads/<key>_smooth.json --stub-delta ../../data/roads/edits/pending/<key>-bridges.json

The `--stub-delta` file is a Road Editor save that removes those bars; GitHub applies it when pushed.
Installing an older pack without a bridges file makes one from its objects.

## Fixing roads by hand (Road Editor)

The roads are generated, so some come out wrong: a gap at a junction, a track that wanders
off the real road, a road that isn't there. The Road Editor lets you fix them on top of the
satellite image, in your browser, on this PC.

Open it from the app (card **5 Fix roads**, **Fix roads** after an export, or **Edit roads…**
at the top), or drag a folder onto `Edit-Roads.bat`. From the app it opens in its own
window (Edge or Chrome in app mode: no tabs or address bar) and closes with the app. The
folder can be:

- an **export folder** (holds `meta.txt` and `pack`): edits are saved to
  `<export>/road-edits.json`, the pack's road files and the pack zip are updated, so you can
  upload the zip straight away;
- the **Patch Atlas repo** (double-click `Edit-Roads.bat` inside it): edits are saved to
  `data/roads/edits/<map>.json` and the map's road files; **Publish to GitHub** commits and
  pushes them (or commit them with GitHub Desktop).

| To | Do |
| --- | --- |
| select a road | click it (Select tool, `V`) |
| bend a road | drag one of its points; **Bend** sets how far along the road the pull reaches (0 moves one point) |
| add / remove a point | double-click the road / `Alt`+click the point |
| delete a road | select it and press `Delete` |
| delete part of a road | Cut tool (`C`): click the road twice to cut out the piece, select it, `Delete` |
| draw a new road | Draw tool (`D`): click points, `Enter` or double-click to finish; it snaps to roads it touches (hold `Shift` not to) |
| close a gap | Join tool (`J`): click a loose road end, then where it should meet; two ends of the same road type become one road |
| find gaps | tick **Show gaps**, then `N` jumps to each loose road end that stops near another road |
| change the road type | `1` main, `2` paved, `3` gravel, `4` dirt, `5` footpath (or the list under Selected road) |
| smooth a hand-drawn road | `S` |
| undo / save | `Ctrl+Z` / `Ctrl+S` |

Changed roads show pink until you save. **Lines** and **Fade** make the road lines thinner
or see-through, to check them against the map underneath. Maps to draw on (the **Map** list):

- **Satellite (website)**: the sharp satellite tiles the website uses, for maps it has;
- **Satellite, full detail (map files)**: cut straight from the map's own satellite
  textures at their native resolution (for Deer Isle, 1 m per pixel: twice as sharp as a
  pack's tiles). It reads the map folders in the export's `mods.txt`, renders as you look
  and caches what it has drawn. Official maps carry only a low-resolution satellite image,
  so use the website's for those;
- **Satellite (this pack)**: what the pack you are about to upload holds;
- **Paper map**: the paper map (Chernarus, Livonia and Sakhal have one);
- **Relief**: the pack's relief base map.

**On your phone (or any browser):** open
<https://sifonick.github.io/Patch-Atlas/road-editor/>. It edits the maps that are on the
website: one finger taps and drags like the mouse (double-tap = double-click), two fingers
pan and zoom, and the bar at the bottom has the tools, Delete, Undo and Save (☰ opens the
rest). Saving needs a GitHub token kept only in that browser: make a fine-grained token at
GitHub > Settings > Developer settings > Fine-grained tokens with *Only select
repositories: Patch-Atlas* and *Contents: Read and write*, then paste it under **Phone and
GitHub**. Each save is a small file in `data/roads/edits/pending/`; the **Apply road edits**
workflow folds it into the map's edits file, applies it to the roads and republishes, so
the website shows it about two minutes later.

**Edits survive a re-export.** They are kept apart from the generated roads (`road_edits.py`
explains the format) and applied again whenever the roads are made or installed: the pack
builder applies `<export>/road-edits.json` (or `--road-edits FILE`) and puts it in the pack as
`data/roads/edits/<id>.json`, and the website's pack installer keeps each map's edits in
`data/roads/edits/<key>.json` and applies them after every install. A deleted road is matched
by its line (any road lying within 3 m of it goes), so it stays deleted when a re-export
splits or nudges it; if the game's road really moved, the report says that some removals
found nothing.

The raster `roads` tile layer (made with `--tiles`) is drawn when the pack is built, so it
only shows hand edits made before that build.

### Auto-fix

The **Auto-fix** box in the Road Editor does the fixes that are usually made by hand, as one
change you can look over (pink) and take back with Undo. Pick what to fix (what's on
screen, the whole map, or the selected road; `F` fixes what's on screen, and on a phone it's
the *Auto-fix* button). **Strength** sets every slider below it at once; each fix can then be
switched off or fine-tuned on its own (the settings are remembered in the browser):

| Fix | What it does | Slider |
|---|---|---|
| Bits across bridges | road bits laid crosswise over a bridge deck | |
| Stray scraps | short pieces that touch nothing (up to 4-30 m with Strength) | |
| Bars between parallel roads | links across motorway carriageways; above 75 also links between parallel roads of the same type | |
| Remove stubs | short dead ends leaving a road at an angle | longest stub, 5-50 m |
| Pull loose ends to the road | an end that stops short of a road is carried onto it (or bent over to it), and one that runs a little past a road it crosses is cut back to it; the road it lands on gets a point there | how far, 1-25 m |
| Join pieces into one road | pieces that simply carry on into each other become one road | |
| Straighten roads | takes out wobbles (Douglas-Peucker) | biggest wobble, 0.4-8 m |
| Smooth roads | rounds off kinks and bends (and the corners straightening leaves) | how much |

Junctions never move (loose ends are the one exception, on purpose). It was tuned on the
hand fixes made to Nasdara.

### Brush and copy/paste

**Brush** (`B`): drag over roads. *Pull* moves every road under the circle along with the
pointer, fully in the middle and fading out across the **Soft edge**; *Smooth* irons out
bends and wobbles where you brush. Roads that meet move together, so junctions stay joined.
**Radius** sets the size (`[` and `]` on a keyboard). On a phone one finger brushes and two
fingers pan and zoom.

**Copy / paste**: select a road and press **Copy** (`Ctrl+C`), then **Paste** (`Ctrl+V`): the
copy follows the pointer until you click to place it; `Q`/`E` turn it 15° (`Shift`: 1°).
On a phone drag the copy, turn it with ⟲ ⟳ and tap **Place**. The copied road is kept in the
browser, so it can be pasted on another map too.

## Accuracy, and tuning

* **Buildings and trees** are exact: the game's own position, rotation and model bounds,
  to the centimetre.
* **Terrain** is the game's own surface height at each grid point. 4 m matches the existing
  official-map tiles, and 2 m is finer than most terrain meshes.
* **Roads and footpaths** are built from the game's own road pieces (`road_pieces.py`)
  when the map has them. Every straight, curve, end cap and crossroads in the export has
  an exact position and heading, so the pieces are joined end to end into lines that
  follow the road exactly, with the road type from the piece's model (`asf1` main road,
  `asf2`/`asf3`/`city` paved, `grav` gravel, `mud` dirt track, `path_*` footpath).
  Where each piece's ends are is measured from the map itself, so it works for any map
  and any road set, mods included. Footpath pieces are laid loosely, so they are drawn and
  traced into one line instead. Loose ends are then carried on to the road they point at
  (side streets often stop at the edge of the road they meet). On Chernarus 99% of piece
  ends meet a neighbour.
* Last, `road_tidy.py` takes out spikes where a line turns back on itself, little loops at
  junctions, ends that run a few metres past a junction, and tiny stubs. It also works on
  road files made some other way: `python road_tidy.py <roads.json> --in-place --gentle`
  (gentle only takes out spikes and junction loops).
* Maps with few or no road pieces (under `roadPiecesMinKm`, 20 km) fall back to tracing
  roads from the ground surface detected at 1 m, plus road and bridge objects. Set
  `"roadSource"` to `"pieces"` or `"surface"` in `atlas-rules.json` to force one. Traced
  roads narrower than 3.5 m become footpaths, as does anything on a path-like surface, and
  car parks, squares and runways wider than 24 m are left out.
* Every map names its surfaces differently. Read `report.txt` after the first build. If a
  surface was put in the wrong class, copy `atlas-rules.example.json` next to the export
  as `atlas-rules.json`, adjust the patterns and run `Build-Atlas-Pack.bat` again. You
  don't need to export again.

## Files

| File | Purpose |
| --- | --- |
| `road_editor.py`, `road_editor.html`, `Edit-Roads.bat` | the Road Editor (see "Fixing roads by hand") |
| `road_edits.py` | hand road edits: the file format, and applying them (builder, installer, editor) |
| `road_joins.py` | joins road and footpath ends that stop short (run by the builder; can also fix an existing pack's road files: `py -3 road_joins.py <roads.json> <footpaths.json> --in-place`) |
| `msix/` | the app's icons at the sizes Windows and the Microsoft Store use (`Square44x44Logo.targetsize-*`, `Square150x150Logo`, `Wide310x150Logo`, `StoreLogo`, 1080 px listing logo), for a future Store package |
| `Open Map Exporter.bat`, `gui/` | the Map Exporter app (`gui/map_exporter_gui.py`, Patch Atlas logo and colours, Barlow fonts under the SIL Open Font License) |
| `Start-Map-Export.bat`, `Export-Map.ps1` | launcher: temporary mission, server start, progress, clean-up |
| `mission-template.c` | the in-game exporter (Enforce Script) |
| `Build-Atlas-Pack.bat`, `build_atlas_pack.py` | pack builder |
| `known_models.json` | model to category and photo lookup, built from the official-map data and the Object Finder catalogue (`make_known_models.py` rebuilds it) |
| `atlas-rules.example.json` | classification rules you can override |
| `tests/make_synthetic_export.py` | creates a fake export from the repo's Nasdara data, to test the builder without DayZ |

This tool is not affiliated with or authorized by Bohemia Interactive a.s. Map packs
contain data that the game reports about the map. Share packs of community maps only with
the map author's permission.
