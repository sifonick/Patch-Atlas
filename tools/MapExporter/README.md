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
   With it ticked the pack also gets the map's own **satellite image**, taken from the map's files (see below).
4. Press **Start export**. The window shows each pass, a progress bar and the log. When it's
   done, **Show pack in folder** points at `PatchAtlas-<world>-pack.zip`, ready to upload on the
   website (Settings > General > Install a map pack).

The app runs `Export-Map.ps1` with the same options described below, so everything here
still applies. It needs Python 3 (python.org); the .bat opens the download page if it's
missing, and the app installs numpy and Pillow for the pack builder if they're missing.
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
   | `-SatUpscale` | | with `-Tiles`: add an AI-upscaled satellite zoom level (see below) |
| `-Tiles` | | also build the raster tiles, including the map's satellite image (`--tiles` works too); without it the pack has no base map |

   The console shows progress. A 16 km map takes a few hours, mostly the surface pass.
   It is safe to stop: run it again and it continues from the last finished pass
   (heights, then objects, then surfaces).

4. When it's done, the pack builder runs on its own and writes
   `Exports\<world>\PatchAtlas-<id>-pack.zip`.

To rebuild a pack (for example with different rules, or with raster tiles):

```bat
Build-Atlas-Pack.bat "Exports\deerisle" --tiles --map-name "Deer Isle"
```

For an export made before satellite support (no `mods.txt` in the export folder), say where the
map's mod folders are:

```bat
Build-Atlas-Pack.bat "Exports\deerisle" --tiles --map-name "Deer Isle" --sat-from "D:\SteamLibrary\steamapps\workshop\content\221100\<map id>"
```

## Satellite image

Every DayZ terrain carries its own satellite image: the map maker's satellite texture is cut into
overlapping squares (`<world>\data\layers\s_XXX_YYY_lco.paa`), and each square's terrain material
(`p_XXX-YYY_lNN.rvmat`) says exactly where it lies on the ground. With `--tiles`, `sat_tiles.py`
finds those files inside the map's PBOs, decodes them (PBO, binarized config, PAA, LZO and DXT are
all read in plain Python, nothing else to install), cuts away the overlaps and writes
`maps/atlas/tiles/<id>/sat/{z}/{x}/{y}.jpg` in the same layout as the official maps.

* `Export-Map.ps1` writes the mod folders it loaded to `mods.txt` in the export folder, and the pack
  builder looks there. `--sat-from "<folder>;<folder>"` overrides it, `--no-sat` skips it.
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

### Optional AI upscaling (`--sat-upscale`)

`--sat-upscale` (*AI upscale the satellite image* in the app, `-SatUpscale` for Export-Map.ps1) adds
one more satellite zoom level (zoom 7 by default) made by **Real-ESRGAN** (`realesrgan-x4plus`) through
`realesrgan-ncnn-vulkan`. It runs on any Vulkan graphics card, AMD, NVIDIA or Intel, with no CUDA or
Python packages needed. On Windows it is downloaded once (about 47 MB, checksum checked) into
`upscaler\` next to this tool; elsewhere put the program there or pass `--upscaler <path>`.

* **The extra detail is AI-generated.** It looks sharper, but it is invented by the model, not taken
  from the map. The report and the tile manifest (`aiUpscaled`) say so.
* Cost for a 16 km map: 16,384 more tiles, about 250 to 350 MB, and 10 to 40 minutes on a mid-range GPU.
* Tiles are upscaled in overlapping 1024 px blocks, so there are no seams between tiles.
* GPU memory: the upscaler works in small tiles (128 px, one image at a time). If the GPU runs out of
  memory it retries the same blocks with tile size 64, then 32, then on the next GPU. When there are
  several GPUs (a laptop's built-in one plus a dedicated card), the dedicated one is tried first. The
  log says which GPU and tile size it settled on. To pin them: `--upscale-gpu <n>` / `--upscale-tile <n>`
  for build_atlas_pack.py (`--gpu` / `--tile` for sat_upscale.py).
* On a laptop that only shows its built-in GPU (for example an ASUS ROG in Eco mode), turn the
  dedicated card on (Armoury Crate > GPU Mode > Standard or Ultimate, plugged in) before building.
* If no Vulkan GPU can run it (or the download fails), the step is skipped and the pack keeps its
  normal satellite tiles. To add it to a pack you already built:
  `py -3 sat_upscale.py "Exports\deerisle\pack\maps\atlas\tiles\deerisle"`, then re-zip and set
  the sat layer's `maxNativeZoom` to 7 in its tile-manifest file (simpler: rebuild with `--sat-upscale`).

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
| with `--tiles`: `maps/atlas/tiles/<id>/{topo,sat,roads,buildings}/...` | 256 px XYZ tiles z0-6: a relief and land-cover base map, the map's own satellite image (`sat`) when its PBOs can be read, plus road and building overlays |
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
