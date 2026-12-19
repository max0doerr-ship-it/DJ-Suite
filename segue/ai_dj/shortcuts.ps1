# Makes the Segue shortcuts on the desktop and in the Start menu. Run by "Start Segue.bat".
# They start pythonw directly (no console window) with the Segue icon and carry Segue's
# AppUserModelID, the same one the panel gives itself, so Windows shows the panel under the
# Segue icon and "Pin to taskbar" pins a shortcut that opens Segue.
param([Parameter(Mandatory = $true)][string]$Python, [Parameter(Mandatory = $true)][string]$App)
$ErrorActionPreference = 'Stop'

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;

namespace SegueSetup {
    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    class CShellLink { }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
    interface IShellLinkW {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int max, IntPtr fd, uint flags);
        void GetIDList(out IntPtr pidl);
        void SetIDList(IntPtr pidl);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder name, int max);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string name);
        void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder dir, int max);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string dir);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder args, int max);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string args);
        void GetHotkey(out short key);
        void SetHotkey(short key);
        void GetShowCmd(out int cmd);
        void SetShowCmd(int cmd);
        void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path, int max, out int index);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string path, int index);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string path, uint reserved);
        void Resolve(IntPtr hwnd, uint flags);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string file);
    }

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct PropertyKey { public Guid fmtid; public uint pid; }

    [StructLayout(LayoutKind.Explicit)]
    struct PropVariant {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr value;
        [FieldOffset(16)] public IntPtr padding;
    }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")]
    interface IPropertyStore {
        void GetCount(out uint count);
        void GetAt(uint index, out PropertyKey key);
        void GetValue(ref PropertyKey key, out PropVariant value);
        void SetValue(ref PropertyKey key, ref PropVariant value);
        void Commit();
    }

    public static class Shortcut {
        public static void Save(string lnk, string target, string args, string dir, string icon, string appId) {
            IShellLinkW link = (IShellLinkW)new CShellLink();
            link.SetPath(target);
            link.SetArguments(args);
            link.SetWorkingDirectory(dir);
            link.SetIconLocation(icon, 0);
            link.SetDescription("Segue: track suggestions for Serato");
            PropertyKey key = new PropertyKey();
            key.fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3");  // PKEY_AppUserModel_ID
            key.pid = 5;
            PropVariant value = new PropVariant();
            value.vt = 31;  // VT_LPWSTR
            value.value = Marshal.StringToCoTaskMemUni(appId);
            try {
                IPropertyStore store = (IPropertyStore)link;
                store.SetValue(ref key, ref value);
                store.Commit();
            } finally {
                Marshal.FreeCoTaskMem(value.value);
            }
            ((IPersistFile)link).Save(lnk, true);
        }
    }
}
'@

$app = (Resolve-Path $App).Path.TrimEnd('\')
$icon = Join-Path $app 'ai_dj\icon.ico'
$menu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Segue.lnk'
$desk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Segue.lnk'
foreach ($lnk in @($menu, $desk)) {
    try {
        [SegueSetup.Shortcut]::Save($lnk, $Python, '-m ai_dj', $app, $icon, 'Segue.Panel')
    } catch {
        Write-Host (' Could not make the shortcut ' + $lnk + ': ' + $_.Exception.Message)
    }
}
