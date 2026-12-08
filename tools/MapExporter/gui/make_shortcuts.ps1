<#
Adds "Patch Atlas Map Exporter" shortcuts to the Desktop and the Start menu, with the app's
own icon and its AppUserModelID (PatchAtlas.MapExporter). The ID makes Windows treat the
window as its own app: its own taskbar button and pin, not grouped with Python or DZE Sync.
Run by the app's "Add shortcuts" button.
#>
param(
    [Parameter(Mandatory = $true)][string]$Target,      # pythonw.exe
    [Parameter(Mandatory = $true)][string]$Script,      # map_exporter_gui.py
    [Parameter(Mandatory = $true)][string]$Icon,
    [Parameter(Mandatory = $true)][string]$WorkDir,
    [string]$AppId = 'PatchAtlas.MapExporter',
    [string]$Name = 'Patch Atlas Map Exporter'
)
$ErrorActionPreference = 'Stop'

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class PaShortcut {
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")] class CShellLink {}
    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
    interface IShellLinkW {
        void GetPath(IntPtr a, int b, IntPtr c, int d); void GetIDList(out IntPtr p); void SetIDList(IntPtr p);
        void GetDescription(IntPtr a, int b); void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string s);
        void GetWorkingDirectory(IntPtr a, int b); void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string s);
        void GetArguments(IntPtr a, int b); void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string s);
        void GetHotkey(out short h); void SetHotkey(short h); void GetShowCmd(out int c); void SetShowCmd(int c);
        void GetIconLocation(IntPtr a, int b, out int c); void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string s, int i);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string s, int r); void Resolve(IntPtr h, int f);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string s);
    }
    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
    interface IPropertyStore {
        void GetCount(out uint c); void GetAt(uint i, out PropertyKey k); void GetValue(ref PropertyKey k, out PropVariant v);
        void SetValue(ref PropertyKey k, ref PropVariant v); void Commit();
    }
    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("0000010b-0000-0000-C000-000000000046")]
    interface IPersistFile {
        void GetClassID(out Guid g); [PreserveSig] int IsDirty();
        void Load([MarshalAs(UnmanagedType.LPWStr)] string f, int m);
        void Save([MarshalAs(UnmanagedType.LPWStr)] string f, bool remember);
        void SaveCompleted([MarshalAs(UnmanagedType.LPWStr)] string f); void GetCurFile(out IntPtr f);
    }
    [StructLayout(LayoutKind.Sequential, Pack = 4)] public struct PropertyKey { public Guid fmtid; public uint pid; }
    [StructLayout(LayoutKind.Explicit)] public struct PropVariant {
        [FieldOffset(0)] public ushort vt; [FieldOffset(8)] public IntPtr p; [FieldOffset(16)] public IntPtr pad;
    }
    public static void Make(string lnk, string target, string args, string workDir, string icon, string desc, string appId) {
        var link = (IShellLinkW)new CShellLink();
        link.SetPath(target); link.SetArguments(args); link.SetWorkingDirectory(workDir);
        link.SetIconLocation(icon, 0); link.SetDescription(desc);
        var store = (IPropertyStore)link;
        var key = new PropertyKey { fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), pid = 5 };
        var pv = new PropVariant { vt = 31, p = Marshal.StringToCoTaskMemUni(appId) };   // VT_LPWSTR
        try { store.SetValue(ref key, ref pv); store.Commit(); } finally { Marshal.FreeCoTaskMem(pv.p); }
        ((IPersistFile)link).Save(lnk, true);
    }
}
'@

$made = @()
$places = @(
    [Environment]::GetFolderPath('Desktop'),
    (Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs')
)
foreach ($dir in $places) {
    if (!$dir -or !(Test-Path -LiteralPath $dir)) { continue }
    $lnk = Join-Path $dir "$Name.lnk"
    [PaShortcut]::Make($lnk, $Target, "`"$Script`"", $WorkDir, $Icon, 'Turn any DayZ map into a Patch Atlas map pack', $AppId)
    $made += $lnk
}
$made
