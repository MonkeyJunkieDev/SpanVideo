using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using Microsoft.Win32.SafeHandles;

public static class MLHid
{
    [StructLayout(LayoutKind.Sequential)]
    struct SP_DID
    {
        public int cbSize;
        public Guid g;
        public int flags;
        public IntPtr r;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct CAPS
    {
        public ushort Usage, UsagePage, In, Out, Feature;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 27)]
        public ushort[] rest;
    }

    [DllImport("hid.dll")]
    static extern void HidD_GetHidGuid(out Guid g);

    [DllImport("hid.dll")]
    static extern bool HidD_GetPreparsedData(SafeFileHandle h, out IntPtr p);

    [DllImport("hid.dll")]
    static extern bool HidD_FreePreparsedData(IntPtr p);

    [DllImport("hid.dll")]
    static extern int HidP_GetCaps(IntPtr p, out CAPS c);

    [DllImport("hid.dll")]
    static extern bool HidD_SetFeature(SafeFileHandle h, byte[] b, int n);

    [DllImport("hid.dll")]
    static extern bool HidD_GetFeature(SafeFileHandle h, byte[] b, int n);

    [DllImport("setupapi.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr SetupDiGetClassDevsW(ref Guid g, IntPtr e, IntPtr w, int f);

    [DllImport("setupapi.dll")]
    static extern bool SetupDiEnumDeviceInterfaces(IntPtr s, IntPtr d, ref Guid g, int i, ref SP_DID did);

    [DllImport("setupapi.dll", CharSet = CharSet.Unicode)]
    static extern bool SetupDiGetDeviceInterfaceDetailW(IntPtr s, ref SP_DID did, IntPtr buf, int size, out int need, IntPtr dd);

    [DllImport("setupapi.dll")]
    static extern bool SetupDiDestroyDeviceInfoList(IntPtr s);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle CreateFileW(string p, uint a, uint s, IntPtr sa, uint c, uint f, IntPtr t);

    public static string FindHidPath(string match)
    {
        Guid g;
        HidD_GetHidGuid(out g);
        IntPtr set = SetupDiGetClassDevsW(ref g, IntPtr.Zero, IntPtr.Zero, 0x12);
        string want = match.ToLowerInvariant();
        try
        {
            for (int i = 0; ; i++)
            {
                SP_DID d = new SP_DID();
                d.cbSize = Marshal.SizeOf(d);
                if (!SetupDiEnumDeviceInterfaces(set, IntPtr.Zero, ref g, i, ref d))
                    return null;
                int need;
                SetupDiGetDeviceInterfaceDetailW(set, ref d, IntPtr.Zero, 0, out need, IntPtr.Zero);
                IntPtr buf = Marshal.AllocHGlobal(need);
                Marshal.WriteInt32(buf, IntPtr.Size == 8 ? 8 : 6);
                try
                {
                    if (SetupDiGetDeviceInterfaceDetailW(set, ref d, buf, need, out need, IntPtr.Zero))
                    {
                        string p = Marshal.PtrToStringUni(buf + 4);
                        if (p != null && p.ToLowerInvariant().Contains(want))
                            return p;
                    }
                }
                finally
                {
                    Marshal.FreeHGlobal(buf);
                }
            }
        }
        finally
        {
            SetupDiDestroyDeviceInfoList(set);
        }
    }

    public static SafeFileHandle Open(out int featureLen)
    {
        featureLen = 0;
        string p = FindHidPath("vid_0db0&pid_0076");
        if (p == null)
            throw new Exception("lighting controller not found");
        SafeFileHandle h = CreateFileW(p, 0xC0000000, 3, IntPtr.Zero, 3, 0, IntPtr.Zero);
        if (h.IsInvalid)
            throw new Exception("cannot open lighting controller: " + Marshal.GetLastWin32Error());
        IntPtr pp;
        if (!HidD_GetPreparsedData(h, out pp))
        {
            h.Dispose();
            throw new Exception("HidD_GetPreparsedData failed");
        }
        try
        {
            CAPS c;
            HidP_GetCaps(pp, out c);
            featureLen = c.Feature;
        }
        finally
        {
            HidD_FreePreparsedData(pp);
        }
        return h;
    }

    public static byte[] Get(SafeFileHandle h, byte id, int n)
    {
        byte[] b = new byte[n];
        b[0] = id;
        if (!HidD_GetFeature(h, b, n))
            throw new Exception("read failed");
        return b;
    }

    public static void Set(SafeFileHandle h, byte[] b)
    {
        if (!HidD_SetFeature(h, b, b.Length))
            throw new Exception("write failed " + Marshal.GetLastWin32Error());
    }
}

public static class Kick75Hid
{
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern SafeFileHandle CreateFileW(string n, uint a, uint s, IntPtr sa, uint c, uint f, IntPtr t);

    public static string FindPath()
    {
        return MLHid.FindHidPath("vid_19f5&pid_1026&mi_03");
    }

    public static FileStream Open(string path)
    {
        var h = CreateFileW(path, 0xC0000000, 3, IntPtr.Zero, 3, 0, IntPtr.Zero);
        if (h.IsInvalid)
            throw new IOException("open failed, error " + Marshal.GetLastWin32Error());
        return new FileStream(h, FileAccess.ReadWrite, 65, false);
    }

    public static byte[] Xfer(FileStream fs, byte[] pkt, byte expectCmd, int ms)
    {
        var buf = new byte[65];
        Array.Copy(pkt, 0, buf, 1, 64);
        fs.Write(buf, 0, 65);
        fs.Flush();
        var end = DateTime.UtcNow.AddMilliseconds(ms);
        while (DateTime.UtcNow < end)
        {
            var r = new byte[65];
            var t = Task.Run(() => fs.Read(r, 0, 65));
            var rem = end - DateTime.UtcNow;
            if (rem <= TimeSpan.Zero || !t.Wait(rem))
                return null;
            if (r[1] == 0xAA && r[2] == expectCmd)
            {
                var o = new byte[64];
                Array.Copy(r, 1, o, 0, 64);
                return o;
            }
        }
        return null;
    }
}
