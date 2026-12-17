<#
Patch Atlas Map Exporter - launcher

Starts a private local DayZ Dedicated Server on the chosen terrain with the
map's mods loaded, runs the in-game sampler (mission-template.c) and copies the
raw export to the output folder. With -Tiles it then takes the satellite image as
top-down screenshots in the DayZ game (map_capture.py, offline mission; leave the PC
alone while it runs). Then, if Python is available, builds the Patch Atlas pack with
build_atlas_pack.py.

Satellite source (-SatSource, with -Tiles):
  screenshots       default: top-down in-game screenshots. The pack marks the layer
                    private (dataset <map>.imagery.2d): it is not for the public repo.
  none              no satellite layer
  pbo-private-test  PRIVATE TESTING ONLY: the map's own texture files (PAA-derived,
                    excluded by the compliance plan). Never share or install that pack.
The screenshots are kept in <output>\captures\<world> and the capture carries on from
the last saved shot when the export is run again.

Examples
  .\Export-Map.ps1 -World deerisle -Mods "@CF;@DeerIsle"
  .\Export-Map.ps1 -World chernarusplus
  .\Export-Map.ps1 -World chernarusplus -Tiles      (raster tiles and the screenshot satellite layer; --tiles works too)
  .\Export-Map.ps1 -World chernarusplus -Tiles -SatSource none
  .\Export-Map.ps1 -World namalsk -Mods "@CF;D:\Mods\@Namalsk Island;D:\Mods\@Namalsk Survival" -HeightSpacing 2
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [string]$World,
    [string]$Mods = '',
    [string]$ServerFolder,
    [string]$OutputFolder,   # default: the Exports folder next to this script
    [string]$MapId,
    [string]$MapName,
    [int]$HeightSpacing = 4,
    [int]$CoarseSpacing = 4,
    [int]$Port = 2462,
    [switch]$NoBuild,
    [switch]$Tiles,
    [switch]$SatSharpen,
    [ValidateSet('screenshots', 'none', 'pbo-private-test')][string]$SatSource = 'screenshots',
    # testing: only capture this part of the map, "X0 Z0 X1 Z1" in metres
    [string]$CaptureArea,
    # the shot check: how many times bad shots are retaken automatically, and whether to build anyway
    [int]$SatRetakes = 2,
    [switch]$AcceptSatQa,
    # after each check, open the whole map in the browser to mark (or clear) squares to retake
    [switch]$ReviewSat,
    # anything else on the command line, such as the pack builder's --tiles spelling
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)
$ErrorActionPreference = 'Stop'
# set here, not as a param() default: with [CmdletBinding()] Windows PowerShell 5.1
# leaves $PSScriptRoot empty while defaults are evaluated
if (!$OutputFolder) { $OutputFolder = Join-Path $PSScriptRoot 'Exports' }

# Accept the pack builder's --option spellings, and say so if an option isn't recognised
# (before this, unknown options were silently ignored, so --tiles built a pack without tiles).
$unknown = @()
foreach ($a in @($Rest)) {
    if (!$a) { continue }
    switch -Regex ($a) {
        '^(--?|/)tiles$'    { $Tiles = $true; continue }
        '^(--?|/)sat-?sharpen$' { $SatSharpen = $true; continue }
        '^(--?|/)sat-?upscale$' { Write-Host 'AI upscaling was removed from the exporter, so -SatUpscale is ignored.'; continue }
        '^(--?|/)no-?build$' { $NoBuild = $true; continue }
        '^(--?|/)sat-?source[=:](screenshots|none|pbo-private-test)$' { $SatSource = $Matches[2]; continue }
        '^(--?|/)no-?sat$'  { $SatSource = 'none'; continue }
        default             { $unknown += $a }
    }
}
if ($unknown.Count) {
    Write-Warning ("Not recognised, so ignored: " + ($unknown -join ' '))
    Write-Host 'Options: -World <name> -Mods "<@A;@B>" -ServerFolder <dir> -OutputFolder <dir> -MapId <id> -MapName "<name>"'
    Write-Host '         -HeightSpacing <m> -CoarseSpacing <m> -Port <n> -Tiles -SatSource screenshots|none|pbo-private-test -SatSharpen -NoBuild'
    $answer = Read-Host 'Press Enter to carry on without them, or type N to stop'
    if ($answer -match '^\s*n') { exit 1 }
}

function Find-Server {
    $candidates = @(
        (Join-Path ${env:ProgramFiles(x86)} 'Steam\steamapps\common\DayZServer'),
        (Join-Path $env:ProgramFiles 'Steam\steamapps\common\DayZServer')
    )
    $vdf = Join-Path ${env:ProgramFiles(x86)} 'Steam\steamapps\libraryfolders.vdf'
    if (Test-Path $vdf) {
        foreach ($m in [regex]::Matches((Get-Content $vdf -Raw), '"path"\s+"([^"]+)"')) {
            $candidates += (Join-Path ($m.Groups[1].Value -replace '\\\\','\') 'steamapps\common\DayZServer')
        }
    }
    foreach ($c in $candidates) { if ($c -and (Test-Path (Join-Path $c 'DayZServer_x64.exe'))) { return $c } }
    return (Read-Host 'Enter the folder containing DayZServer_x64.exe (install "DayZ Server" from Steam > Library > Tools)').Trim('"')
}

if (!$ServerFolder) { $ServerFolder = Find-Server }
$server = (Resolve-Path -LiteralPath $ServerFolder).Path
$exe = Join-Path $server 'DayZServer_x64.exe'
if (!(Test-Path -LiteralPath $exe)) { throw "DayZServer_x64.exe not found in $server" }

if (!$World) {
    Write-Host ''
    Write-Host 'World name = the part after the dot in the map''s mission folder name.'
    Write-Host '  dayzOffline.chernarusplus -> chernarusplus     dayzOffline.enoch -> enoch'
    Write-Host '  dayzOffline.sakhal        -> sakhal            dayzOffline.nasdara -> nasdara'
    Write-Host '  empty.deerisle            -> deerisle          regular.namalsk   -> namalsk'
    $World = (Read-Host 'World name').Trim()
    if (!$Mods) { $Mods = (Read-Host 'Mods to load, separated by ; (blank for an official map). Example: @CF;@DeerIsle').Trim() }
}
$World = $World.ToLower()
if ($World -notmatch '^[a-z0-9_\-]+$') { throw "World name '$World' should only contain letters, digits, - and _" }
if ($HeightSpacing -lt 1 -or $CoarseSpacing -lt 1 -or (32 % $CoarseSpacing) -ne 0) {
    throw 'CoarseSpacing must divide 32 (1, 2, 4, 8, 16 or 32) and spacings must be at least 1 m.'
}

# Resolve every mod to an absolute folder so DayZ finds it wherever it lives.
$modList = @()
foreach ($m in ($Mods -split ';' | ForEach-Object { $_.Trim().Trim('"') } | Where-Object { $_ })) {
    $p = if ([IO.Path]::IsPathRooted($m)) { $m } else { Join-Path $server $m }
    if (!(Test-Path -LiteralPath $p)) {
        $workshop = Join-Path (Split-Path (Split-Path $server)) 'workshop\content\221100'
        throw "Mod folder not found: $p`nCopy or link the mod into the server folder, or give its full path. Steam Workshop mods for the game client are under $workshop\<id>, and also in the DayZ game folder as !Workshop\@Name."
    }
    $modList += (Resolve-Path -LiteralPath $p).Path
}
$modArg = ($modList -join ';')

$dest = [IO.Directory]::CreateDirectory($OutputFolder).FullName
$profile = [IO.Directory]::CreateDirectory((Join-Path $dest "profiles\$World")).FullName
$exportDir = Join-Path $profile "PatchAtlasExport\$World"
$final = Join-Path $dest $World
# screenshots live outside $final, which is replaced on every run
$capDir = Join-Path $dest "captures\$World"
$lockPath = Join-Path $profile 'export.lock'
try { $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None') }
catch { throw "Another exporter is already using $profile. Use its window for progress." }

$template = Get-Content (Join-Path $PSScriptRoot 'mission-template.c') -Raw
$template = $template.Replace('__WORLD__', $World).Replace('__HEIGHT_SPACING__', "$HeightSpacing").Replace('__COARSE_SPACING__', "$CoarseSpacing")

try {
    if (!(Test-Path (Join-Path $exportDir 'export.done.txt'))) {
        $name = "PatchAtlasExport_$([Guid]::NewGuid().ToString('N').Substring(0,8)).$World"
        $mission = Join-Path $server "mpmissions\$name"
        $null = New-Item -ItemType Directory -Path $mission
        $cfg = Join-Path $server "$name.cfg"
        $profileAlias = 'PAExportProfile_' + [Guid]::NewGuid().ToString('N').Substring(0,8)
        $junction = $null; $proc = $null
        try {
            # DayZ wants a short relative profile path; a junction avoids spaces in Documents paths.
            $junction = New-Item -ItemType Junction -Path (Join-Path $server $profileAlias) -Target $profile
            $template | Set-Content -LiteralPath (Join-Path $mission 'init.c') -Encoding ASCII
            $password = [Guid]::NewGuid().ToString('N')
            @(
                'hostname="Patch Atlas local map export";', "password=`"$password`";", "passwordAdmin=`"$([Guid]::NewGuid().ToString('N'))`";",
                'maxPlayers=1;', 'verifySignatures=0;', 'disableVoN=1;', 'storageAutoFix=1;', 'instanceId=972;',
                "steamQueryPort=$($Port + 3);", "class Missions { class DayZ { template=`"$name`"; }; };"
            ) | Set-Content -LiteralPath $cfg -Encoding ASCII

            $serverArgs = @("-config=$name.cfg", "-profiles=$profileAlias", "-port=$Port", '-dologs', '-adminlog', '-noPause', '-noSplash')
            if ($modArg) { $serverArgs += "`"-mod=$modArg`"" }
            Write-Host ""
            Write-Host "Exporting '$World'. This runs heights, objects, then surfaces (roads/paths)."
            Write-Host "Large maps can take a few hours. Progress: $exportDir\progress.txt"
            $proc = Start-Process -FilePath $exe -WorkingDirectory $server -ArgumentList $serverArgs -PassThru -WindowStyle Minimized
            $started = Get-Date; $lastSize = -1; $lastChange = Get-Date; $lastLine = ''
            while (!(Test-Path (Join-Path $exportDir 'export.done.txt'))) {
                Start-Sleep -Seconds 5
                if ($proc.HasExited) {
                    $rpt = Get-ChildItem $profile -Filter '*.RPT' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
                    throw "The DayZ server closed before the export finished. Check the world name '$World' and the mod list, then read $($rpt.FullName). Rerunning continues from the last finished pass."
                }
                $progress = Join-Path $exportDir 'progress.txt'
                if (Test-Path $progress) {
                    $line = Get-Content $progress -Tail 1
                    if ($line -ne $lastLine) { Write-Host ("[{0:hh\:mm\:ss}] {1}" -f ((Get-Date) - $started), $line); $lastLine = $line }
                    $size = (Get-ChildItem $exportDir -File | Measure-Object Length -Sum).Sum
                    if ($size -ne $lastSize) { $lastSize = $size; $lastChange = Get-Date }
                } elseif (((Get-Date) - $started).TotalMinutes -gt 10) {
                    throw "The server has not started the export after 10 minutes. Check $profile for the server log (*.RPT): a wrong world name or a missing dependency mod is the usual cause."
                }
                if (((Get-Date) - $lastChange).TotalMinutes -gt 20) { throw "No export progress for 20 minutes. See $profile for the server log." }
            }
        } finally {
            if ($proc -and !$proc.HasExited) { $proc.Kill(); $proc.WaitForExit() }
            if ($junction) { [IO.Directory]::Delete((Join-Path $server $profileAlias)) }
            if (Test-Path $cfg) { Remove-Item -LiteralPath $cfg }
            if (Test-Path $mission) { Remove-Item -LiteralPath $mission -Recurse -Force }
        }
    }
    # captures from before they had their own folder: move them out so they survive
    $oldCap = Join-Path $final 'captures'
    if ((Test-Path -LiteralPath (Join-Path $oldCap 'capture.json')) -and !(Test-Path -LiteralPath $capDir)) {
        $null = New-Item -ItemType Directory -Force -Path (Split-Path $capDir)
        Move-Item -LiteralPath $oldCap -Destination $capDir
        Write-Host "Moved the earlier screenshots to $capDir"
    }
    if (Test-Path $final) { Remove-Item -LiteralPath $final -Recurse -Force }
    Copy-Item -LiteralPath $exportDir -Destination $final -Recurse
    # where the map's PBOs are: only used by -SatSource pbo-private-test (private testing)
    # DLC maps (Sakhal, Nasdara) keep their terrain in their own server subfolder, e.g. <server>\nasdara\addons
    $satFrom = if ($modList.Count) { $modList } else {
        $dlc = Join-Path $server $World
        if (Test-Path -LiteralPath (Join-Path $dlc 'addons')) { @($dlc, (Join-Path $server 'addons')) } else { @(Join-Path $server 'addons') }
    }
    [IO.File]::WriteAllLines((Join-Path $final 'mods.txt'), [string[]]$satFrom)
    Write-Host "Raw export ready: $final"
} finally { $lock.Dispose() }

$python = Get-Command py -ErrorAction SilentlyContinue
$pyArgs = @('-3')
if (!$python) { $python = Get-Command python -ErrorAction SilentlyContinue; $pyArgs = @() }

# Satellite image: top-down screenshots in the game (resumable)
$capOk = $false
if ($Tiles -and $SatSource -eq 'screenshots') {
    if (!$python) {
        Write-Warning 'Python 3 not found, so no satellite screenshots were taken.'
    } else {
        Write-Host ''
        Write-Host 'Satellite image: taking top-down screenshots in DayZ (offline, on a private capture mission).'
        Write-Host 'LEAVE THE PC ALONE until this pass finishes: anything over the DayZ window ends up in the map.'
        Write-Host "Large maps take one to two hours. To pause, create STOP.txt in $capDir; running the export again carries on."
        $capArgs = $pyArgs + @((Join-Path $PSScriptRoot 'map_capture.py'), 'capture', '--export', $final, '--out', $capDir, '--launch')
        if ($modArg) { $capArgs += @('--mods', $modArg) }
        if ($CaptureArea) { $capArgs += @('--area') + @($CaptureArea -split '[\s,;]+' | Where-Object { $_ }) }
        & $python.Source @capArgs
        $capOk = ($LASTEXITCODE -eq 0)
        if ($capOk) { Write-Host "Satellite screenshots: done ($capDir)" }
        else { Write-Warning "Satellite screenshots not finished (see $capDir\capture-log.txt). The pack is built without a satellite layer; run the export again to carry on from the last shot." }
        # check every shot against its neighbours (blur, pop-ups, frozen or dark frames, gaps) and
        # retake the bad ones while the game is set up; the report is captures\<world>\qa\report.html
        $checkArgs = $pyArgs + @((Join-Path $PSScriptRoot 'map_capture.py'), 'check', '--captures', $capDir)
        for ($round = 0; $capOk; $round++) {
            Write-Host 'Satellite screenshots: checking them for blur, pop-ups, frozen frames and gaps.'
            & $python.Source @checkArgs
            $checkCode = $LASTEXITCODE
            if ($checkCode -ne 0 -and $checkCode -ne 2) { Write-Warning 'Satellite check could not run.'; $capOk = $false; break }
            if ($ReviewSat) {
                # the whole map in the browser: the check's picks start marked; add or clear squares, then Save and continue
                Write-Host 'Satellite review: opening the map in your browser. Mark the squares to retake, then press Save and continue.'
                & $python.Source @($pyArgs + @((Join-Path $PSScriptRoot 'map_capture.py'), 'review', '--captures', $capDir, '--wait'))
                $marked = @(Get-Content (Join-Path $capDir 'qa\retake.txt') -ErrorAction SilentlyContinue | Where-Object { $_.Trim() })
                if ($marked.Count -eq 0) {
                    Write-Host 'Satellite review: nothing marked to retake.'
                    if ($checkCode -ne 0) { $AcceptSatQa = $true }      # you looked and kept the flagged shots
                    break
                }
                if ($round -ge $SatRetakes) { Write-Warning "Satellite review: $($marked.Count) square(s) still marked after $SatRetakes retake round(s); run the export again to retake them."; if (!$AcceptSatQa) { $capOk = $false }; break }
                Write-Host "Satellite review: retaking $($marked.Count) marked square(s) (round $($round + 1) of $SatRetakes). LEAVE THE PC ALONE."
                & $python.Source @($pyArgs + @((Join-Path $PSScriptRoot 'map_capture.py'), 'retake', '--captures', $capDir))
                & $python.Source @capArgs
                if ($LASTEXITCODE -ne 0) { Write-Warning 'Satellite retake did not finish.'; $capOk = $false; break }
                continue
            }
            if ($checkCode -eq 0) { Write-Host 'Satellite check: passed.'; break }
            if ($round -ge $SatRetakes) {
                Write-Warning "Satellite check: bad shots are left after $SatRetakes retake round(s). See $capDir\qa\report.html."
                if (!$AcceptSatQa) { Write-Warning 'The pack is built without a satellite layer. Run the export again to retake them, or add -AcceptSatQa to use them as they are.'; $capOk = $false }
                break
            }
            Write-Host "Satellite check: retaking the bad shots (round $($round + 1) of $SatRetakes). LEAVE THE PC ALONE."
            & $python.Source @($pyArgs + @((Join-Path $PSScriptRoot 'map_capture.py'), 'retake', '--captures', $capDir))
            & $python.Source @capArgs
            if ($LASTEXITCODE -ne 0) { Write-Warning 'Satellite retake did not finish.'; $capOk = $false; break }
        }
    }
}

if ($NoBuild) { return }
if (!$python) { Write-Host 'Python 3 not found. Install it from python.org, then run Build-Atlas-Pack.bat on the export folder.'; return }
$builder = Join-Path $PSScriptRoot 'build_atlas_pack.py'
$buildArgs = $pyArgs + @($builder, $final)
if ($MapId) { $buildArgs += @('--map-id', $MapId) }
if ($MapName) { $buildArgs += @('--map-name', $MapName) }
if ($Tiles) {
    $buildArgs += '--tiles'; Write-Host 'Building the pack with raster tiles (--tiles): this takes longer.'
    switch ($SatSource) {
        'screenshots' { if ($capOk) { $buildArgs += @('--sat-from-captures', $capDir); if ($AcceptSatQa) { $buildArgs += '--accept-sat-qa' } } else { $buildArgs += '--no-sat' } }
        'none' { $buildArgs += '--no-sat' }
        'pbo-private-test' {
            Write-Warning 'PRIVATE TEST ONLY: the satellite layer comes from the map''s own texture files. Do not share or install this pack.'
            $buildArgs += '--sat-pbo-private-test'
        }
    }
    if ($SatSharpen -and $SatSource -ne 'none') { $buildArgs += '--sat-sharpen' }
}
& $python.Source @buildArgs
