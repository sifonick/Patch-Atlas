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

**Satellite imagery never goes into this repo** (content compliance plan). A pack whose
satellite layer comes from top-down in-game screenshots (`pack.json`
`provenance.satellite.distribution = "private"`) has those tiles written to `--private-out`
instead; the workflow uploads them to the private Cloudflare R2 bucket (dataset
`<key>.imagery.2d`, same paths `maps/atlas/tiles/<key>/sat/...`) and tells the website
(`private_sat_dataset`, `private_sat_prefix`, `private_sat_status` = `uploaded`, `held` when the
R2 secrets aren't set up, or `failed`). Any other satellite imagery (PAA-derived or unmarked) is
dropped. The manifest entry never gets the pack's `sat` layer, so the public map keeps its
current base (or the topo stand-in). Serving the private tiles to signed-in team members is the
job of the map gateway Worker on Cloudflare.

`result.json` holds what the website needs: map size, terrain height range, file paths and
the place names converted to the website's Place names JSON format.

## Progress and error codes

While it runs, the workflow sends progress to the website's `map_pack_progress` backend
workflow (same address as the callback, ending in `map_pack_progress` instead of
`map_pack_installed`), using `report_progress.sh`. The website shows it as a progress bar.

If an install fails, the message sent back starts with an error code for the stage it had reached:

| Code  | Stage | Meaning |
|-------|-------|---------|
| MP-01 | Start | The map name or key isn't valid |
| MP-02 | Checkout | GitHub couldn't check out the repository |
| MP-03 | Download | The pack couldn't be downloaded from the website's file storage |
| MP-04 | Install | The zip isn't a valid map pack, or couldn't be unpacked |
| MP-05 | Save | The map files couldn't be committed and pushed to main (the install now fails here instead of reporting a commit GitHub refused) |
| MP-06 | Publish | GitHub Pages couldn't be started |
| MP-07 | Any | The run was cancelled or hit the 45 minute time limit |

The website adds two of its own when GitHub goes quiet:

| Code  | Meaning |
|-------|---------|
| MP-90 | The install never started: GitHub didn't pick it up within 5 minutes |
| MP-91 | The install stopped reporting: no progress for 20 minutes |
