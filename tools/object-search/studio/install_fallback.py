from pathlib import Path
import os, re, subprocess, tempfile

ROOT = Path(r"C:\Github Projects\DayZ Map Tile Project")
MISSION = Path("missions/PAStudio.pa_studio/init.c")
STEAM = Path(r"C:\Program Files (x86)\Steam\steamapps\common\DayZ\@PatchAtlas_Studio")
STAMP = "Patch Atlas class fallback v1"


def swap(s, old, new):
    if s.count(old) != 1:
        raise ValueError(f"Expected one occurrence of {old[:75]!r}; file version differs.")
    return s.replace(old, new)


MISSION_HELPERS = r'''
    string PasModelKey(string path)
    {
        path.Replace("\\", "/");
        path.ToLower();
        if (path.IndexOf("/") == 0)
            path = path.Substring(1, path.Length() - 1);
        return path;
    }

    void PasIndexClasses(string root)
    {
        int count = GetGame().ConfigGetChildrenCount(root);
        for (int i = 0; i < count; i++)
        {
            string cls, model;
            GetGame().ConfigGetChildName(root, i, cls);
            string cfg = root + " " + cls;
            if (GetGame().ConfigGetInt(cfg + " scope") != 2)
                continue;
            GetGame().ConfigGetText(cfg + " model", model);
            if (model == "")
                continue;
            string key = PasModelKey(model);
            if (!m_PasModelClasses.Contains(key))
                m_PasModelClasses.Set(key, cls);
        }
    }

    Object PasTryType(string cls, vector pos, int flags)
    {
        if (cls == "")
            return null;
        if (!GetGame().ConfigIsExisting("CfgVehicles " + cls) && !GetGame().ConfigIsExisting("CfgWeapons " + cls) && !GetGame().ConfigIsExisting("CfgMagazines " + cls))
            return null;
        Object obj = GetGame().CreateObjectEx(cls, pos, flags, RF_IGNORE);
        if (obj)
            PasLog("Class fallback: " + m_PasSpawns[m_PasIndex] + " -> " + cls);
        return obj;
    }

    Object PasFallback(string model, vector pos, int flags)
    {
        Object obj = PasTryType(m_PasAlt[m_PasIndex], pos, flags);
        if (obj)
            return obj;
        string key = PasModelKey(model);
        TStringArray parts = new TStringArray;
        key.Split("/", parts);
        if (parts.Count() == 0)
            return null;
        string stem = parts[parts.Count() - 1];
        stem.Replace(".p3d", "");
        obj = PasTryType(stem, pos, flags);
        if (obj)
            return obj;
        if (!m_PasModelClasses)
        {
            m_PasModelClasses = new map<string, string>;
            PasIndexClasses("CfgVehicles");
            PasIndexClasses("CfgWeapons");
            PasIndexClasses("CfgMagazines");
        }
        string matched;
        if (m_PasModelClasses.Find(key, matched) && matched != stem && matched != m_PasAlt[m_PasIndex])
            return PasTryType(matched, pos, flags);
        return null;
    }
'''


def mission(s):
    s = swap(s, "protected ref array<string> m_PasSpawns;", "protected ref array<string> m_PasSpawns;\n\tprotected ref array<string> m_PasAlt;\n\tprotected ref map<string, string> m_PasModelClasses;")
    s = swap(s, "m_PasSpawns = new array<string>;", "m_PasSpawns = new array<string>;\n\t\tm_PasAlt = new array<string>;")
    s = swap(s, "string key = sp;", '''string alt = "";
                int sep = sp.IndexOf("|");
                if (sep > 0)
                {
                    alt = sp.Substring(sep + 1, sp.Length() - sep - 1);
                    sp = sp.Substring(0, sep);
                }
                string key = sp;''')
    s = swap(s, "m_PasSpawns.Insert(sp);", "m_PasSpawns.Insert(sp);\n\t\t\t\tm_PasAlt.Insert(alt);")
    s = swap(s, "\tvoid PasShowObject(string spawn)", MISSION_HELPERS + "\n\tvoid PasShowObject(string spawn)")
    flags = "int flags = ECE_SETUP | ECE_CREATEPHYSICS | ECE_NOLIFETIME | ECE_KEEPHEIGHT | ECE_NOSURFACEALIGN;"
    s = swap(s, "\t\t\t"+flags+"\n","")
    s = swap(s, 'if (spawn.Contains("\\\\") || spawn.Contains("/"))', flags+'\n\t\tstring modelKey = PasModelKey(spawn);\n\t\tif (spawn.Contains("\\\\") || spawn.Contains("/") || (modelKey.Length() >= 4 && modelKey.Substring(modelKey.Length() - 4, 4) == ".p3d"))')
    call = "m_PasObject = GetGame().CreateStaticObjectUsingP3D(spawn, pos, ori, 1.0, true);"
    s = swap(s,call,call+"\n\t\t\tif (!m_PasObject)\n\t\t\t\tm_PasObject = PasFallback(spawn, pos, flags);")
    return swap(s,'status = "failed";','status = "failed";\n\t\t\tstring missing = PasModelKey(m_PasSpawns[m_PasIndex]);\n\t\t\tif (missing.Length() >= 4 && missing.Substring(missing.Length() - 4, 4) == ".p3d")\n\t\t\t\tstatus = "failed_after_class";')


def planner(s):
    s=swap(s,'def capture_history():','''def old_model_failure(r):
    return (r.get("spawn_failed") and r.get("spawn", "").lower().endswith(".p3d")
            and not r.get("classFallbackChecked"))


def capture_history():''')
    s=swap(s,'if record.get("spawn_failed"):', 'if old_model_failure(record):\n                    continue\n                if record.get("spawn_failed"):')
    s=swap(s,'if record.get("recovery") and record.get("spawn"):', 'if record.get("recovery") and record.get("spawn") and not old_model_failure(record):')
    s=swap(s,'plan[key]["imgs"].append(it["img"])','''plan[key]["imgs"].append(it["img"])
        if spawn.lower().endswith(".p3d") and it.get("class"):
            plan[key].setdefault("fallback", it["class"])''')
    return swap(s,'''fh.write(f"{e['id']}|{e['spawn']}\\n")''','''alt = "|" + e["fallback"] if e.get("fallback") else ""
            fh.write(f"{e['id']}|{e['spawn']}{alt}\\n")''')


def gear(s):
    s=swap(s,"from make_capture_list import out_name","from make_capture_list import out_name, old_model_failure")
    s=swap(s,"if r.get(TAG):","if r.get(TAG) and not old_model_failure(r):")
    s=swap(s,'entry["imgs"].append(item["img"])','''entry["imgs"].append(item["img"])
        if spawn.lower().endswith(".p3d") and cls:
            entry.setdefault("fallback", cls)''')
    return swap(s,'''f"{i}|{e['spawn']}\\n"''','''f"{i}|{e['spawn']}" + ("|" + e["fallback"] if e.get("fallback") else "") + "\\n"''')


def capture(s):
    return swap(s,'"spawn_failed": True}', '"spawn_failed": True, "classFallbackChecked": msg["status"] == "failed_after_class"}')


def install(root, studio, preview=False):
    scripts=root/"tools/object-search/studio"
    targets=[(root/"Mods/@PatchAtlas_Studio"/MISSION,mission),(studio/MISSION,mission),
             (scripts/"make_capture_list.py",planner),(scripts/"capture.py",capture)]
    for p in [root/"gear_closeup.py",scripts/"gear_closeup.py"]:
        if p.exists():
            targets.append((p,gear))
    changes=[]
    for p,edit in targets:
        raw=p.read_bytes()
        s=raw.decode("utf-8-sig").replace("\r\n","\n")
        if STAMP in s: continue
        s=edit(s)+"\n"+("// " if edit is mission else "# ")+STAMP+"\n"
        if p.suffix==".py": compile(s,str(p),"exec")
        if b"\r\n" in raw: s=s.replace("\n","\r\n")
        out=s.encode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8")
        changes.append((p,raw,out))
    if preview: return changes
    staged=[]; written=[]
    try:
        for p,old,new in changes:
            with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as f:
                staged.append(Path(f.name));f.write(new)
        for (p,old,new),tmp in zip(changes,staged):
            if p.read_bytes()!=old: raise ValueError(f"Changed during update: {p}")
            os.replace(tmp,p);written.append((p,old))
    except BaseException:
        for p,old in reversed(written): p.write_bytes(old)
        raise
    finally:
        for p in staged: p.unlink(missing_ok=True)
    return changes


if __name__=="__main__":
    if "dayz_x64.exe" in subprocess.check_output(["tasklist","/FI","IMAGENAME eq DayZ_x64.exe"],text=True).lower():
        raise SystemExit("Finish the running batch and close DayZ before installing.")
    print(f"Updated {len(install(ROOT,STEAM))} files.")
