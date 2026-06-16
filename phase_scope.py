"""
Live RFID scope for LegacyRfid TSV output.

Tails the tab-separated file written by LegacyRfid (output/legacy_tags_*.tsv),
groups reads by (antenna_port, EPC), and plots one or more stacked panels that
share a common time axis:

  * phase   - RF phase residual (rad)    -> static baseline / micro-motion
  * rssi    - peak RSSI (dBm)            -> proximity / presence
  * doppler - RF Doppler frequency (Hz)  -> radial velocity / direction of motion

The default phase mode is anti-phase-aware, channel-aware residual. This avoids
false drift for hopping readers, fixed-frequency captures that jump between
phase clusters, and multi-tag views where some tags wrap in the opposite phase.
Use --phase-mode unwrap only when you know the phase is physically continuous.

Works both live (follows the file as LegacyRfid appends) and as a replay of an
already-recorded .tsv. Style mirrors live_emg_scope.py.

Examples
--------
# Follow newest capture, all three panels (run while LegacyRfid is reading)
python phase_scope.py

# Only phase, rolling 5 s window
python phase_scope.py --panels phase --window 5

# RSSI + Doppler only, one tag
python phase_scope.py --panels rssi,doppler --epc C588

# Replay a recorded file, whole thing, save a snapshot image (no window)
python phase_scope.py --file output/legacy_tags_20260610_124622.tsv --window 0 --save shot.png

# List the (antenna, EPC) series present, then exit
python phase_scope.py --file output/legacy_tags_20260610_124622.tsv --list
"""

import argparse
import glob
import math
import os
import sys
import time
from collections import deque

import matplotlib.animation as animation
import matplotlib.pyplot as plt
import numpy as np

# Column layout of the LegacyRfid TSV (keep in sync with Program.cs header).
COL_ELAPSED = 1
COL_ANTENNA = 2
COL_EPC = 5
COL_PHASE = 6
COL_RSSI = 7
COL_DOPPLER = 8
COL_CHANNEL = 9
N_COLS = 10

# Panel metadata: key -> (column index, y-axis label).
PANELS = {
    "phase": (COL_PHASE, "Phase (rad)"),
    "rssi": (COL_RSSI, "RSSI (dBm)"),
    "doppler": (COL_DOPPLER, "Doppler (Hz)"),
}


def parse_args():
    parser = argparse.ArgumentParser(
        description="Live RFID scope (phase / RSSI / Doppler vs time) for LegacyRfid TSV output."
    )
    parser.add_argument(
        "--file", default=None,
        help="TSV file to read. Default: newest output/legacy_tags_*.tsv.",
    )
    parser.add_argument(
        "--panels", default="phase,rssi,doppler",
        help="Comma list of stacked panels from {phase,rssi,doppler}. Default: all three.",
    )
    parser.add_argument(
        "--window", type=float, default=10.0,
        help="Rolling display window in seconds. Use 0 to show all data (replay).",
    )
    parser.add_argument(
        "--fixed", type=float, default=0.0,
        help="Fixed (non-scrolling) time axis of N seconds, oscilloscope-style sweep. "
             "The trace fills a stationary N-second screen, then pages to the next N. "
             "Pair with the collector's --seconds N to record one fixed window. "
             "Overrides --window when > 0.",
    )
    parser.add_argument(
        "--unwrap", dest="unwrap", action="store_true", default=True,
        help="Enable phase unwrapping/conditioning (default).",
    )
    parser.add_argument(
        "--no-unwrap", dest="unwrap", action="store_false",
        help="Show raw wrapped phase in [0, 2*pi).",
    )
    parser.add_argument(
        "--phase-mode", choices=("auto", "raw", "unwrap", "channel-residual", "antiphase-residual"), default="auto",
        help="Phase display mode. auto = channel-aware anti-phase residual (default). "
             "raw = wrapped [0,2*pi). unwrap = legacy direct np.unwrap for known-continuous "
             "single-frequency data. channel-residual = circular residual per channel. "
             "antiphase-residual = fold 0/pi opposite-phase wraps per channel.",
    )
    parser.add_argument(
        "--epc", default=None,
        help="Only show EPCs containing this substring (e.g. 'C588'). Case-insensitive.",
    )
    parser.add_argument(
        "--antenna", type=int, default=None,
        help="Only show this antenna port.",
    )
    parser.add_argument(
        "--channel", type=float, default=None,
        help="Only show reads from this RF channel in MHz, e.g. 924.375.",
    )
    parser.add_argument(
        "--by-channel", action="store_true",
        help="Split series by (antenna, EPC, channel_mhz). Use this for hopping data.",
    )
    parser.add_argument(
        "--min-rssi", type=float, default=None,
        help="Drop reads below this RSSI in dBm before plotting, e.g. --min-rssi -65.",
    )
    parser.add_argument(
        "--max-points", type=int, default=4000,
        help="Maximum points kept per (antenna, EPC) series.",
    )
    parser.add_argument(
        "--from-start", dest="from_start", action="store_true", default=True,
        help="Read the file from the beginning (default).",
    )
    parser.add_argument(
        "--from-end", dest="from_start", action="store_false",
        help="Skip existing rows; only show data appended after launch.",
    )
    parser.add_argument(
        "--list", action="store_true",
        help="List the (antenna, EPC) series found in the file, then exit.",
    )
    parser.add_argument(
        "--save", default=None, metavar="PATH",
        help="Headless: render current data to an image (PNG) and exit, no GUI window.",
    )
    parser.add_argument(
        "--numbers", dest="numbers", action="store_true", default=True,
        help="Show a live numeric readout (latest phase/RSSI/Doppler/count) next to the plots (default).",
    )
    parser.add_argument(
        "--no-numbers", dest="numbers", action="store_false",
        help="Hide the numeric readout; use full-width plots only.",
    )
    parser.add_argument(
        "--rate-window", type=float, default=2.0,
        help="Seconds used to estimate the live per-tag sampling rate (Hz). Default 2.",
    )
    return parser.parse_args()


def find_latest_tsv():
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = glob.glob(os.path.join(here, "output", "legacy_tags_*.tsv"))
    return max(candidates, key=os.path.getmtime) if candidates else None


def _to_float(text):
    try:
        return float(text)
    except (ValueError, TypeError):
        return math.nan


class TsvTailer:
    """Incrementally yields parsed rows from a growing TSV, tolerant of partial lines."""

    def __init__(self, path, from_start=True):
        self._fh = open(path, "r", encoding="utf-8", errors="replace")
        if not from_start:
            self._fh.seek(0, os.SEEK_END)
        self._buf = ""

    def read_rows(self):
        chunk = self._fh.read()
        if not chunk:
            return
        self._buf += chunk
        *lines, self._buf = self._buf.split("\n")
        for line in lines:
            line = line.rstrip("\r")
            if not line or line.startswith("local_time"):
                continue
            parts = line.split("\t")
            if len(parts) < N_COLS:
                continue
            try:
                t = float(parts[COL_ELAPSED])
                antenna = int(parts[COL_ANTENNA])
            except ValueError:
                continue
            epc = parts[COL_EPC].strip()
            yield {
                "t": t,
                "antenna": antenna,
                "epc": epc,
                "phase": _to_float(parts[COL_PHASE]),
                "rssi": _to_float(parts[COL_RSSI]),
                "doppler": _to_float(parts[COL_DOPPLER]),
                "channel": _to_float(parts[COL_CHANNEL]),
            }

    def close(self):
        try:
            self._fh.close()
        except Exception:
            pass


def series_label(antenna, epc, channel=None):
    short = epc.replace(" ", "")
    short = short[-4:] if len(short) >= 4 else short
    if channel is None or channel != channel:
        return f"ant{antenna}/{short}"
    return f"ant{antenna}/{short}/{channel:.3f}"


def autoscale_y_visible(ax, x0, x1, pad=0.05):
    """Set y-limits from only the points whose x falls within [x0, x1]."""
    ymin, ymax = np.inf, -np.inf
    for ln in ax.lines:
        xd = np.asarray(ln.get_xdata(), dtype=float)
        yd = np.asarray(ln.get_ydata(), dtype=float)
        if xd.size == 0:
            continue
        m = (xd >= x0) & (xd <= x1)
        yv = yd[m]
        yv = yv[np.isfinite(yv)]
        if yv.size:
            ymin = min(ymin, yv.min())
            ymax = max(ymax, yv.max())
    if ymin < ymax:
        margin = (ymax - ymin) * pad
        ax.set_ylim(ymin - margin, ymax + margin)
    elif np.isfinite(ymin):
        ax.set_ylim(ymin - 1.0, ymax + 1.0)


def _phase_residual(values, antiphase=False):
    values = np.asarray(values, dtype=float)
    out = np.full_like(values, np.nan, dtype=float)
    finite = np.isfinite(values)
    if not finite.any():
        return out
    vals = values[finite]
    if antiphase:
        center = 0.5 * math.atan2(np.nanmean(np.sin(2.0 * vals)), np.nanmean(np.cos(2.0 * vals)))
        out[finite] = 0.5 * np.angle(np.exp(2j * (vals - center)))
    else:
        center = math.atan2(np.nanmean(np.sin(vals)), np.nanmean(np.cos(vals)))
        out[finite] = np.angle(np.exp(1j * (vals - center)))
    return out


def phase_for_display(phase, channel, mode, unwrap_enabled):
    """Return phase values safe for plotting.

    Direct unwrapping is only valid when adjacent samples are physically
    continuous. Hopping readers, fixed-frequency phase-cluster switching, and
    multi-tag opposite-phase wraps break that assumption, so auto mode plots
    anti-phase-aware residuals relative to each channel's center.
    """
    phase = np.asarray(phase, dtype=float)
    channel = np.asarray(channel, dtype=float)
    out = phase.copy()
    finite_phase = np.isfinite(phase)
    if mode == "raw" or not unwrap_enabled:
        return out

    finite_channel = np.isfinite(channel)
    unique_channels = np.unique(channel[finite_channel])
    if mode == "unwrap":
        if finite_phase.any():
            out[finite_phase] = np.unwrap(phase[finite_phase])
        return out

    if mode in ("channel-residual", "antiphase-residual", "auto"):
        antiphase = mode in ("antiphase-residual", "auto")
        out[:] = np.nan
        if unique_channels.size == 0:
            if finite_phase.any():
                out[finite_phase] = _phase_residual(phase[finite_phase], antiphase=antiphase)
            return out
        for ch in unique_channels:
            mask = finite_phase & finite_channel & (channel == ch)
            if not mask.any():
                continue
            out[mask] = _phase_residual(phase[mask], antiphase=antiphase)
        return out

    return out


def main():
    args = parse_args()

    panels = [p.strip() for p in args.panels.split(",") if p.strip()]
    bad = [p for p in panels if p not in PANELS]
    if bad or not panels:
        print(f"Invalid --panels {args.panels!r}. Choose from: {', '.join(PANELS)}", file=sys.stderr)
        return 2

    path = args.file or find_latest_tsv()
    if not path or not os.path.exists(path):
        print(
            "No TSV file found. Run LegacyRfid first, or pass --file <path>.\n"
            "Looked in: output/legacy_tags_*.tsv",
            file=sys.stderr,
        )
        return 2

    epc_filter = args.epc.upper() if args.epc else None

    def keep(row):
        antenna = row["antenna"]
        epc = row["epc"]
        if args.antenna is not None and antenna != args.antenna:
            return False
        if epc_filter is not None and epc_filter not in epc.replace(" ", "").upper():
            return False
        if args.channel is not None:
            channel = row["channel"]
            if channel != channel or abs(channel - args.channel) > 1e-6:
                return False
        if args.min_rssi is not None:
            rssi = row["rssi"]
            if rssi != rssi or rssi < args.min_rssi:
                return False
        return True

    if args.list:
        tailer = TsvTailer(path, from_start=True)
        counts = {}
        for row in tailer.read_rows():
            if keep(row):
                if args.by_channel:
                    k = (row["antenna"], row["epc"], row["channel"])
                else:
                    k = (row["antenna"], row["epc"])
                counts[k] = counts.get(k, 0) + 1
        tailer.close()
        print(f"File: {path}")
        if not counts:
            print("No matching rows.")
            return 0
        if args.by_channel:
            print(f"{'antenna':>7}  {'EPC':<28}  {'channel':>10}  {'reads':>7}")
            for (antenna, epc, channel), n in sorted(counts.items(), key=lambda kv: -kv[1]):
                channel_text = "-" if channel != channel else f"{channel:.3f}"
                print(f"{antenna:>7}  {epc:<28}  {channel_text:>10}  {n:>7}")
        else:
            print(f"{'antenna':>7}  {'EPC':<28}  {'reads':>7}")
            for (antenna, epc), n in sorted(counts.items(), key=lambda kv: -kv[1]):
                print(f"{antenna:>7}  {epc:<28}  {n:>7}")
        return 0

    if args.save:
        plt.switch_backend("Agg")

    tailer = TsvTailer(path, from_start=args.from_start)
    show_numbers = args.numbers
    metric_names = ("phase", "rssi", "doppler", "channel")

    # Per-series rolling buffers. metrics[key][name] -> deque aligned with times[key].
    times = {}
    metrics = {}
    counts = {}        # key -> total reads (uncapped, for the readout)
    lines = {}         # (key, panel) -> Line2D
    num_texts = {}     # key -> Text in the numeric readout column
    total_reads = 0
    start_t = None     # first sample's elapsed time (anchor for fixed sweep)
    started_at = time.monotonic()

    nrows = len(panels)
    if show_numbers:
        fig = plt.figure(figsize=(14, 2.6 * nrows + 1.2))
        grid = fig.add_gridspec(nrows, 2, width_ratios=[4, 1.7])
    else:
        fig = plt.figure(figsize=(12, 2.6 * nrows + 1.2))
        grid = fig.add_gridspec(nrows, 1)

    axes = []
    for i, panel in enumerate(panels):
        ax = fig.add_subplot(grid[i, 0], sharex=(axes[0] if axes else None))
        label = PANELS[panel][1]
        if panel == "phase":
            if args.phase_mode == "raw" or not args.unwrap:
                label = "Phase wrapped (rad)"
            elif args.phase_mode in ("auto", "antiphase-residual"):
                label = "Phase anti-phase residual (rad)"
            elif args.phase_mode == "channel-residual":
                label = "Phase residual (rad)"
        ax.set_ylabel(label)
        ax.grid(True, alpha=0.3)
        if i != nrows - 1:
            ax.tick_params(labelbottom=False)
        axes.append(ax)
    axes[-1].set_xlabel("Time since capture start (s)")
    color_cycle = plt.rcParams["axes.prop_cycle"].by_key().get("color", ["C0"])

    num_ax = None
    label_width = 18 if args.by_channel else 10
    if show_numbers:
        num_ax = fig.add_subplot(grid[:, 1])
        num_ax.axis("off")
        num_ax.text(
            0.0, 1.0, f"{'series':<{label_width}}{'phase':>7}{'rssi':>6}{'dopp':>6}{'Hz':>6}{'n':>7}",
            transform=num_ax.transAxes, family="monospace", fontsize=9,
            va="top", fontweight="bold",
        )

    def fmt(v, width, decimals):
        if v != v:  # NaN
            return ("{:>%ds}" % width).format("-")
        return ("{:>%d.%df}" % (width, decimals)).format(v)

    def ensure_series(key):
        if key in times:
            return
        idx = len(times)
        times[key] = deque(maxlen=args.max_points)
        metrics[key] = {m: deque(maxlen=args.max_points) for m in metric_names}
        counts[key] = 0
        color = color_cycle[idx % len(color_cycle)]
        for ax, panel in zip(axes, panels):
            (line,) = ax.plot([], [], linewidth=1.0, color=color, label=series_label(*key))
            lines[(key, panel)] = line
        axes[0].legend(loc="upper left", fontsize=8, ncol=2)
        if show_numbers:
            num_texts[key] = num_ax.text(
                0.0, 0.93 - idx * 0.06, "", transform=num_ax.transAxes,
                family="monospace", fontsize=9, va="top", color=color,
            )

    def update(_frame):
        nonlocal total_reads, start_t
        for row in tailer.read_rows():
            if not keep(row):
                continue
            if start_t is None:
                start_t = row["t"]
            if args.by_channel:
                key = (row["antenna"], row["epc"], row["channel"])
            else:
                key = (row["antenna"], row["epc"])
            ensure_series(key)
            times[key].append(row["t"])
            for m in metric_names:
                metrics[key][m].append(row[m])
            counts[key] += 1
            total_reads += 1

        latest_t = 0.0
        agg_recent = 0          # reads within the rate window, summed over series
        rate_window = args.rate_window
        for key in times:
            if not times[key]:
                continue
            xs = np.fromiter(times[key], dtype=float)
            latest_t = max(latest_t, xs[-1])
            for panel in panels:
                ys = np.fromiter(metrics[key][panel], dtype=float)
                if panel == "phase":
                    ch = np.fromiter(metrics[key]["channel"], dtype=float)
                    ys = phase_for_display(ys, ch, args.phase_mode, args.unwrap)
                lines[(key, panel)].set_data(xs, ys)

            # Live per-tag sampling rate from the last `rate_window` seconds.
            recent = xs[xs >= xs[-1] - rate_window]
            span = recent[-1] - recent[0] if recent.size > 1 else 0.0
            hz = (recent.size - 1) / span if span > 0 else 0.0
            agg_recent += recent.size

            if show_numbers:
                num_texts[key].set_text(
                    f"{series_label(*key):<{label_width}}"
                    f"{fmt(metrics[key]['phase'][-1], 7, 2)}"
                    f"{fmt(metrics[key]['rssi'][-1], 6, 1)}"
                    f"{fmt(metrics[key]['doppler'][-1], 6, 2)}"
                    f"{fmt(hz, 6, 1)}"
                    f"{counts[key]:>7}"
                )

        if args.fixed and args.fixed > 0 and start_t is not None:
            # Fixed, non-scrolling axis. Page forward in N-second blocks (sweep).
            span = args.fixed
            page = int((latest_t - start_t) // span) if latest_t > start_t else 0
            x0 = start_t + page * span
            x1 = x0 + span
            for ax in axes:
                ax.set_xlim(x0, x1)
                autoscale_y_visible(ax, x0, x1)
        elif args.window and args.window > 0:
            x0, x1 = max(0.0, latest_t - args.window), max(args.window, latest_t)
            for ax in axes:
                ax.set_xlim(x0, x1)
                ax.relim()
                ax.autoscale_view(scalex=False, scaley=True)
        else:
            for ax in axes:
                ax.relim()
                ax.autoscale_view(scalex=True, scaley=True)

        rate_now = agg_recent / rate_window if rate_window > 0 else 0.0
        axes[0].set_title(
            f"RFID scope  |  {os.path.basename(path)}  |  "
            f"series={len(times)}  reads={total_reads}  rate~{rate_now:.0f}/s (last {rate_window:g}s)  |  "
            f"panels={'+'.join(panels)}"
        )
        arts = list(lines.values())
        if show_numbers:
            arts += list(num_texts.values())
        return arts

    if args.save:
        update(0)
        fig.tight_layout()
        fig.savefig(args.save, dpi=120)
        tailer.close()
        print(f"Saved {args.save}  (series={len(times)}, reads={total_reads})")
        return 0

    ani = animation.FuncAnimation(fig, update, interval=50, blit=False, cache_frame_data=False)
    fig.tight_layout()
    try:
        plt.show()
    finally:
        tailer.close()
        _ = ani

    # On window close: ask whether to save a snapshot. Default name matches the
    # source .tsv (legacy_tags_...tsv -> legacy_tags_...png) so data and image align.
    try:
        ans = input("\n保存当前图快照? [y/N] ").strip().lower()
    except EOFError:
        ans = ""
    if ans.startswith("y"):
        default_png = os.path.splitext(path)[0] + ".png"
        try:
            name = input(f"文件名(回车=用 {os.path.basename(default_png)}): ").strip()
        except EOFError:
            name = ""
        if not name:
            out_png = default_png
        else:
            if not name.lower().endswith(".png"):
                name += ".png"
            out_png = os.path.join(os.path.dirname(path), name)
        try:
            fig.savefig(out_png, dpi=120)
            print(f"已保存 {out_png}")
        except Exception as exc:  # noqa: BLE001
            print(f"保存失败: {exc}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
