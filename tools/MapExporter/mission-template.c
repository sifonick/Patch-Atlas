// Patch Atlas Map Exporter | in-game world sampler for ANY DayZ terrain
// ----------------------------------------------------------------------
// The launcher (Export-Map.ps1) copies this file into a temporary server
// mission as init.c and replaces the __TOKENS__. It runs on a local DayZ
// Dedicated Server (or DayZDiag) with the map's mod loaded, so it works for
// every terrain the game itself can load: official or community made.
//
// It writes four passes into $profile:PatchAtlasExport\<world>\ :
//   meta.txt           world name, size, settings, place names from CfgWorlds
//   height_cm.asc      terrain height grid (integer centimetres, row 0 = north)
//   objects.txt        every static map object: class, model, position,
//                      orientation and model bounds (one per line)
//   surface_coarse.txt ground surface over the whole map (run-length rows)
//   surface_fine.txt   1 m surface blocks wherever roads, paths or other
//                      laid surfaces were found
// Each pass writes <pass>.done.txt when complete. Rerunning skips finished
// passes, so a stopped export picks up from the pass it was on.
//
// No economy (Hive/CE) is started, so there is no loot, no zombies and no
// animals in the object list: only what the map maker placed.

const int PA_HEIGHT_SPACING_M  = __HEIGHT_SPACING__;   // terrain grid spacing
const int PA_COARSE_SPACING_M  = __COARSE_SPACING__;   // surface scan spacing
const int PA_FINE_SPACING_M    = 1;                    // road detail spacing
const int PA_BLOCK_M           = 32;                   // surface block size
const int PA_OBJECT_CELL_M     = 50;                   // object scan cell
const string PA_ONLY_WORLD     = "__WORLD__";          // "" = whatever world loads

string g_PaDir;
string g_PaWorld;
int    g_PaWorldSize;
int    g_PaPass;          // 0 heights, 1 objects, 2 surfaces, 3 finished
int    g_PaRow;
int    g_PaRows;
string g_PaOut;
ref map<string, int> g_PaSurfIds;
ref array<string>    g_PaSurfNames;
ref array<int>       g_PaPrevHot;
ref array<int>       g_PaCurHot;
int g_PaObjCount;
bool g_PaStarted;     // current pass has opened its output file

// ---------------------------------------------------------------- helpers

int PaCm(float metres)
{
    return Math.Round(metres * 100.0);
}

int PaCenti(float value)
{
    return Math.Round(value * 100.0);
}

string PaClean(string s)
{
    // keep one record per line, with | as the field separator
    s.Replace("|", "/");
    s.Replace("\n", " ");
    s.Replace("\r", " ");
    s.Replace("\\", "/");
    return s;
}

void PaLog(string msg)
{
    Print("[Patch Atlas Export] " + msg);
    FileHandle f = OpenFile(g_PaDir + "\\progress.txt", FileMode.APPEND);
    if (f != 0)
    {
        FPrintln(f, msg);
        CloseFile(f);
    }
}

bool PaPassDone(string name)
{
    return FileExist(g_PaDir + "\\" + name + ".done.txt");
}

void PaMarkDone(string name, string summary)
{
    FileHandle f = OpenFile(g_PaDir + "\\" + name + ".done.txt", FileMode.WRITE);
    if (f != 0)
    {
        FPrintln(f, summary);
        CloseFile(f);
    }
    PaLog(name + " finished: " + summary);
}

void PaNext(int delayMs)
{
    GetGame().GetCallQueue(CALL_CATEGORY_SYSTEM).CallLater(PaStep, delayMs, false);
}

// ---------------------------------------------------------------- meta

void PaWriteMeta()
{
    FileHandle f = OpenFile(g_PaDir + "\\meta.txt", FileMode.WRITE);
    if (f == 0)
        return;
    FPrintln(f, "format|PatchAtlasMapExport|2");
    FPrintln(f, "world|" + g_PaWorld);
    FPrintln(f, "worldSize|" + g_PaWorldSize.ToString());
    FPrintln(f, "heightSpacing|" + PA_HEIGHT_SPACING_M.ToString());
    FPrintln(f, "coarseSpacing|" + PA_COARSE_SPACING_M.ToString());
    FPrintln(f, "fineSpacing|" + PA_FINE_SPACING_M.ToString());
    FPrintln(f, "blockSize|" + PA_BLOCK_M.ToString());

    string worldPath = "CfgWorlds " + g_PaWorld;
    string desc;
    if (GetGame().ConfigGetText(worldPath + " description", desc))
        FPrintln(f, "description|" + PaClean(desc));

    // Place names: CfgWorlds <world> Names <entry> { name, position[], type }
    string namesPath = worldPath + " Names";
    int count = GetGame().ConfigGetChildrenCount(namesPath);
    for (int i = 0; i < count; i++)
    {
        string entry;
        if (!GetGame().ConfigGetChildName(namesPath, i, entry))
            continue;
        string p = namesPath + " " + entry;
        string name;
        string type;
        GetGame().ConfigGetText(p + " name", name);
        GetGame().ConfigGetText(p + " type", type);
        TFloatArray pos = new TFloatArray;
        GetGame().ConfigGetFloatArray(p + " position", pos);
        if (pos.Count() < 2)
            continue;
        FPrintln(f, "place|" + PaClean(entry) + "|" + PaClean(name) + "|" + PaClean(type) + "|" + PaCm(pos[0]).ToString() + "|" + PaCm(pos[1]).ToString());
    }
    CloseFile(f);
}

// ---------------------------------------------------------------- pass 0: heights

int g_PaHWidth;
float g_PaHCell;

void PaHeightsStart()
{
    g_PaHWidth = Math.Ceil(g_PaWorldSize * 1.0 / PA_HEIGHT_SPACING_M);
    g_PaHCell = g_PaWorldSize * 1.0 / g_PaHWidth;
    g_PaRow = 0;
    g_PaRows = g_PaHWidth;
    g_PaOut = g_PaDir + "\\height_cm.asc";
    FileHandle f = OpenFile(g_PaOut, FileMode.WRITE);
    FPrintln(f, "ncols " + g_PaHWidth.ToString());
    FPrintln(f, "nrows " + g_PaHWidth.ToString());
    FPrintln(f, "xllcorner 0");
    FPrintln(f, "yllcorner 0");
    FPrintln(f, "cellsize " + g_PaHCell.ToString(false));
    FPrintln(f, "NODATA_value -999999");
    CloseFile(f);
    PaLog("Heights: " + g_PaHWidth.ToString() + " x " + g_PaHWidth.ToString() + " samples");
}

void PaHeightsStep()
{
    FileHandle f = OpenFile(g_PaOut, FileMode.APPEND);
    if (f == 0)
    {
        PaLog("Could not append to " + g_PaOut);
        return;
    }
    for (int batch = 0; batch < 16 && g_PaRow < g_PaRows; batch++)
    {
        float z = (g_PaHWidth - g_PaRow - 0.5) * g_PaHCell;
        string chunk = "";
        for (int col = 0; col < g_PaHWidth; col++)
        {
            float x = (col + 0.5) * g_PaHCell;
            chunk += PaCm(GetGame().SurfaceY(x, z)).ToString();
            if (col + 1 < g_PaHWidth)
                chunk += " ";
            if ((col + 1) % 128 == 0 && col + 1 < g_PaHWidth)
            {
                FPrint(f, chunk);
                chunk = "";
            }
        }
        FPrintln(f, chunk);
        g_PaRow++;
    }
    CloseFile(f);
    if (g_PaRow % 256 == 0)
        PaLog("Heights rows " + g_PaRow.ToString() + "/" + g_PaRows.ToString());
}

// ---------------------------------------------------------------- pass 1: objects

int g_PaCells;

bool PaSkipObject(Object obj)
{
    if (!obj)
        return true;
    // Only what the map maker placed: skip players, AI, items and vehicles.
    if (obj.IsInherited(Man) || obj.IsInherited(DayZCreature) || obj.IsInherited(ItemBase) || obj.IsInherited(Transport))
        return true;
    return false;
}

void PaObjectsStart()
{
    g_PaCells = Math.Ceil(g_PaWorldSize * 1.0 / PA_OBJECT_CELL_M);
    // Objects placed a little outside the nominal square are still map content.
    g_PaRow = -1;
    g_PaRows = g_PaCells + 1;
    g_PaObjCount = 0;
    g_PaOut = g_PaDir + "\\objects.txt";
    FileHandle f = OpenFile(g_PaOut, FileMode.WRITE);
    FPrintln(f, "#kind|class|model|x_cm|y_cm|z_cm|yaw_c|pitch_c|roll_c|minX_c|minY_c|minZ_c|maxX_c|maxY_c|maxZ_c|flags");
    CloseFile(f);
    PaLog("Objects: scanning " + g_PaCells.ToString() + " x " + g_PaCells.ToString() + " cells");
}

string PaObjectFlags(Object obj)
{
    string flags = "";
    if (obj.IsTree())      flags += "T";
    if (obj.IsBush())      flags += "B";
    if (obj.IsBuilding())  flags += "H";
    if (obj.IsInherited(House)) flags += "h";
    if (obj.IsInherited(EntityAI)) flags += "E";
    return flags;
}

void PaObjectsStep()
{
    FileHandle f = OpenFile(g_PaOut, FileMode.APPEND);
    if (f == 0)
    {
        PaLog("Could not append to " + g_PaOut);
        return;
    }
    array<Object> objects = new array<Object>;
    array<CargoBase> proxies = new array<CargoBase>;
    float radius = PA_OBJECT_CELL_M * 0.7072 + 1.0;
    for (int batch = 0; batch < 2 && g_PaRow < g_PaRows; batch++)
    {
        // row -1 and col -1 / g_PaCells catch objects just outside the square
        float z0 = g_PaRow * PA_OBJECT_CELL_M;
        for (int col = -1; col <= g_PaCells; col++)
        {
            float x0 = col * PA_OBJECT_CELL_M;
            float cx = x0 + PA_OBJECT_CELL_M * 0.5;
            float cz = z0 + PA_OBJECT_CELL_M * 0.5;
            vector centre = Vector(cx, GetGame().SurfaceY(Math.Clamp(cx, 0, g_PaWorldSize), Math.Clamp(cz, 0, g_PaWorldSize)), cz);
            objects.Clear();
            proxies.Clear();
            GetGame().GetObjectsAtPosition(centre, radius, objects, proxies);
            for (int i = 0; i < objects.Count(); i++)
            {
                Object obj = objects[i];
                if (PaSkipObject(obj))
                    continue;
                vector pos = obj.GetPosition();
                // Each object belongs to exactly one cell: the one holding its origin.
                if (pos[0] < x0 || pos[0] >= x0 + PA_OBJECT_CELL_M || pos[2] < z0 || pos[2] >= z0 + PA_OBJECT_CELL_M)
                    continue;
                string model = obj.GetShapeName();
                if (model == "")
                    model = obj.GetDebugNameNative();
                vector ori = obj.GetOrientation();
                vector mm[2];
                if (obj.ClippingInfo(mm) <= 0)
                    obj.GetCollisionBox(mm);
                string kind = "O";
                string line = kind + "|" + PaClean(obj.GetType()) + "|" + PaClean(model);
                line += "|" + PaCm(pos[0]).ToString() + "|" + PaCm(pos[1]).ToString() + "|" + PaCm(pos[2]).ToString();
                line += "|" + PaCenti(ori[0]).ToString() + "|" + PaCenti(ori[1]).ToString() + "|" + PaCenti(ori[2]).ToString();
                line += "|" + PaCm(mm[0][0]).ToString() + "|" + PaCm(mm[0][1]).ToString() + "|" + PaCm(mm[0][2]).ToString();
                line += "|" + PaCm(mm[1][0]).ToString() + "|" + PaCm(mm[1][1]).ToString() + "|" + PaCm(mm[1][2]).ToString();
                line += "|" + PaObjectFlags(obj);
                FPrintln(f, line);
                g_PaObjCount++;
            }
        }
        g_PaRow++;
    }
    CloseFile(f);
    if (g_PaRow % 16 == 0)
        PaLog("Objects rows " + g_PaRow.ToString() + "/" + g_PaRows.ToString() + ", " + g_PaObjCount.ToString() + " objects");
}

// ---------------------------------------------------------------- pass 2: surfaces

int g_PaBlocks;

int PaSurfId(string name)
{
    int id;
    if (g_PaSurfIds.Find(name, id))
        return id;
    id = g_PaSurfNames.Count();
    g_PaSurfNames.Insert(name);
    g_PaSurfIds.Set(name, id);
    return id;
}

// Surface code for one point:
//   "W:sea"        open sea
//   "T:<surface>"  bare terrain surface (grass, dirt, sand ...)
//   "R:<surface>"  something laid on the terrain: road, path, bridge deck,
//                  pavement, building floor. Road and footpath surfaces show
//                  up here; the desktop tool decides which names are which.
int PaSample(float x, float z)
{
    if (GetGame().SurfaceIsSea(x, z))
        return PaSurfId("W:sea");
    string ground;
    GetGame().SurfaceGetType(x, z, ground);
    float terrainY = GetGame().SurfaceY(x, z);
    float roadY = GetGame().SurfaceRoadY(x, z);
    string top;
    GetGame().SurfaceGetType3D(x, Math.Max(roadY, terrainY) + 0.25, z, top);
    ground.ToLower();
    top.ToLower();
    if (top != "" && top != ground)
        return PaSurfId("R:" + top);
    if (GetGame().SurfaceIsPond(x, z))
        return PaSurfId("W:pond");
    return PaSurfId("T:" + ground);
}

bool PaIsLaid(int id)
{
    return g_PaSurfNames[id].IndexOf("R:") == 0;
}

void PaSurfacesStart()
{
    g_PaSurfIds = new map<string, int>;
    g_PaSurfNames = new array<string>;
    g_PaPrevHot = new array<int>;
    g_PaCurHot = new array<int>;
    g_PaBlocks = Math.Ceil(g_PaWorldSize * 1.0 / PA_BLOCK_M);
    g_PaRow = 0;
    g_PaRows = g_PaBlocks;
    FileHandle c = OpenFile(g_PaDir + "\\surface_coarse.txt", FileMode.WRITE);
    FPrintln(c, "#coarse spacing " + PA_COARSE_SPACING_M.ToString() + " m, rows north to south, runs id*count");
    CloseFile(c);
    FileHandle fi = OpenFile(g_PaDir + "\\surface_fine.txt", FileMode.WRITE);
    FPrintln(fi, "#blocks of " + PA_BLOCK_M.ToString() + " m at " + PA_FINE_SPACING_M.ToString() + " m. B|col|row then rows north to south, runs id*count");
    CloseFile(fi);
    PaLog("Surfaces: " + g_PaBlocks.ToString() + " block rows");
}

string PaRle(array<int> ids)
{
    string s = "";
    int n = ids.Count();
    int i = 0;
    while (i < n)
    {
        int j = i + 1;
        while (j < n && ids[j] == ids[i])
            j++;
        if (s != "")
            s += " ";
        s += ids[i].ToString() + "*" + (j - i).ToString();
        i = j;
    }
    return s;
}

void PaWriteFineBlock(FileHandle fi, int bc, int br)
{
    // br counts from the north edge
    int per = PA_BLOCK_M / PA_FINE_SPACING_M;
    float bx = bc * PA_BLOCK_M;
    float bzTop = g_PaWorldSize - br * PA_BLOCK_M;
    FPrintln(fi, "B|" + bc.ToString() + "|" + br.ToString());
    array<int> ids = new array<int>;
    for (int r = 0; r < per; r++)
    {
        ids.Clear();
        float z = bzTop - (r + 0.5) * PA_FINE_SPACING_M;
        for (int c = 0; c < per; c++)
            ids.Insert(PaSample(bx + (c + 0.5) * PA_FINE_SPACING_M, z));
        FPrintln(fi, PaRle(ids));
    }
}

void PaSurfacesStep()
{
    // One block row per step: sample it coarsely, write those rows, then
    // resample at 1 m every block with laid surfaces in it or beside it
    // (including the row above, which is finished now that its neighbour is known).
    FileHandle c = OpenFile(g_PaDir + "\\surface_coarse.txt", FileMode.APPEND);
    FileHandle fi = OpenFile(g_PaDir + "\\surface_fine.txt", FileMode.APPEND);
    if (c == 0 || fi == 0)
    {
        PaLog("Could not append to the surface files");
        return;
    }

    int perBlock = PA_BLOCK_M / PA_COARSE_SPACING_M;
    int cols = g_PaBlocks * perBlock;
    array<int> hot = new array<int>;
    for (int k = 0; k < g_PaBlocks; k++)
        hot.Insert(0);

    if (g_PaRow < g_PaRows)
    {
        array<int> ids = new array<int>;
        for (int r = 0; r < perBlock; r++)
        {
            ids.Clear();
            float z = g_PaWorldSize - (g_PaRow * perBlock + r + 0.5) * PA_COARSE_SPACING_M;
            for (int col = 0; col < cols; col++)
            {
                float x = (col + 0.5) * PA_COARSE_SPACING_M;
                int id = PaSample(x, z);
                ids.Insert(id);
                if (PaIsLaid(id))
                    hot[col / perBlock] = 1;
            }
            FPrintln(c, PaRle(ids));
        }
    }

    // finish the previous block row: hot if itself, a horizontal neighbour,
    // or a vertical neighbour (row above or this row) had laid surfaces
    if (g_PaRow > 0)
    {
        for (int bc = 0; bc < g_PaBlocks; bc++)
        {
            bool need = false;
            for (int d = -1; d <= 1 && !need; d++)
            {
                int n = bc + d;
                if (n < 0 || n >= g_PaBlocks)
                    continue;
                if (g_PaCurHot[n] == 1 || hot[n] == 1 || (g_PaPrevHot.Count() > 0 && g_PaPrevHot[n] == 1))
                    need = true;
            }
            if (need)
                PaWriteFineBlock(fi, bc, g_PaRow - 1);
        }
    }

    g_PaPrevHot = g_PaCurHot;
    g_PaCurHot = hot;
    CloseFile(c);
    CloseFile(fi);

    if (g_PaRow % 16 == 0)
        PaLog("Surface block rows " + g_PaRow.ToString() + "/" + g_PaRows.ToString() + ", " + g_PaSurfNames.Count().ToString() + " surface kinds");
    g_PaRow++;
}

void PaFinishSurfaces()
{
    FileHandle names = OpenFile(g_PaDir + "\\surface_names.txt", FileMode.WRITE);
    for (int i = 0; i < g_PaSurfNames.Count(); i++)
        FPrintln(names, i.ToString() + "|" + g_PaSurfNames[i]);
    CloseFile(names);
    PaMarkDone("surfaces", "kinds " + g_PaSurfNames.Count().ToString());
}

// ---------------------------------------------------------------- driver

void PaAdvance(int pass)
{
    g_PaPass = pass;
    g_PaStarted = false;
}

void PaStep()
{
    if (g_PaPass == 0)
    {
        if (!g_PaStarted)
        {
            if (PaPassDone("height_cm")) { PaAdvance(1); PaNext(10); return; }
            PaHeightsStart();
            g_PaStarted = true;
        }
        PaHeightsStep();
        if (g_PaRow >= g_PaRows) { PaMarkDone("height_cm", "rows " + g_PaRows.ToString()); PaAdvance(1); }
        PaNext(20);
        return;
    }
    if (g_PaPass == 1)
    {
        if (!g_PaStarted)
        {
            if (PaPassDone("objects")) { PaAdvance(2); PaNext(10); return; }
            PaObjectsStart();
            g_PaStarted = true;
        }
        PaObjectsStep();
        if (g_PaRow >= g_PaRows) { PaMarkDone("objects", "objects " + g_PaObjCount.ToString()); PaAdvance(2); }
        PaNext(20);
        return;
    }
    if (g_PaPass == 2)
    {
        if (!g_PaStarted)
        {
            if (PaPassDone("surfaces")) { PaAdvance(3); PaNext(10); return; }
            PaSurfacesStart();
            g_PaStarted = true;
        }
        PaSurfacesStep();
        if (g_PaRow > g_PaRows) { PaFinishSurfaces(); PaAdvance(3); }
        PaNext(20);
        return;
    }
    PaMarkDone("export", "world " + g_PaWorld + " size " + g_PaWorldSize.ToString());
}

void PaStart()
{
    if (!GetGame().IsServer())
        return;
    GetGame().GetWorldName(g_PaWorld);
    g_PaWorld.ToLower();
    string only = PA_ONLY_WORLD;
    only.ToLower();
    if (only != "" && only != "__" + "world__" && only != g_PaWorld)
    {
        Print("[Patch Atlas Export] Loaded world " + g_PaWorld + " but the export was set up for " + only + ". Check the -World name.");
        return;
    }
    g_PaWorldSize = GetGame().GetWorld().GetWorldSize();
    if (g_PaWorldSize <= 0)
    {
        Print("[Patch Atlas Export] World size unavailable.");
        return;
    }
    MakeDirectory("$profile:PatchAtlasExport");
    g_PaDir = "$profile:PatchAtlasExport\\" + g_PaWorld;
    MakeDirectory(g_PaDir);
    if (PaPassDone("export"))
    {
        PaLog("Export already complete. Move the folder aside to export again.");
        return;
    }
    PaWriteMeta();
    PaLog("Starting export of " + g_PaWorld + " (" + g_PaWorldSize.ToString() + " m)");
    PaAdvance(0);
    PaNext(10);
}

void main()
{
    // Wait for the terrain and its objects to stream in before sampling.
    GetGame().GetCallQueue(CALL_CATEGORY_SYSTEM).CallLater(PaStart, 5000, false);
}

Mission CreateCustomMission(string path)
{
    return new MissionServer();
}
