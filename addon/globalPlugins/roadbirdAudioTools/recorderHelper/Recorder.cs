// Copyright (C) 2026 Mohamed Yousef. Licensed under the GNU General Public License, version 2 or later. See the LICENSE file.
// Roadbird Audio Tools - sound recorder helper.
//
// This file is compiled at run time by Recorder.ps1 (Windows PowerShell, C# 5) and runs in its
// own process, so a problem here can never affect NVDA. It captures up to three kinds of sound:
//   * the sound of one program (and its child processes), or of everything except NVDA,
//     using the Windows "process loopback" capture (Windows 10 build 20348 or Windows 11),
//   * the sound of NVDA itself (NVDA and its speech synthesizer process),
//   * a microphone,
// mixes them (and/or keeps them as separate tracks) and writes 16 bit 44.1 kHz stereo WAV files.
// Recorder.ps1 then converts the WAV files to MP3 with the encoder that comes with Windows.
//
// Keep this file compatible with C# 5: no string interpolation, no "?.", no "nameof".

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace RBRec
{
    // ------------------------------------------------------------------ COM interop

    [ComImport, ComVisible(true), Guid("72A22D78-CDE4-431D-B8CC-843A71199B6D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IActivateAudioInterfaceAsyncOperation
    {
        [PreserveSig]
        int GetActivateResult(out int activateResult, [MarshalAs(UnmanagedType.IUnknown)] out object activatedInterface);
    }

    [ComImport, ComVisible(true), Guid("41D949AB-9862-444A-80F6-C261334DA5EB"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IActivateAudioInterfaceCompletionHandler
    {
        [PreserveSig]
        int ActivateCompleted(IActivateAudioInterfaceAsyncOperation activateOperation);
    }

    [ComImport, ComVisible(true), Guid("94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IAgileObject
    {
    }

    [ComImport, ComVisible(true), Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IAudioClient
    {
        [PreserveSig] int Initialize(int shareMode, int streamFlags, long hnsBufferDuration, long hnsPeriodicity, IntPtr pFormat, IntPtr audioSessionGuid);
        [PreserveSig] int GetBufferSize(out uint bufferFrameCount);
        [PreserveSig] int GetStreamLatency(out long hnsLatency);
        [PreserveSig] int GetCurrentPadding(out uint numPaddingFrames);
        [PreserveSig] int IsFormatSupported(int shareMode, IntPtr pFormat, out IntPtr closestMatch);
        [PreserveSig] int GetMixFormat(out IntPtr deviceFormat);
        [PreserveSig] int GetDevicePeriod(out long hnsDefaultDevicePeriod, out long hnsMinimumDevicePeriod);
        [PreserveSig] int Start();
        [PreserveSig] int Stop();
        [PreserveSig] int Reset();
        [PreserveSig] int SetEventHandle(IntPtr eventHandle);
        [PreserveSig] int GetService([MarshalAs(UnmanagedType.LPStruct)] Guid interfaceId, [MarshalAs(UnmanagedType.IUnknown)] out object service);
    }

    [ComImport, ComVisible(true), Guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IAudioCaptureClient
    {
        [PreserveSig] int GetBuffer(out IntPtr data, out int numFramesToRead, out int flags, out long devicePosition, out long qpcPosition);
        [PreserveSig] int ReleaseBuffer(int numFramesRead);
        [PreserveSig] int GetNextPacketSize(out int numFramesInNextPacket);
    }

    [ComImport, ComVisible(true), Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IMMDevice
    {
        [PreserveSig] int Activate([MarshalAs(UnmanagedType.LPStruct)] Guid iid, int clsCtx, IntPtr activationParams, [MarshalAs(UnmanagedType.IUnknown)] out object iface);
    }

    [ComImport, ComVisible(true), Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IMMDeviceEnumerator
    {
        [PreserveSig] int EnumAudioEndpoints(int dataFlow, int stateMask, out IntPtr devices);
        [PreserveSig] int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice device);
        [PreserveSig] int GetDevice([MarshalAs(UnmanagedType.LPWStr)] string id, out IMMDevice device);
    }

    /// <summary>Receives the result of ActivateAudioInterfaceAsync. It must be "agile" (IAgileObject).</summary>
    [ComVisible(true), ClassInterface(ClassInterfaceType.None)]
    public class ActivateHandler : IActivateAudioInterfaceCompletionHandler, IAgileObject
    {
        public ManualResetEvent Done = new ManualResetEvent(false);
        public int Result = unchecked((int)0x80004005);
        public object Interface;

        public int ActivateCompleted(IActivateAudioInterfaceAsyncOperation activateOperation)
        {
            try
            {
                int hr;
                object iface;
                int call = activateOperation.GetActivateResult(out hr, out iface);
                Result = call < 0 ? call : hr;
                Interface = iface;
            }
            catch (Exception)
            {
                Result = unchecked((int)0x80004005);
            }
            Done.Set();
            return 0;
        }
    }

    public static class Native
    {
        [DllImport("Mmdevapi.dll", ExactSpelling = true, PreserveSig = false)]
        public static extern void ActivateAudioInterfaceAsync(
            [MarshalAs(UnmanagedType.LPWStr)] string deviceInterfacePath,
            [MarshalAs(UnmanagedType.LPStruct)] Guid riid,
            IntPtr activationParams,
            IActivateAudioInterfaceCompletionHandler completionHandler,
            out IActivateAudioInterfaceAsyncOperation activationOperation);
    }

    // ------------------------------------------------------------------ one captured stream

    public class AudioSource
    {
        public const int Rate = 44100;
        const int PreBufferFrames = 2646;      // 60 ms collected before a stream starts to be used
        const int MaxQueueFrames = 22050;      // 0.5 s: beyond this the clocks drifted, drop old audio
        const int AUTOCONVERT = unchecked((int)0x80000000) | 0x08000000;

        /// <summary>Audio that arrives before this is true is thrown away (see Recorder.Run).</summary>
        public static volatile bool Recording;

        public string Group;
        public string Label;
        public int Kind;                       // 0 = one process tree, 1 = everything except one tree, 2 = a capture device
        public uint Pid;
        public string DeviceId;
        public string Error;
        public bool Started;

        IAudioClient client;
        IAudioCaptureClient capture;
        AutoResetEvent evt;
        Thread thread;
        volatile bool stopping;
        readonly List<short> queue = new List<short>();
        bool playing;

        static void Check(int hr, string what)
        {
            if (hr < 0) throw new Exception(what + " failed (0x" + hr.ToString("X8") + ")");
        }

        IAudioClient ActivateProcess()
        {
            IntPtr parameters = Marshal.AllocHGlobal(12);          // AUDIOCLIENT_ACTIVATION_PARAMS
            IntPtr variant = Marshal.AllocHGlobal(24);             // PROPVARIANT
            try
            {
                Marshal.WriteInt32(parameters, 0, 1);              // AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK
                Marshal.WriteInt32(parameters, 4, unchecked((int)Pid));
                Marshal.WriteInt32(parameters, 8, Kind == 1 ? 1 : 0); // 0 include tree, 1 exclude tree
                for (int i = 0; i < 24; i += 4) Marshal.WriteInt32(variant, i, 0);
                Marshal.WriteInt16(variant, 0, 65);                // VT_BLOB
                Marshal.WriteInt32(variant, 8, 12);                // blob size
                Marshal.WriteIntPtr(variant, IntPtr.Size == 8 ? 16 : 12, parameters);

                ActivateHandler handler = new ActivateHandler();
                IActivateAudioInterfaceAsyncOperation operation;
                Native.ActivateAudioInterfaceAsync("VAD\\Process_Loopback", new Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2"), variant, handler, out operation);
                if (!handler.Done.WaitOne(10000)) throw new Exception("Windows did not answer the request to capture the program (timeout)");
                Check(handler.Result, "Capturing the program's sound");
                return (IAudioClient)handler.Interface;
            }
            finally
            {
                Marshal.FreeHGlobal(variant);
                Marshal.FreeHGlobal(parameters);
            }
        }

        IAudioClient ActivateDevice()
        {
            IMMDeviceEnumerator enumerator = (IMMDeviceEnumerator)Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")));
            IMMDevice device;
            if (string.IsNullOrEmpty(DeviceId)) Check(enumerator.GetDefaultAudioEndpoint(1, 0, out device), "Finding the default microphone");
            else Check(enumerator.GetDevice(DeviceId, out device), "Finding the microphone");
            object iface;
            Check(device.Activate(new Guid("1CB9AD4C-DBFA-4c32-B178-C2F568A703B2"), 23, IntPtr.Zero, out iface), "Opening the microphone");
            return (IAudioClient)iface;
        }

        // How this stream delivers its audio: PCM 16 bit 44.1 kHz, or 32 bit float 48 kHz (converted by us).
        bool floatFormat;
        bool useEvent;
        double resamplePos;
        float previousLeft, previousRight;

        void Setup(bool useFloat, int flags, bool eventDriven)
        {
            client = Kind == 2 ? ActivateDevice() : ActivateProcess();
            floatFormat = useFloat;
            useEvent = eventDriven;
            IntPtr format = Marshal.AllocHGlobal(40);
            try
            {
                if (!useFloat)
                {
                    // WAVEFORMATEX: PCM, 2 channels, 44100 Hz, 16 bit
                    Marshal.WriteInt16(format, 0, 1);
                    Marshal.WriteInt16(format, 2, 2);
                    Marshal.WriteInt32(format, 4, Rate);
                    Marshal.WriteInt32(format, 8, Rate * 4);
                    Marshal.WriteInt16(format, 12, 4);
                    Marshal.WriteInt16(format, 14, 16);
                    Marshal.WriteInt16(format, 16, 0);
                }
                else
                {
                    // WAVEFORMATEXTENSIBLE: IEEE float, 2 channels, 48000 Hz, 32 bit
                    Marshal.WriteInt16(format, 0, unchecked((short)0xFFFE));
                    Marshal.WriteInt16(format, 2, 2);
                    Marshal.WriteInt32(format, 4, 48000);
                    Marshal.WriteInt32(format, 8, 48000 * 8);
                    Marshal.WriteInt16(format, 12, 8);
                    Marshal.WriteInt16(format, 14, 32);
                    Marshal.WriteInt16(format, 16, 22);
                    Marshal.WriteInt16(format, 18, 32);              // valid bits
                    Marshal.WriteInt32(format, 20, 3);               // channel mask: front left + front right
                    byte[] subFormat = new Guid("00000003-0000-0010-8000-00aa00389b71").ToByteArray();
                    Marshal.Copy(subFormat, 0, new IntPtr(format.ToInt64() + 24), 16);
                }
                long duration = Kind == 2 ? 1000000 : 200000;
                Check(client.Initialize(0, flags, duration, 0, format, IntPtr.Zero), "Starting the capture");
            }
            finally
            {
                Marshal.FreeHGlobal(format);
            }
            if (eventDriven)
            {
                evt = new AutoResetEvent(false);
                Check(client.SetEventHandle(evt.SafeWaitHandle.DangerousGetHandle()), "Setting the capture event");
            }
            object service;
            Check(client.GetService(new Guid("C8ADBD64-E71E-48a0-A4DE-185C395CD317"), out service), "Getting the capture service");
            capture = (IAudioCaptureClient)service;
            Check(client.Start(), "Starting the capture");
        }

        public bool Start()
        {
            // Windows is picky about the stream flags of a program capture, and the accepted combination
            // is not documented in one place. Several are tried, the first one that works is used.
            const int LOOPBACK = 0x00020000, EVENT = 0x00040000, NOPERSIST = 0x00080000;
            List<int> flagSets = new List<int>();
            List<bool> eventModes = new List<bool>();
            if (Kind == 2)
            {
                flagSets.Add(EVENT | AUTOCONVERT); eventModes.Add(true);
                flagSets.Add(AUTOCONVERT); eventModes.Add(false);
            }
            else
            {
                flagSets.Add(LOOPBACK | EVENT | NOPERSIST); eventModes.Add(true);
                flagSets.Add(LOOPBACK | EVENT); eventModes.Add(true);
                flagSets.Add(LOOPBACK); eventModes.Add(false);
            }
            bool[] formats = Kind == 2 ? new bool[] { false } : new bool[] { false, true };
            List<string> failures = new List<string>();
            bool ok = false;
            foreach (bool useFloat in formats)
            {
                for (int i = 0; i < flagSets.Count && !ok; i++)
                {
                    try
                    {
                        Setup(useFloat, flagSets[i], eventModes[i]);
                        ok = true;
                    }
                    catch (Exception ex)
                    {
                        string text = (useFloat ? "float48k" : "pcm16") + "/flags " + flagSets[i].ToString("X") + ": " + ex.Message;
                        failures.Add(text);
                        client = null;
                        capture = null;
                        evt = null;
                    }
                }
                if (ok) break;
            }
            if (!ok)
            {
                Error = "no stream format and flags combination was accepted. " + string.Join(" | ", failures.ToArray());
                return false;
            }
            thread = new Thread(Run);
            thread.IsBackground = true;
            thread.Start();
            Started = true;
            return true;
        }

        void AddFloatFrames(float[] data, int frames, List<short> output)
        {
            // 48000 Hz float -> 44100 Hz 16 bit, with linear interpolation.
            const double step = 48000.0 / 44100.0;
            double pos = resamplePos;
            while (true)
            {
                int i0 = (int)Math.Floor(pos);
                if (i0 + 1 >= frames) break;
                double frac = pos - i0;
                float l0 = i0 < 0 ? previousLeft : data[i0 * 2];
                float r0 = i0 < 0 ? previousRight : data[i0 * 2 + 1];
                float l1 = data[(i0 + 1) * 2];
                float r1 = data[(i0 + 1) * 2 + 1];
                output.Add(Clamp16(l0 + (l1 - l0) * (float)frac));
                output.Add(Clamp16(r0 + (r1 - r0) * (float)frac));
                pos += step;
            }
            resamplePos = pos - frames;
            if (frames > 0)
            {
                previousLeft = data[(frames - 1) * 2];
                previousRight = data[(frames - 1) * 2 + 1];
            }
        }

        static short Clamp16(float value)
        {
            float scaled = value * 32767f;
            if (scaled > 32767f) return 32767;
            if (scaled < -32768f) return -32768;
            return (short)scaled;
        }

        void Run()
        {
            try
            {
                while (!stopping)
                {
                    if (useEvent) { if (!evt.WaitOne(100)) continue; }
                    else Thread.Sleep(10);
                    int packet;
                    while (capture.GetNextPacketSize(out packet) >= 0 && packet > 0)
                    {
                        IntPtr data;
                        int frames, flags;
                        long devicePosition, qpcPosition;
                        if (capture.GetBuffer(out data, out frames, out flags, out devicePosition, out qpcPosition) < 0) break;
                        bool silent = (flags & 2) != 0;                 // AUDCLNT_BUFFERFLAGS_SILENT
                        if (floatFormat)
                        {
                            float[] samples = new float[frames * 2];
                            if (!silent && frames > 0) Marshal.Copy(data, samples, 0, frames * 2);
                            capture.ReleaseBuffer(frames);
                            if (!Recording) continue;
                            List<short> converted = new List<short>(frames * 2);
                            AddFloatFrames(samples, frames, converted);
                            lock (queue) { queue.AddRange(converted); }
                        }
                        else
                        {
                            short[] chunk = new short[frames * 2];
                            if (!silent && frames > 0) Marshal.Copy(data, chunk, 0, frames * 2);
                            capture.ReleaseBuffer(frames);
                            if (!Recording) continue;
                            lock (queue) { queue.AddRange(chunk); }
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                Error = "The capture stopped: " + ex.Message;
            }
        }

        public void Stop()
        {
            stopping = true;
            if (thread != null) thread.Join(1000);
            try { if (client != null) client.Stop(); } catch (Exception) { }
        }

        /// <summary>Forgets what was captured so far (used when a recording is resumed).</summary>
        public void Clear()
        {
            lock (queue) { queue.Clear(); playing = false; }
            resamplePos = 0;
        }

        public int Buffered()
        {
            lock (queue) { return queue.Count / 2; }
        }

        /// <summary>Returns exactly "frames" stereo frames. Missing audio is silence.</summary>
        public short[] Read(int frames, bool force)
        {
            short[] result = new short[frames * 2];
            lock (queue)
            {
                int available = queue.Count / 2;
                if (!force && available > MaxQueueFrames)
                {
                    queue.RemoveRange(0, (available - PreBufferFrames) * 2);
                    available = PreBufferFrames;
                }
                if (force) playing = true;
                else if (!playing && available >= PreBufferFrames) playing = true;
                if (!playing) return result;
                int take = Math.Min(available, frames);
                if (take > 0)
                {
                    queue.CopyTo(0, result, 0, take * 2);
                    queue.RemoveRange(0, take * 2);
                }
                if (take < frames && !force) playing = false;
            }
            return result;
        }
    }

    // ------------------------------------------------------------------ WAV file

    public class WavWriter
    {
        FileStream stream;
        long dataBytes;

        public WavWriter(string path)
        {
            stream = new FileStream(path, FileMode.Create, FileAccess.Write, FileShare.Read);
            WriteHeader(0);
        }

        void WriteHeader(long dataLength)
        {
            byte[] h = new byte[44];
            Encoding.ASCII.GetBytes("RIFF").CopyTo(h, 0);
            BitConverter.GetBytes((int)(36 + dataLength)).CopyTo(h, 4);
            Encoding.ASCII.GetBytes("WAVEfmt ").CopyTo(h, 8);
            BitConverter.GetBytes(16).CopyTo(h, 16);
            BitConverter.GetBytes((short)1).CopyTo(h, 20);
            BitConverter.GetBytes((short)2).CopyTo(h, 22);
            BitConverter.GetBytes(AudioSource.Rate).CopyTo(h, 24);
            BitConverter.GetBytes(AudioSource.Rate * 4).CopyTo(h, 28);
            BitConverter.GetBytes((short)4).CopyTo(h, 32);
            BitConverter.GetBytes((short)16).CopyTo(h, 34);
            Encoding.ASCII.GetBytes("data").CopyTo(h, 36);
            BitConverter.GetBytes((int)dataLength).CopyTo(h, 40);
            stream.Write(h, 0, 44);
        }

        public void Write(short[] samples)
        {
            byte[] bytes = new byte[samples.Length * 2];
            Buffer.BlockCopy(samples, 0, bytes, 0, bytes.Length);
            stream.Write(bytes, 0, bytes.Length);
            dataBytes += bytes.Length;
        }

        public void Close()
        {
            stream.Seek(0, SeekOrigin.Begin);
            WriteHeader(dataBytes);
            stream.Close();
        }
    }

    // ------------------------------------------------------------------ the recording itself

    class Group
    {
        public string Name;
        public float Gain = 1f;
        public string FinalPath;
        public WavWriter Writer;
        public List<AudioSource> Sources = new List<AudioSource>();
    }

    public static class Recorder
    {
        public static List<string> Warnings = new List<string>();
        public static double Seconds;

        static short Clamp(float value)
        {
            if (value > 32767f) return 32767;
            if (value < -32768f) return -32768;
            return (short)value;
        }

        static short[] ToShorts(float[] values, float gain)
        {
            short[] result = new short[values.Length];
            for (int i = 0; i < values.Length; i++) result[i] = Clamp(values[i] * gain);
            return result;
        }

        /// <summary>
        /// Records until the stop file appears. Returns the list "wavPath|finalMp3Path" to convert.
        /// Config file lines: key=value, with
        ///   source=group|label|kind|pid|deviceId|gain      (kind: 0 program tree, 1 all but tree, 2 microphone)
        ///   out.mixed=path        out.group.NAME=path
        /// </summary>
        public static string[] Run(string configPath)
        {
            Dictionary<string, string> cfg = new Dictionary<string, string>();
            List<string> sourceLines = new List<string>();
            foreach (string line in File.ReadAllLines(configPath, Encoding.UTF8))
            {
                int eq = line.IndexOf('=');
                if (eq <= 0) continue;
                string key = line.Substring(0, eq);
                string value = line.Substring(eq + 1);
                if (key == "source") sourceLines.Add(value); else cfg[key] = value;
            }
            string stopFile = cfg["stopFile"];
            string startedFile = cfg["startedFile"];
            string workDir = cfg["workDir"];
            string goFile = cfg["goFile"];
            string stoppedFile = cfg["stoppedFile"];
            string pauseFile = cfg["pauseFile"];
            string pausedFile = cfg["pausedFile"];
            string mixedPath;
            cfg.TryGetValue("out.mixed", out mixedPath);

            List<Group> groups = new List<Group>();
            List<AudioSource> all = new List<AudioSource>();
            foreach (string value in sourceLines)
            {
                string[] p = value.Split('|');
                string groupName = p[0];
                Group group = null;
                foreach (Group g in groups) if (g.Name == groupName) group = g;
                if (group == null)
                {
                    group = new Group();
                    group.Name = groupName;
                    group.Gain = float.Parse(p[5], CultureInfo.InvariantCulture);
                    string groupPath;
                    if (cfg.TryGetValue("out.group." + groupName, out groupPath)) group.FinalPath = groupPath;
                    groups.Add(group);
                }
                AudioSource source = new AudioSource();
                source.Group = groupName;
                source.Label = p[1];
                source.Kind = int.Parse(p[2], CultureInfo.InvariantCulture);
                source.Pid = uint.Parse(p[3], CultureInfo.InvariantCulture);
                source.DeviceId = p[4];
                group.Sources.Add(source);
                all.Add(source);
            }

            // Open every stream. A stream that cannot start is reported, the others continue.
            List<string> startedLabels = new List<string>();
            foreach (AudioSource source in all)
            {
                if (source.Start()) startedLabels.Add(source.Label);
                else Warnings.Add(source.Label + ": " + source.Error);
            }
            if (startedLabels.Count == 0)
                throw new Exception(string.Join(" / ", Warnings.ToArray()));

            WavWriter mixedWriter = null;
            List<string> manifest = new List<string>();
            if (!string.IsNullOrEmpty(mixedPath))
            {
                string wav = Path.Combine(workDir, "mixed.wav");
                mixedWriter = new WavWriter(wav);
                manifest.Add(wav + "|" + mixedPath);
            }
            foreach (Group group in groups)
            {
                if (string.IsNullOrEmpty(group.FinalPath)) continue;
                string wav = Path.Combine(workDir, "track" + manifest.Count.ToString(CultureInfo.InvariantCulture) + ".wav");
                group.Writer = new WavWriter(wav);
                manifest.Add(wav + "|" + group.FinalPath);
            }

            StringBuilder startedText = new StringBuilder();
            startedText.Append("started=" + string.Join("|", startedLabels.ToArray()) + "\r\n");
            foreach (string warning in Warnings) startedText.Append("warn=" + warning + "\r\n");
            File.WriteAllText(startedFile, startedText.ToString(), new UTF8Encoding(false));

            // The streams are open but nothing is kept yet. The add-on announces that the recording
            // starts, waits until NVDA has finished speaking (so that the announcement is not part of
            // the recording) and then creates the "go" file.
            Stopwatch waiting = Stopwatch.StartNew();
            while (!File.Exists(goFile) && !File.Exists(stopFile) && waiting.Elapsed.TotalSeconds < 60) Thread.Sleep(20);
            AudioSource.Recording = true;

            Stopwatch clock = Stopwatch.StartNew();
            long written = 0;
            bool paused = false;
            while (!File.Exists(stopFile))
            {
                Thread.Sleep(20);
                // Pausing: nothing is kept and the recording's own clock stands still, so the file has no gap.
                bool wantPause = File.Exists(pauseFile);
                if (wantPause && !paused)
                {
                    paused = true;
                    clock.Stop();
                    AudioSource.Recording = false;
                    File.WriteAllText(pausedFile, "paused\r\n", new UTF8Encoding(false));
                }
                else if (!wantPause && paused)
                {
                    paused = false;
                    foreach (AudioSource source in all) if (source.Started) source.Clear();
                    AudioSource.Recording = true;
                    try { File.Delete(pausedFile); } catch (Exception) { }
                    clock.Start();
                }
                if (paused) continue;
                long need = (long)(clock.Elapsed.TotalSeconds * AudioSource.Rate) - written;
                if (need < 441) continue;
                if (need > AudioSource.Rate) need = AudioSource.Rate;
                Mix((int)need, false, groups, mixedWriter);
                written += need;
            }
            Seconds = clock.Elapsed.TotalSeconds;

            foreach (AudioSource source in all) if (source.Started) source.Stop();
            AudioSource.Recording = false;
            // Capturing has ended: the add-on may now speak (what it says is not recorded).
            File.WriteAllText(stoppedFile, "stopped\r\n", new UTF8Encoding(false));
            int left = 0;
            foreach (AudioSource source in all) left = Math.Max(left, source.Buffered());
            if (left > 0) Mix(Math.Min(left, AudioSource.Rate * 5), true, groups, mixedWriter);

            if (mixedWriter != null) mixedWriter.Close();
            foreach (Group group in groups) if (group.Writer != null) group.Writer.Close();
            foreach (AudioSource source in all)
                if (source.Started && !string.IsNullOrEmpty(source.Error)) Warnings.Add(source.Label + ": " + source.Error);
            return manifest.ToArray();
        }

        static void Mix(int frames, bool force, List<Group> groups, WavWriter mixedWriter)
        {
            float[] mixed = mixedWriter != null ? new float[frames * 2] : null;
            foreach (Group group in groups)
            {
                float[] sum = new float[frames * 2];
                foreach (AudioSource source in group.Sources)
                {
                    if (!source.Started) continue;
                    short[] data = source.Read(frames, force);
                    for (int i = 0; i < sum.Length; i++) sum[i] += data[i];
                }
                if (group.Writer != null) group.Writer.Write(ToShorts(sum, group.Gain));
                if (mixed != null) for (int i = 0; i < mixed.Length; i++) mixed[i] += sum[i] * group.Gain;
            }
            if (mixedWriter != null) mixedWriter.Write(ToShorts(mixed, 1f));
        }
    }
}
