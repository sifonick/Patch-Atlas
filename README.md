# Patch Atlas data and tools

Map tiles, object data, model images and helper tools behind the **Patch Atlas** DayZ website
(formerly DayZ Mod HQ). The website itself is a Bubble app; this repository is where it loads its
map and object files from.

## How the website uses this repo

| What | Served from |
| --- | --- |
| Per-map tiles in `maps/<map>/` and everything in `data/` | GitHub Pages, published by `.github/workflows/pages.yml` (`https://sifonick.github.io/DayZ-Mod-Teamhub/...`) |
| `maps/atlas/` tile set and `assets/` images | raw.githubusercontent.com or jsDelivr (too big for Pages) |

The whole repository is about 5 GB, which is over the 1 GB Pages limit, so the Pages workflow uploads
only `maps/` (minus `atlas`) and `data/`.

## Folder map

| Path | Contents |
| --- | --- |
| `maps/atlas/` | High-resolution XYZ tile set for Chernarus, Livonia, Nasdara and Sakhal. `tile-manifest.json` lists sizes, layers, formats and zoom levels. See [the atlas guide](maps/atlas/README.md). |
| `maps/<map>/elevation/` | Terrain tiles, hillshade PNGs and `tile-settings.json` for each map. |
| `maps/<map>/paper/` | Paper map image for each map. |
| `data/buildings/` | Building datasets per world, listed in `index.json`. See [the building data notes](data/buildings/README.txt). |
| `data/roads/`, `data/trees/` | Road lines and tree positions per map. |
| `assets/model-images*/` | Object pictures at each stage of the capture pipeline (original, studio, photo, cutout, PA objects). |
| `assets/marker-icons/` | Map marker icons. |
| `tools/object-search/` | The Object Finder page and the scripts that build its catalogue. See [its README](tools/object-search/README.md). |
| `tools/object-search/studio/` | In-game studio capture batches and helpers (including the gear close-up and class fallback scripts). |
| `tools/dze-sync/` | The Patch Atlas DZE Sync app. Released by `.github/workflows/dze-sync-release.yml`. See [its README](tools/dze-sync/README.md). |
| `tools/HeightMaps4m/` | Height map export for the elevation tiles. |
| `tools/test-grid/` | A small test `.dze` and Object Spawner JSON. |
| `Mods/@PatchAtlas_Studio/` | The DayZ studio mod used for captures. |
| `Patch-Atlas-Overnight-Two-PC/` | Two-PC overnight capture kit. See its `README.txt`. |

## Run the Object Finder locally

From the repo root:

```
python -m http.server 8000
```

Then open http://localhost:8000/tools/object-search/?debug

## Releasing DZE Sync

Bump `VERSION` in `tools/dze-sync/dze_sync_app.py`, add a CHANGELOG entry, and push to `main`.
The workflow builds the Windows `.exe`, publishes the release and posts the notes to Discord.
