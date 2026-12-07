# DZE location sync

Puts each build, prefab or event from the build tracker on the Patch Atlas map,
using its `.dze` file. The tracker row (Map task) whose name matches the file
name (with or without `.dze`) gets one pin at the centre of the file's objects.

- Only rows still unplaced, or placed by this sync before, are moved. Pins
  placed by hand stay put (`--force` moves them too).
- Each moved row records the file in **DZE file** and the time in **DZE synced**.
- Only new or changed files are sent each hour.
- Files outside the map edge, with no objects or an unknown map are listed and skipped.

Patch Atlas side: backend workflow `dze_set_location`. Each community uses its
own **DZE sync key**, so any community owner can run this for their own
community, and a key only ever changes that community's rows. The owner
creates the key on **Settings > Sheets > DZE build sync**, where the community
ID is shown too. Replacing the key stops the old one straight away. A wrong
key changes nothing (the request still returns OK, so check the map if pins
don't appear).

## The easy way: the Patch Atlas DZE Sync app

`PatchAtlasDzeSync.exe` does everything below without a command window:

1. Double-click it. In **Settings**, enter your **community ID** and **DZE sync key** (Patch Atlas >
   Settings > Sheets > DZE build sync) and choose Live or Development. In **Folders**, **Add folder**
   for each folder of .dze files, giving each a build type (Builds, Prefabs, Roadblocks...).
2. Press **Save**. It copies itself to `%LOCALAPPDATA%\Programs\Patch Atlas DZE Sync`, adds a Start
   menu shortcut and syncs in the background every hour (or whatever you set). No window opens.
3. Open it again from the Start menu any time. The menu on the left has:
   - **Dashboard**: last and next sync, how many builds are on the map per build type, the latest
     sync's results, **Sync now** and **Check files** (shows what would be sent, sends nothing).
   - **Sheet check**: your files compared with the rows in your linked Google Sheets: files with no
     row (with the closest row and why it didn't match), rows with no file, and files matched despite
     a different name. **Open** opens a sheet; **Copy all names** copies the missing names to paste
     into your sheet.
   - **Folders**, **Settings**, **Activity log**, **Help** and **About** (version number and what's new).

Settings, the list of sent files and the log are in `%APPDATA%\Patch Atlas DZE Sync`.
Untick "Sync automatically" and Save to stop the background sync.

Get the .exe from the `dze-sync` release on GitHub
(https://github.com/sifonick/Patch-Atlas/releases/download/dze-sync/PatchAtlasDzeSync.exe), or build
it yourself with `Build-Exe.cmd`.

### Releasing a new version (updates and Discord)

1. In `dze_sync_app.py`, raise `VERSION` (e.g. 1.4.0 -> 1.5.0) and add an entry at the top of
   `CHANGELOG` with what's new.
2. Commit and push. The **Release DZE Sync app** workflow (`.github/workflows/dze-sync-release.yml`)
   builds the .exe, makes the release `dze-sync-v1.5.0`, updates the `dze-sync` release and posts
   the change log to Discord.
3. Every installed copy finds the new version within a few hours (or when it's opened, with an
   **Update and restart** button) and installs it. Untick "Install new versions of this app
   automatically" in Settings to stop that.

Pushes that don't change `VERSION` don't release anything. Discord needs the repository secret
`DZE_SYNC_DISCORD_WEBHOOK` (GitHub > Settings > Secrets and variables > Actions) set to the
channel's webhook link; it is never stored in the repository. Windows may say "Windows protected your PC" the first time because the
file isn't signed: click **More info**, then **Run anyway**.

### Microsoft Store version (no "Windows protected your PC")

The Store signs the app for free, so Store installs get no SmartScreen warning.

1. In Partner Center, reserve the name, then copy the three values from **Product management >
   Product identity** into `msix/msix.json`.
2. Install the Windows SDK once, then double-click `Build-Msix.cmd`. It makes
   `build/PatchAtlasDzeSync_<version>_x64.msix` (version from `VERSION`, e.g. 1.4.0 -> 1.4.0.0).
3. Upload that file to Partner Center (unsigned; the Store signs it). For the listing, use
   `msix/store-listing-logo-1080.png` and the Patch Atlas privacy page.

The Store copy doesn't install or update itself: the Store does that, so it has no "Install new versions"
option or "Check for updates" button. It schedules its background sync through the package's alias,
`%LOCALAPPDATA%\Microsoft\WindowsApps\PatchAtlasDzeSync.exe --run`. For each new version, raise `VERSION`,
run `Build-Msix.cmd` and upload the new .msix as a new submission. The GitHub .exe is unchanged.

## Option 1: a folder on this PC

1. Double-click `Setup-Hourly-Sync.cmd`.
2. Add each folder with `.dze` files (builds, prefabs, roadblocks and so on),
   then your community ID and your DZE sync key (both on Settings > Sheets >
   DZE build sync). To change folders later, run it again or edit the
   `"folders"` list in `config.json`.
3. It saves `config.json` (never committed) and adds an hourly Windows task,
   **Patch Atlas DZE sync**. Results are written to `sync.log`.

Run by hand any time:

```
python tools/dze-sync/dze_sync.py --dry-run   # see what would be sent
python tools/dze-sync/dze_sync.py             # send new or changed files
python tools/dze-sync/dze_sync.py --all       # send everything again
```

## Option 2: a folder in this GitHub repo

1. Copy `dze-sync.yml` to `.github/workflows/dze-sync.yml`.
2. Add repository secrets `PATCH_ATLAS_KEY` (DZE sync key) and
   `PATCH_ATLAS_COMMUNITY` (community ID).
3. Commit `.dze` files into a `dze/` folder at the repo root. The workflow runs
   every hour, and straight away when files in `dze/` change.

## Test version or live

`version` in `config.json` (or `PATCH_ATLAS_VERSION` in the workflow) is `test`
(Main, the development version) at first. Check the pins there, then deploy
Patch Atlas to live and switch it to `live`.

## Maps

| .dze world | Patch Atlas map | Size |
| --- | --- | --- |
| chernarusplus | Chernarus | 15360 m |
| enoch | Livonia | 12800 m |
| sakhal | Sakhal | 15360 m |
| nasdara | Nasdara | 16384 m |

Map X = x / size × 1000, Map Y = (size − z) / size × 1000, the same units the map
uses for pins placed by hand.

## Object counts and the Prefabs button

Every sync also sends each file's object count, which is saved on the tracker row as **DZE objects**.
On the map page, the **Prefabs** button (top left) lists every tracker row whose name matches a building class on the current map (for example `Land_Shed_W1.dze`). Each entry shows how many times that building appears, the objects per copy, and the total, so you can see the performance cost at a glance. Click a row to circle every place it will spawn. If you click a prefab's own pin, the button changes to "Show all N places".

Prefabs saved away from the map (out at sea, for example) still send their object count. They keep their pin position and are never moved off the map.

## Build types on the map

Each folder is a build type, and the map's **Layers** tab gets a switch for
each one under **BUILD TYPES** (with how many tracker rows it has), so you can
show or hide them. Your choice is saved to your account.

The type is the folder's name with a capital first letter (`prefabs` becomes
**Prefabs**). To call it something else, or to add another type, give the
folder a `type` in `config.json`:

```json
"folders": [
  {"path": "C:/.../Builds", "type": "Builds"},
  {"path": "C:/.../prefabs", "type": "Prefabs"},
  {"path": "C:/.../roadblocks", "type": "Roadblocks"},
  {"path": "C:/.../events", "type": "Events"}
]
```

Running `Setup-Hourly-Sync.cmd` again also asks for a type when you add a
folder. A new type appears on the map after its first sync. Hiding the
Prefabs type also takes those rows out of the Prefabs button's list.
