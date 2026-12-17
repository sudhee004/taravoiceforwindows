// Windows PowerShell 5.1 Add-Type. Project-local 16 kHz, mono, signed 16-bit PCM.
// No endpoint volume changes. Only OpenDefault() acquires an input device.
using System;
using System.IO;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;

namespace Tara.Audio {
    public sealed class GainStream : Stream {
        const int FrameBytes = 640; // 20 ms
        const int MaxQueued = 10;   // discard stale frames after a recognizer pause
        readonly Feed feed = new Feed();
        MemoryStream sample;
        Thread pump;
        long position;
        int disposed;

        GainStream() {}
        public double InputPeak { get { lock(feed) return feed.Input; } }
        public double OutputPeak { get { lock(feed) return feed.Output; } }
        public double CurrentGain { get { lock(feed) return feed.Gain; } }
        public string Error { get { lock(feed) return feed.Failure; } }
        public int DroppedFrames { get { lock(feed) return feed.Drops; } }

        public static GainStream FromPcm(byte[] pcm) {
            if (pcm == null || (pcm.Length & 1) != 0)
                throw new ArgumentException("Supply complete mono PCM16 samples.");
            GainStream stream = new GainStream();
            byte[] dst = (byte[])pcm.Clone();
            for (int i=0; i<dst.Length; i+=FrameBytes)
                stream.feed.Process(dst,i,Math.Min(FrameBytes,dst.Length-i));
            stream.sample = new MemoryStream(dst,false);
            return stream;
        }

        public static GainStream OpenDefault() {
            GainStream stream = new GainStream();
            // Only the Feed is rooted by the worker. If a consumer loses the
            // stream, its finalizer can still ask the capture thread to stop.
            stream.pump = new Thread(stream.feed.Run);
            stream.pump.IsBackground = true;
            stream.pump.Name = "Tara local PCM";
            stream.pump.Start();
            try {
                Feed f = stream.feed;
                Stopwatch startup = Stopwatch.StartNew();
                lock (f) {
                    while (!f.Started && !f.Ended && startup.ElapsedMilliseconds < 3500)
                        Monitor.Wait(f,100);
                    if (!f.Started || f.Ended)
                        throw new IOException(f.Failure ?? "Audio input did not start in time.");
                }
                return stream;
            } catch {
                stream.Dispose();
                throw;
            }
        }

        sealed class Feed {
            public double Gain = 1, Input, Output;
            double gate, speechPeak;
            public int Drops;
            public volatile bool Ended;
            public bool Started;
            public string Failure;
            readonly Queue<byte[]> frames = new Queue<byte[]>();
            byte[] current;
            int offset;

            // RMS-based gain, continuous ramps between blocks, fast suppression
            // of loud onsets, fixed noise floor and a smooth knee below clipping.
            public void Process(byte[] data, int start, int length) {
                double sum=0, peak=0, after=0;
                int end = start + length;
                for (int i=start; i<end; i+=2) {
                    double v=unchecked((short)(data[i] | data[i+1]<<8));
                    peak=Math.Max(peak,Math.Abs(v));
                    sum+=v*v;
                }
                double rms=Math.Sqrt(sum/(length/2));
                // Below 12 RMS counts (~-69 dBFS), do not boost background hiss.
                double open=Math.Min(1.0,Math.Max(0.0,(rms-12.0)/28.0));
                double target = Math.Max(1.0,Math.Min(12.0,2800.0/Math.Max(1.0,rms)));
                // Keep already clear syllables near unity and avoid lifting every quiet gap.
                speechPeak=Math.Max(peak,speechPeak*.975);
                target = Math.Min(target,Math.Max(1.0,7200.0/Math.Max(1.0,speechPeak)));
                if (open == 0) target=1;
                double previous=gate*Gain;
                gate += (open-gate)*(open>gate ? .95 : .36);
                Gain += (target-Gain)*(target>Gain ? .46 : .95);
                double next=gate*Gain;
                if (peak*previous>18000 || peak>=7200) previous=next;
                for (int i=start;i<end;i+=2) {
                    double v = unchecked((short)(data[i] | data[i+1]<<8));
                    double y = v * (previous+(next-previous)*(i-start+2)/length);
                    if (Math.Abs(y)>24576.0)
                        y=Math.Sign(y)*(24576.0+6500.0*Math.Tanh((Math.Abs(y)-24576.0)/6500.0));
                    int n=(int)Math.Round(y);
                    after=Math.Max(after,Math.Abs(n));
                    data[i]=unchecked((byte)n);
                    data[i+1]=unchecked((byte)(n>>8));
                }
                Input=Math.Max(peak/32768.0,Input*.945);
                Output=Math.Max(after/32768.0,Output*.945);
            }

            public void End(string fault) {
                lock(this) {
                    if (!Ended) Failure=fault;
                    Ended=true;
                    frames.Clear();
                    current=null;
                    Monitor.PulseAll(this);
                }
            }

            public int Read(byte[] dst, int index, int count) {
                int total=0;
                lock(this) {
                    while (total<count && !Ended) {
                        if (current==null) {
                            if (frames.Count==0) {
                                if (!Monitor.Wait(this,3000) && frames.Count==0)
                                    End("Audio input stopped supplying samples.");
                                continue;
                            }
                            current=frames.Dequeue();
                            offset=0;
                        }
                        int n=Math.Min(count-total, current.Length-offset);
                        Buffer.BlockCopy(current,offset,dst,index+total,n);
                        offset+=n;
                        total+=n;
                        if (offset==current.Length) current=null;
                    }
                }
                return total;
            }

            public void Run() {
                IntPtr device=IntPtr.Zero;
                Slot[] slots = new Slot[5];
                AutoResetEvent signal = new AutoResetEvent(false);
                try {
                    Format fmt = new Format { tag=1, channels=1, rate=16000, bytes=32000, align=2, bits=16 };
                    // CALLBACK_EVENT. No managed callback crosses a native thread.
                    Check(waveInOpen(out device,UInt32.MaxValue,ref fmt,
                        signal.SafeWaitHandle.DangerousGetHandle(),UIntPtr.Zero,0x00050000),"open");
                    if (Ended) return;
                    for (int i=0;i<slots.Length;i++) {
                        slots[i]=new Slot();
                        slots[i].Prepare(device);
                        slots[i].Queue(device);
                    }
                    Check(waveInStart(device),"start");
                    int head=0;
                    Stopwatch idle=Stopwatch.StartNew();
                    while (!Ended) {
                        Slot s=slots[head];
                        if (!s.Done) {
                            if (idle.ElapsedMilliseconds>2400) throw new IOException("No audio samples received.");
                            signal.WaitOne(60);
                            continue;
                        }
                        byte[] pcm=s.Copy();
                        if (Ended) break;
                        s.Queue(device);
                        head=(head+1)%slots.Length;
                        idle.Restart();
                        lock(this) {
                            if (Ended) break;
                            Process(pcm,0,pcm.Length);
                            if (frames.Count>=MaxQueued) { frames.Dequeue(); Drops++; }
                            frames.Enqueue(pcm);
                            Started=true;
                            Monitor.PulseAll(this);
                        }
                    }
                } catch (Exception ex) {
                    End("Local speech input unavailable. " + ex.Message);
                } finally {
                    End(null);
                    // Only this thread calls WinMM. Never free driver-owned buffers.
                    if (device!=IntPtr.Zero) {
                        waveInReset(device);
                        foreach (Slot s in slots) if (s!=null) s.Release(device);
                        while (waveInClose(device)==33) { waveInReset(device); Thread.Sleep(40); }
                    }
                    GC.KeepAlive(signal);
                    signal.Dispose();
                }
            }
        }

        sealed class Slot {
            static readonly int Size=Marshal.SizeOf(typeof(Header));
            static readonly int Flags=(int)Marshal.OffsetOf(typeof(Header),"flags");
            static readonly int Recorded=(int)Marshal.OffsetOf(typeof(Header),"recorded");
            IntPtr data, header;
            bool prepared;
            public bool Done { get { return (Marshal.ReadInt32(header,Flags)&1)!=0; } }
            public void Prepare(IntPtr device) {
                data=Marshal.AllocHGlobal(FrameBytes);
                header=Marshal.AllocHGlobal(Size);
                Marshal.StructureToPtr(new Header { data=data, length=FrameBytes },header,false);
                Check(waveInPrepareHeader(device,header,Size),"prepare");
                prepared=true;
            }
            public void Queue(IntPtr device) {
                Marshal.WriteInt32(header,Recorded,0);
                Check(waveInAddBuffer(device,header,Size),"queue");
            }
            public byte[] Copy() {
                int n=Marshal.ReadInt32(header,Recorded);
                if (n<=0 || n>FrameBytes || (n&1)!=0) throw new IOException("Invalid input buffer.");
                byte[] copy = new byte[n];
                Marshal.Copy(data,copy,0,n);
                return copy;
            }
            public void Release(IntPtr device) {
                if (prepared) {
                    uint code;
                    while ((code=waveInUnprepareHeader(device,header,Size))==33) {
                        waveInReset(device);
                        Thread.Sleep(40);
                    }
                    if (code!=0) return; // Never release memory if unprepare failed.
                }
                if (header!=IntPtr.Zero) Marshal.FreeHGlobal(header);
                if (data!=IntPtr.Zero) Marshal.FreeHGlobal(data);
            }
        }

        static void Check(uint result,string operation) {
            if (result!=0) throw new IOException("WinMM "+operation+" failed ("+result+").");
        }
        [StructLayout(LayoutKind.Sequential,Pack=2)]
        struct Format { public ushort tag,channels; public uint rate,bytes; public ushort align,bits,extra; }
        [StructLayout(LayoutKind.Sequential)]
        struct Header {
            public IntPtr data;
            public uint length,recorded;
            public UIntPtr user;
            public uint flags,loops;
            public IntPtr next;
            public UIntPtr reserved;
        }
        [DllImport("winmm.dll")] static extern uint waveInOpen(out IntPtr d,uint id,ref Format f,IntPtr e,UIntPtr inst,uint flags);
        [DllImport("winmm.dll")] static extern uint waveInPrepareHeader(IntPtr d,IntPtr h,int size);
        [DllImport("winmm.dll")] static extern uint waveInAddBuffer(IntPtr d,IntPtr h,int size);
        [DllImport("winmm.dll")] static extern uint waveInStart(IntPtr d);
        [DllImport("winmm.dll")] static extern uint waveInReset(IntPtr d);
        [DllImport("winmm.dll")] static extern uint waveInUnprepareHeader(IntPtr d,IntPtr h,int size);
        [DllImport("winmm.dll")] static extern uint waveInClose(IntPtr d);

        public override int Read(byte[] bytes,int off,int count) {
            if (bytes==null) throw new ArgumentNullException("bytes");
            if (off<0 || count<0 || off>bytes.Length-count) throw new ArgumentOutOfRangeException("count");
            if (count==0 || disposed!=0) return 0;
            if (sample!=null) return sample.Read(bytes,off,count);
            int n=feed.Read(bytes,off,count);
            Interlocked.Add(ref position,n);
            return n;
        }
        public override bool CanRead { get { return disposed==0; } }
        public override bool CanWrite { get { return false; } }
        public override bool CanSeek { get { return sample!=null && disposed==0; } }
        // SAPI queries Length and Position even for a forward-only stream.
        public override long Length { get { return sample!=null ? sample.Length : Int64.MaxValue; } }
        public override long Position {
            get { return sample!=null ? sample.Position : Interlocked.Read(ref position); }
            set { Seek(value,SeekOrigin.Begin); }
        }
        public override long Seek(long off,SeekOrigin from) {
            if (sample!=null) return sample.Seek(off,from);
            if ((from==SeekOrigin.Current && off==0) || (from==SeekOrigin.Begin && off==Position)) return Position;
            throw new NotSupportedException("Live speech input is forward-only.");
        }
        public override void Flush() {}
        public override void SetLength(long n) { throw new NotSupportedException(); }
        public override void Write(byte[] b,int i,int n) { throw new NotSupportedException(); }
        protected override void Dispose(bool disposing) {
            if (Interlocked.Exchange(ref disposed,1)==0) {
                feed.End(null); // release any pending synchronous SAPI read immediately
                if (disposing) {
                    if (pump!=null && pump.IsAlive && Thread.CurrentThread!=pump) pump.Join(900);
                    if (sample!=null) sample.Dispose();
                    GC.SuppressFinalize(this);
                }
            }
            base.Dispose(disposing);
        }
        ~GainStream() { Dispose(false); }
    }
}
