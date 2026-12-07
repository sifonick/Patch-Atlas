# Patch Atlas map and object data

Map tiles, terrain, world data and object images used by the Patch Atlas website
(formerly DayZ Mod HQ). The website loads these files from jsDelivr,
raw.githubusercontent.com and GitHub Pages.

| Path | Contents |
| --- | --- |
| `maps/atlas/tile-manifest.json` | Map sizes, tile layers, formats and zoom levels for Chernarus, Livonia, Nasdara and Sakhal. Resolve tile templates relative to this file. |
| `maps/atlas/tiles/` | XYZ tiles: satellite, paper, roads, buildings, trees and three place-name tiers per map. |
| `maps/atlas/empty-tiles.json` | Fully transparent overlay tiles the map skips. Rebuild with `tools/make-empty-tiles.py`. |
| `maps/<map>/elevation/` | Terrarium terrain tiles, hillshade tiles and `tile-settings.json` for each map. |
| `maps/<map>/paper/` | Full-size paper map image (Chernarus, Livonia, Sakhal). |
| `maps/<map>/web/` | Single-image versions of each map (2048 px and 8192 px satellite, place-name overlays) used as the website's map base layer images. |
| `data/buildings/index.json` | Building datasets for each world. Resolve filenames relative to this index. |
| `data/roads/`, `data/trees/` | Road lines and tree positions for each world. |
| `assets/model-images*/` | Object Finder images (see `tools/object-search/README.md`). |
| `tools/object-search/` | Object Finder catalogue, search index and build scripts. |
| `tools/dze-sync/` | DZE Sync app source; released by `.github/workflows/dze-sync-release.yml`. |
| `Mods/@PatchAtlas_Studio/` | The studio mod used to photograph objects. |
| `Patch-Atlas-Overnight-Two-PC/` | Two-PC overnight photo capture kit. |

Only `maps/<map>/` and `data/` are published to GitHub Pages
(`.github/workflows/pages.yml`); everything else is served from jsDelivr or raw GitHub.

See [the atlas guide](maps/atlas/README.md) for tile coordinates and
[the building data notes](data/buildings/README.txt) for object coordinates.

To test the Object Finder locally, run `python -m http.server 8000` in the repository
root and open http://localhost:8000/tools/object-search/?debug
