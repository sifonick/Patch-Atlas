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

**Satellite imagery never goes into this repo** (content compliance plan); see
"Satellite imagery (private, Cloudflare)" below. The website is told the outcome in
`private_sat_dataset`, `private_sat_maxzoom` and `private_sat_status` (`uploaded`, or `held` when
the R2 secrets aren't set up, so the tiles are published nowhere).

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
| MP-08 | Imagery | The screenshot satellite tiles couldn't be uploaded to the private map gateway (R2 secrets missing or wrong) |

The website adds two of its own when GitHub goes quiet:

| Code  | Meaning |
|-------|---------|
| MP-90 | The install never started: GitHub didn't pick it up within 5 minutes |
| MP-91 | The install stopped reporting: no progress for 20 minutes |

## Satellite imagery (private, Cloudflare)

Satellite tiles never go into this repository, because it is public. When a pack's
`pack.json` says its satellite layer is **top-down in-game screenshots**
(`provenance.satellite`, written by the Map Exporter's capture step), the installer packs those
tiles into a few `.bin` files with an index (`--private-imagery DIR`) and
`publish_private_imagery.py` uploads them to the R2 bucket behind the map gateway
(`pa-map-session-gateway`, nasdara.patch-atlas.com) under `imagery/<key>/`, then points
`imagery/registry.json` at the new version. The gateway serves them at
`/_team/assets/maps/atlas/tiles/<key>/sat/{z}/{x}/{y}.jpg` only to a signed-in team session, and
only while the dataset `<key>.imagery.2d` has Private on (and isn't locked) in the owner
dashboard's Content compliance tab.

After switching the registry, the install waits (up to 10 minutes) until the gateway's
`/_health/imagery/<key>` says it can serve the new version (registry, index and every data file
readable) before telling the website it's done. If it never does, the run ends with a warning
pointing at the Worker's logs. A gateway without that check (older than
`tools/MapGateway/worker.js`) is not waited on.

In the public `tile-manifest.json` the map's `sat` layer becomes the relief stand-in, and a
`privateSat` entry says where the private layer is. A satellite layer taken from the game's
texture files (PAA), or with no provenance, is left out entirely.

One-time setup: repo secrets `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` (an R2 API
token with Object Read & Write on that bucket only), optional `R2_BUCKET`.
