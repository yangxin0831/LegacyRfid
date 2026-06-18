////////////////////////////////////////////////////////////////////////////////
//
//  LegacyRfid - Impinj Speedway collector (OctaneSDK 1.x, old firmware)
//
//  Rewritten from the lab's "ReadTags32 (frequency-max, multi-antenna)" script.
//  All tunable parameters have command-line overrides (run with --help), so you
//  do not need to edit source or rebuild to change reader IP, antennas, power,
//  frequency, etc. The constants below are just the defaults.
//
//  Output is a single tab-separated file (one row per tag read) instead of the
//  old hard-coded E:/AntennaN.txt files, so phase_scope.py can tail it live.
//
////////////////////////////////////////////////////////////////////////////////

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Impinj.OctaneSdk;

namespace LegacyRfid
{
    internal static class Program
    {
        // ===================================================================
        // =====================  DEFAULTS (CONFIG)  =========================
        //   Defaults only. Every value here can be overridden on the command
        //   line - run `dotnet run -c Release -- --help` to see the options.
        // ===================================================================

        private static string ReaderHostname = "192.168.1.27";

        // Antenna ports to enable. Empty => enable 1..DefaultAntennaCount
        // (clamped to what the reader physically has).
        private static List<ushort> AntennaPorts = new List<ushort>();
        private const int DefaultAntennaCount = 1;

        private static bool UseMaxTxPower = true;
        private static double TxPowerInDbm = 30.0;

        private static bool UseMaxRxSensitivity = true;
        private static double RxSensitivityInDbm = -70.0;

        // Frequency. Hopping OFF => reader pinned to FixedTxFrequencyMhz.
        // Hopping ON => reader hops across its region's channel table.
        private static bool EnableFrequencyHopping = false;
        private static double FixedTxFrequencyMhz = 924.375;   // China 920-925 MHz

        private static ReaderMode Mode = ReaderMode.DenseReaderM8;
        private static SearchMode Search = SearchMode.DualTarget;
        private static ushort Session = 2;

        private static string OutputDirectory = "output";

        // Experiment bookkeeping. Label goes into the file name; PromptToKeep asks
        // "keep or delete?" when you stop, so junk runs are easy to throw away.
        private static string Label = "";
        private static bool PromptToKeep = true;
        private static int AutoStopSeconds = 0;   // 0 = run until Enter

        // ===================================================================
        // ========================  END DEFAULTS  ===========================
        // ===================================================================

        private static readonly ImpinjReader Reader = new ImpinjReader();
        private static readonly object WriteLock = new object();
        private static readonly Dictionary<ushort, int> AntennaCounts = new Dictionary<ushort, int>();
        private static readonly DateTime StartTime = DateTime.Now;
        private static List<ushort> _enabledPorts = new List<ushort>();

        private static StreamWriter _writer;
        private static int _totalCount;

        private static int Main(string[] args)
        {
            string outputPath = null;
            bool connected = false;
            bool started = false;
            bool failed = false;

            try
            {
                if (!ParseArgs(args))
                {
                    return 0;   // --help was shown
                }

                Console.WriteLine("Connecting reader : {0}", ReaderHostname);
                Reader.Connect(ReaderHostname);
                connected = true;

                // Clear any orphaned reading session left by a previously killed run
                // (Ctrl+C, VS Code stop button, crash). Otherwise the reader keeps
                // singulating under stale settings and the new run reads nothing.
                try { Reader.Stop(); } catch { /* nothing was running */ }

                Settings settings = Reader.QueryDefaultSettings();
                FeatureSet features = Reader.QueryFeatureSet();
                Console.WriteLine("Reader : model={0} firmware={1} antennaPorts={2}",
                    features.ModelName, features.FirmwareVersion, features.AntennaCount);
                Console.WriteLine("Region : standard={0} hoppingRegion={1}",
                    features.CommunicationsStandard, features.IsHoppingRegion);

                settings.Report.IncludeAntennaPortNumber = true;
                settings.Report.IncludePhaseAngle = true;
                settings.Report.IncludeDopplerFrequency = true;
                settings.Report.IncludePeakRssi = true;
                settings.Report.IncludeChannel = true;

                settings.ReaderMode = Mode;
                settings.SearchMode = Search;
                settings.Session = Session;

                // A fixed single frequency is only legal in non-hopping regions
                // (China/HK 920-925 etc.). FCC/US is a hopping region and rejects
                // single-frequency operation, so fall back to hopping automatically.
                bool useHopping = EnableFrequencyHopping;
                if (!useHopping && features.IsHoppingRegion)
                {
                    Console.WriteLine(
                        "Note: this reader is in a hopping region ({0}); a fixed frequency is not allowed -> using hopping.",
                        features.CommunicationsStandard);
                    useHopping = true;
                }

                if (useHopping)
                {
                    Console.WriteLine("Frequency : hopping (region default channel table)");
                }
                else
                {
                    settings.TxFrequenciesInMhz.Clear();
                    settings.TxFrequenciesInMhz.Add(FixedTxFrequencyMhz);
                    Console.WriteLine("Frequency : fixed {0} MHz",
                        FixedTxFrequencyMhz.ToString(CultureInfo.InvariantCulture));
                }

                ConfigureAntennas(settings, features);

                Reader.ApplySettings(settings);

                outputPath = PrepareOutputFile();
                Console.WriteLine("Output file : {0}", outputPath);

                Reader.TagsReported += OnTagsReported;
                Reader.Start();
                started = true;

                if (AutoStopSeconds > 0)
                {
                    if (PromptToKeep)
                    {
                        Console.WriteLine("Reading started. Auto-stop after {0}s (or press Enter).", AutoStopSeconds);
                        Task<string> enter = Task.Run(() => Console.ReadLine());
                        enter.Wait(TimeSpan.FromSeconds(AutoStopSeconds));
                    }
                    else
                    {
                        Console.WriteLine("Reading started. Auto-stop after {0}s.", AutoStopSeconds);
                        Thread.Sleep(TimeSpan.FromSeconds(AutoStopSeconds));
                    }
                }
                else
                {
                    Console.WriteLine("Reading started. Press Enter to stop.");
                    Console.ReadLine();
                }

                Reader.Stop();
                started = false;
                Reader.Disconnect();
                connected = false;

                FinishRun(outputPath);
                return 0;
            }
            catch (OctaneSdkException e)
            {
                failed = true;
                Console.WriteLine("Octane SDK exception : {0}", e.Message);
                return 2;
            }
            catch (Exception e)
            {
                failed = true;
                Console.WriteLine("Exception : {0}", e.Message);
                return 1;
            }
            finally
            {
                if (started)
                {
                    try { Reader.Stop(); } catch { }
                }

                if (connected)
                {
                    try { Reader.Disconnect(); } catch { }
                }

                lock (WriteLock)
                {
                    if (_writer != null)
                    {
                        _writer.Dispose();
                        _writer = null;
                    }
                }

                if (failed && outputPath != null && _totalCount == 0)
                {
                    try { File.Delete(outputPath); } catch { }
                }
            }
        }

        // -------------------------------------------------------------------
        //  Command-line parsing
        // -------------------------------------------------------------------

        private static bool ParseArgs(string[] args)
        {
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                switch (a)
                {
                    case "-h":
                    case "--help":
                        PrintHelp();
                        return false;
                    case "--reader":
                        ReaderHostname = RequireValue(args, ref i, a);
                        break;
                    case "--antennas":
                        AntennaPorts = ParsePortList(RequireValue(args, ref i, a));
                        break;
                    case "--tx-power":
                        UseMaxTxPower = false;
                        TxPowerInDbm = ParseDouble(RequireValue(args, ref i, a), a);
                        break;
                    case "--max-tx-power":
                        UseMaxTxPower = true;
                        break;
                    case "--rx-sensitivity":
                        UseMaxRxSensitivity = false;
                        RxSensitivityInDbm = ParseDouble(RequireValue(args, ref i, a), a);
                        break;
                    case "--frequency":
                        EnableFrequencyHopping = false;
                        FixedTxFrequencyMhz = ParseDouble(RequireValue(args, ref i, a), a);
                        break;
                    case "--hopping":
                        EnableFrequencyHopping = true;
                        break;
                    case "--session":
                        Session = (ushort)ParseInt(RequireValue(args, ref i, a), a, 0, 3);
                        break;
                    case "--reader-mode":
                        Mode = ParseEnum<ReaderMode>(RequireValue(args, ref i, a), a);
                        break;
                    case "--search-mode":
                        Search = ParseEnum<SearchMode>(RequireValue(args, ref i, a), a);
                        break;
                    case "--output-dir":
                        OutputDirectory = RequireValue(args, ref i, a);
                        break;
                    case "--label":
                        Label = RequireValue(args, ref i, a);
                        break;
                    case "--no-prompt":
                        PromptToKeep = false;
                        break;
                    case "--seconds":
                        AutoStopSeconds = ParseInt(RequireValue(args, ref i, a), a, 0, 86400);
                        break;
                    default:
                        throw new ArgumentException("Unknown option: " + a + "  (use --help)");
                }
            }

            return true;
        }

        private static void PrintHelp()
        {
            Console.WriteLine(
                "LegacyRfid - Impinj Speedway collector (OctaneSDK 1.x)\n" +
                "\n" +
                "Usage:\n" +
                "  dotnet run -c Release -- [options]\n" +
                "  bin\\Release\\LegacyRfid.exe [options]\n" +
                "\n" +
                "Options:\n" +
                "  --reader <ip>          Reader IP/hostname        (default 192.168.1.27)\n" +
                "  --antennas <list>      Ports to enable, e.g. 1 or 1,2,3,4 (default 1)\n" +
                "  --max-tx-power         Use reader max Tx power   (default)\n" +
                "  --tx-power <dbm>       Fixed Tx power in dBm, e.g. 25.0\n" +
                "  --rx-sensitivity <dbm> Fixed Rx sensitivity in dBm (default: max)\n" +
                "  --frequency <mhz>      Fixed channel             (default 924.375)\n" +
                "  --hopping              Enable frequency hopping instead of fixed\n" +
                "  --session <0-3>        Gen2 session             (default 2)\n" +
                "  --reader-mode <name>   e.g. DenseReaderM8, MaxThroughput, AutoSetDenseReader\n" +
                "  --search-mode <name>   e.g. DualTarget, SingleTarget\n" +
                "  --output-dir <path>    Output folder            (default output)\n" +
                "  --label <text>         Tag the run; goes into the file name\n" +
                "  --no-prompt            Do not ask keep/delete at stop (always keep)\n" +
                "  --seconds <n>          Auto-stop after n seconds (0 = until Enter)\n" +
                "  -h, --help             Show this help\n" +
                "\n" +
                "Examples:\n" +
                "  dotnet run -c Release -- --antennas 1,2,3,4\n" +
                "  dotnet run -c Release -- --reader 192.168.1.27 --frequency 920.625\n" +
                "  dotnet run -c Release -- --hopping --tx-power 25 --antennas 1,2");
        }

        private static string RequireValue(string[] args, ref int i, string opt)
        {
            if (i + 1 >= args.Length)
            {
                throw new ArgumentException(opt + " requires a value.");
            }
            return args[++i];
        }

        private static List<ushort> ParsePortList(string value)
        {
            List<ushort> ports = value
                .Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries)
                .Select(s => (ushort)ParseInt(s.Trim(), "--antennas", 1, 65535))
                .Distinct()
                .ToList();
            if (ports.Count == 0)
            {
                throw new ArgumentException("--antennas needs at least one port.");
            }
            return ports;
        }

        private static int ParseInt(string value, string opt, int min, int max)
        {
            if (int.TryParse(value, NumberStyles.Integer, CultureInfo.InvariantCulture, out int r)
                && r >= min && r <= max)
            {
                return r;
            }
            throw new ArgumentException(opt + " must be an integer in [" + min + ", " + max + "].");
        }

        private static double ParseDouble(string value, string opt)
        {
            if (double.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out double r))
            {
                return r;
            }
            throw new ArgumentException(opt + " must be a number.");
        }

        private static T ParseEnum<T>(string value, string opt) where T : struct
        {
            if (Enum.TryParse(value, ignoreCase: true, out T r) && Enum.IsDefined(typeof(T), r))
            {
                return r;
            }
            throw new ArgumentException(opt + " invalid value '" + value + "'. Valid: "
                + string.Join(", ", Enum.GetNames(typeof(T))));
        }

        // -------------------------------------------------------------------
        //  Reader configuration
        // -------------------------------------------------------------------

        private static void ConfigureAntennas(Settings settings, FeatureSet features)
        {
            int available = (int)features.AntennaCount;

            // Resolve which ports to enable.
            List<ushort> ports;
            if (AntennaPorts.Count > 0)
            {
                ports = AntennaPorts.Where(p => p <= available).ToList();
                List<ushort> dropped = AntennaPorts.Where(p => p > available).ToList();
                if (dropped.Count > 0)
                {
                    Console.WriteLine("Ignoring ports beyond reader capacity ({0}): {1}",
                        available, string.Join(",", dropped));
                }
            }
            else
            {
                int n = Math.Min(DefaultAntennaCount, available);
                ports = Enumerable.Range(1, n).Select(x => (ushort)x).ToList();
            }

            if (ports.Count == 0)
            {
                throw new ArgumentException("No valid antenna ports to enable.");
            }

            _enabledPorts = ports;
            settings.Antennas.DisableAll();
            foreach (ushort port in ports)
            {
                AntennaConfig antenna = settings.Antennas.GetAntenna(port);
                antenna.IsEnabled = true;

                antenna.MaxTxPower = UseMaxTxPower;
                if (!UseMaxTxPower)
                {
                    antenna.TxPowerInDbm = TxPowerInDbm;
                }

                antenna.MaxRxSensitivity = UseMaxRxSensitivity;
                if (!UseMaxRxSensitivity)
                {
                    antenna.RxSensitivityInDbm = RxSensitivityInDbm;
                }

                AntennaCounts[port] = 0;
            }

            Console.WriteLine("Enabled antennas : {0}", string.Join(",", ports));
            Console.WriteLine(UseMaxTxPower
                ? "Tx power : reader maximum"
                : "Tx power : " + TxPowerInDbm.ToString(CultureInfo.InvariantCulture) + " dBm");
        }

        private static string PrepareOutputFile()
        {
            string dir = Path.GetFullPath(OutputDirectory);
            Directory.CreateDirectory(dir);
            string stamp = DateTime.Now.ToString("yyyyMMdd_HHmmss", CultureInfo.InvariantCulture);
            string labelPart = string.IsNullOrWhiteSpace(Label) ? "" : "_" + Sanitize(Label);
            string path = Path.Combine(dir, "legacy_tags_" + stamp + labelPart + ".tsv");

            _writer = new StreamWriter(path, append: false) { AutoFlush = true };
            _writer.WriteLine(string.Join("\t",
                "local_time", "elapsed_seconds", "antenna_port", "total_count",
                "antenna_count", "epc", "phase_radians", "peak_rssi_dbm",
                "doppler_hz", "channel_mhz"));
            return path;
        }

        private static string Sanitize(string s)
        {
            foreach (char c in Path.GetInvalidFileNameChars())
            {
                s = s.Replace(c, '_');
            }
            return s.Replace(' ', '_');
        }

        // -------------------------------------------------------------------
        //  End-of-run: summary, keep/discard prompt, experiment index
        // -------------------------------------------------------------------

        private static void FinishRun(string outputPath)
        {
            lock (WriteLock)
            {
                _writer?.Dispose();
                _writer = null;
            }

            double durationSec = (DateTime.Now - StartTime).TotalSeconds;
            Console.WriteLine();
            Console.WriteLine("=== Run summary ===");
            if (!string.IsNullOrWhiteSpace(Label))
            {
                Console.WriteLine("Label      : {0}", Label);
            }
            Console.WriteLine("Duration   : {0} s", durationSec.ToString("F1", CultureInfo.InvariantCulture));
            Console.WriteLine("Total reads: {0}", _totalCount);
            foreach (KeyValuePair<ushort, int> kv in AntennaCounts.OrderBy(k => k.Key))
            {
                Console.WriteLine("  antenna {0} : {1}", kv.Key, kv.Value);
            }
            Console.WriteLine("File       : {0}", outputPath);

            bool keep = true;
            if (PromptToKeep)
            {
                Console.Write("Keep this run? [Y/n]  (n = delete the file): ");
                string answer = Console.ReadLine();
                keep = !(answer != null && answer.Trim().StartsWith("n", StringComparison.OrdinalIgnoreCase));
            }

            if (!keep)
            {
                try
                {
                    File.Delete(outputPath);
                    Console.WriteLine("Discarded - file deleted.");
                }
                catch (Exception e)
                {
                    Console.WriteLine("Could not delete file: {0}", e.Message);
                }
                return;
            }

            // Optional naming on keep (skip if a --label was already given or --no-prompt).
            if (PromptToKeep && string.IsNullOrWhiteSpace(Label))
            {
                Console.Write("Name this run (optional, Enter to skip): ");
                string name = Console.ReadLine();
                if (!string.IsNullOrWhiteSpace(name))
                {
                    Label = name.Trim();
                    string dir = Path.GetDirectoryName(outputPath);
                    string newPath = Path.Combine(dir,
                        Path.GetFileNameWithoutExtension(outputPath) + "_" + Sanitize(Label) + ".tsv");
                    try
                    {
                        File.Move(outputPath, newPath);
                        outputPath = newPath;
                    }
                    catch (Exception e)
                    {
                        Console.WriteLine("Rename failed (keeping original name): {0}", e.Message);
                    }
                }
            }

            AppendIndex(outputPath, durationSec);
            Console.WriteLine("Kept : {0}", outputPath);
            Console.WriteLine("Logged to {0}", Path.Combine(Path.GetDirectoryName(outputPath), "index.tsv"));
        }

        private static void AppendIndex(string outputPath, double durationSec)
        {
            string dir = Path.GetDirectoryName(outputPath);
            string indexPath = Path.Combine(dir, "index.tsv");
            bool newFile = !File.Exists(indexPath);

            using (StreamWriter w = new StreamWriter(indexPath, append: true))
            {
                if (newFile)
                {
                    w.WriteLine(string.Join("\t",
                        "kept_at", "file", "label", "duration_s", "total_reads",
                        "antennas", "frequency_mhz", "hopping"));
                }
                w.WriteLine(string.Join("\t",
                    DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture),
                    Path.GetFileName(outputPath),
                    Label,
                    durationSec.ToString("F1", CultureInfo.InvariantCulture),
                    _totalCount.ToString(CultureInfo.InvariantCulture),
                    string.Join(",", _enabledPorts),
                    EnableFrequencyHopping ? "hopping" : FixedTxFrequencyMhz.ToString(CultureInfo.InvariantCulture),
                    EnableFrequencyHopping ? "yes" : "no"));
            }
        }

        private static void OnTagsReported(ImpinjReader sender, TagReport report)
        {
            foreach (Tag tag in report)
            {
                ushort antennaPort = tag.IsAntennaPortNumberPresent ? tag.AntennaPortNumber : (ushort)0;

                string phase = tag.IsRfPhaseAnglePresent
                    ? tag.PhaseAngleInRadians.ToString(CultureInfo.InvariantCulture) : string.Empty;
                string rssi = tag.IsPeakRssiInDbmPresent
                    ? tag.PeakRssiInDbm.ToString(CultureInfo.InvariantCulture) : string.Empty;
                string doppler = tag.IsRfDopplerFrequencyPresent
                    ? tag.RfDopplerFrequency.ToString(CultureInfo.InvariantCulture) : string.Empty;
                string channel = tag.IsChannelInMhzPresent
                    ? tag.ChannelInMhz.ToString(CultureInfo.InvariantCulture) : string.Empty;

                lock (WriteLock)
                {
                    if (!AntennaCounts.ContainsKey(antennaPort))
                    {
                        AntennaCounts[antennaPort] = 0;
                    }

                    _totalCount++;
                    AntennaCounts[antennaPort]++;

                    _writer?.WriteLine(string.Join("\t",
                        DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff", CultureInfo.InvariantCulture),
                        (DateTime.Now - StartTime).TotalSeconds.ToString("F6", CultureInfo.InvariantCulture),
                        antennaPort.ToString(CultureInfo.InvariantCulture),
                        _totalCount.ToString(CultureInfo.InvariantCulture),
                        AntennaCounts[antennaPort].ToString(CultureInfo.InvariantCulture),
                        tag.Epc.ToString(),
                        phase, rssi, doppler, channel));
                }

                Console.WriteLine("#{0} ant={1} epc={2} phase={3} rssi={4}",
                    _totalCount, antennaPort, tag.Epc, phase, rssi);
            }
        }
    }
}
