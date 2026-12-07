# Map pack installer

Puts a Patch Atlas map pack (the `PatchAtlas-<id>-pack.zip` that the Map Exporter builds)
into this repository, so the website can show the map.

Normally you don't run this yourself: upload the pack on the website (Settings > Maps >
**Install a map pack**). The website sends the zip to the **Install map pack** GitHub
workflow (`.github/workflows/install-map-pack.yml`), which runs this script, commits the
files to `main`, republishes GitHub Pages and then sets up the map's layer on the website.

To install a pack by hand instead:

```bat
py -3 tools\MapPackInstaller\install_map_pack.py PatchAtlas-deerisle-pack.zip --map-name "Custom Map 1" --dry-run
py -3 tools\MapPackInstaller\install_map_pack.py PatchAtlas-deerisle-pack.zip --map-name "Custom Map 1" --result result.json
```

`--map-name` is the map's name on the website. The website passes `--key` itself: the plain key for
the platform owner, and the key plus `-<community id>` for a community admin, so communities never
overwrite each other's maps.

`--map-name` (by hand) The files go under the website's key for
that name (lower case, letters and digits: `Custom Map 1` -> `custommap1`), because the
map page looks files up by that key. `--key` sets it directly. `--dry-run` only checks the
pack. A pack split into parts can be given as several files, in order.

| From the pack | Into the repo |
| --- | --- |
| `data/buildings/<id>_buildings.json` | same name, plus its `data/buildings/index.json` entry (named `<key>_buildings.json` if another map already uses `<id>`) |
| `data/roads/<id>_smooth.json`, `_footpaths_smooth.json` | `data/roads/<key>_...` |
| `data/trees/<id>...`, `data/labels/<id>...`, `data/objects/<id>...` | same folders, `<key>` names |
| `maps/<id>/elevation/...` | `maps/<key>/elevation/...` (old tiles are removed first) |
| `maps/atlas/tiles/<id>/...` + `tile-manifest-<id>.json` | `maps/atlas/tiles/<key>/...` + an entry in `maps/atlas/tile-manifest.json` |

`result.json` holds what the website needs: map size, terrain height range, file paths and
the place names converted to the website's Place names JSON format.
