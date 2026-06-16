from __future__ import annotations

import argparse
import csv
import glob
import math
import os
import time
from collections import defaultdict, deque
from pathlib import Path

import matplotlib.animation as animation
import matplotlib.pyplot as plt
import numpy as np

from rfid_phasehop import PROCESSED_FIELDS, process_rows, short_epc, summarize_processed, to_float, write_tsv


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Tail LegacyRfid raw TSV, apply MATLAB-style phase-hop processing, save processed TSV, and plot live before/after."
    )
    parser.add_argument("--file", default=None, help="Raw TSV to follow. Default: newest output/legacy_tags_*.tsv.")
    parser.add_argument("--output", default=None, help="Processed TSV. Default: <raw>_phasehop.tsv.")
    parser.add_argument("--summary", default=None, help="Summary TSV. Default: <processed>_summary.tsv.")
    parser.add_argument("--criterion", type=float, default=2.5, help="MATLAB phase-hop threshold in rad. Default: 2.5.")
    parser.add_argument("--window", type=float, default=20.0, help="Rolling plot window seconds. Use 0 for all data.")
    parser.add_argument("--antenna", type=int, default=None, help="Only include this antenna port.")
    parser.add_argument("--epc", default=None, help="Only include EPCs containing this substring.")
    parser.add_argument("--reader-profile", choices=("auto", "us", "hk"), default="auto", help="Metadata only; processing always groups by channel.")
    parser.add_argument("--min-rssi", type=float, default=None, help="Drop reads below this RSSI before processing.")
    parser.add_argument("--max-points", type=int, default=5000, help="Max plotted rows per series.")
    parser.add_argument("--save-plot", default=None, help="Save one image and exit after reading current file.")
    parser.add_argument("--poll", type=float, default=0.25, help="File polling interval seconds.")
    return parser.parse_args()


def find_latest_tsv() -> str | None:
    here = Path(__file__).resolve().parent
    candidates = glob.glob(str(here / "output" / "legacy_tags_*.tsv"))
    candidates = [c for c in candidates if not c.endswith("_phasehop.tsv")]
    return max(candidates, key=os.path.getmtime) if candidates else None


class TsvFollower:
    def __init__(self, path: str):
        self.path = path
        self.fh = open(path, "r", encoding="utf-8", errors="replace", newline="")
        self.header: list[str] | None = None
        self.buf = ""

    def read_rows(self) -> list[dict]:
        chunk = self.fh.read()
        if not chunk:
            return []
        self.buf += chunk
        *lines, self.buf = self.buf.split("\n")
        out = []
        for line in lines:
            line = line.rstrip("\r")
            if not line:
                continue
            parts = line.split("\t")
            if self.header is None:
                if "elapsed_seconds" in parts and "phase_radians" in parts:
                    self.header = parts
                continue
            if len(parts) < len(self.header):
                continue
            row = dict(zip(self.header, parts))
            out.append(row)
        return out

    def close(self) -> None:
        self.fh.close()


def keep_row(row: dict, args: argparse.Namespace) -> bool:
    if args.antenna is not None:
        try:
            if int(row.get("antenna_port", "")) != args.antenna:
                return False
        except ValueError:
            return False
    if args.epc:
        compact = row.get("epc", "").replace(" ", "").upper()
        if args.epc.replace(" ", "").upper() not in compact:
            return False
    if args.min_rssi is not None:
        rssi = to_float(row.get("peak_rssi_dbm"))
        if not math.isfinite(rssi) or rssi < args.min_rssi:
            return False
    return bool(row.get("epc"))


def series_label(row: dict) -> str:
    ant = row.get("antenna_port", "?")
    epc = short_epc(row.get("epc", ""))
    return f"ant{ant}/{epc}"


def finite(values) -> np.ndarray:
    arr = np.asarray([to_float(v) for v in values], dtype=float)
    return arr[np.isfinite(arr)]


def rms(values) -> float:
    arr = finite(values)
    return float(np.sqrt(np.nanmean(arr * arr))) if arr.size else math.nan


def std(values) -> float:
    arr = finite(values)
    return float(np.nanstd(arr)) if arr.size else math.nan


def mean_abs(values) -> float:
    arr = finite(values)
    return float(np.nanmean(np.abs(arr))) if arr.size else math.nan


def phase_display_residual(phase_values, channel_values) -> np.ndarray:
    """Fold wrapped and opposite-phase samples for stable multi-tag plots."""
    phase = np.asarray(phase_values, dtype=float)
    channel = np.asarray(channel_values, dtype=float)
    out = np.full_like(phase, np.nan, dtype=float)
    finite_phase = np.isfinite(phase)
    finite_channel = np.isfinite(channel)
    unique_channels = np.unique(channel[finite_channel])

    def fold(mask):
        vals = phase[mask]
        if not vals.size:
            return
        center = 0.5 * math.atan2(float(np.nanmean(np.sin(2.0 * vals))), float(np.nanmean(np.cos(2.0 * vals))))
        out[mask] = 0.5 * np.angle(np.exp(2j * (vals - center)))

    if unique_channels.size:
        for ch in unique_channels:
            fold(finite_phase & finite_channel & (channel == ch))
    else:
        fold(finite_phase)
    return out


def write_summary(path: str, rows: list[dict]) -> None:
    summary = summarize_processed(rows)
    if not summary:
        return
    fields = list(summary[0].keys())
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(summary)


def main() -> int:
    args = parse_args()
    raw_path = args.file or find_latest_tsv()
    if not raw_path:
        print("No raw legacy_tags_*.tsv found.")
        return 2
    raw_path = str(Path(raw_path).resolve())
    processed_path = args.output or str(Path(raw_path).with_name(Path(raw_path).stem + "_phasehop.tsv"))
    summary_path = args.summary or str(Path(processed_path).with_name(Path(processed_path).stem + "_summary.tsv"))

    print(f"Raw TSV       : {raw_path}")
    print(f"Processed TSV : {processed_path}")
    print(f"Summary TSV   : {summary_path}")
    print(f"Phase-hop     : MATLAB-style criterion={args.criterion:g} rad; grouped by antenna+EPC+channel")

    follower = TsvFollower(raw_path)
    all_rows: list[dict] = []
    plotted: dict[str, dict[str, deque]] = defaultdict(
        lambda: {
            "t": deque(maxlen=args.max_points),
            "raw": deque(maxlen=args.max_points),
            "processed": deque(maxlen=args.max_points),
            "raw_res": deque(maxlen=args.max_points),
            "proc_res": deque(maxlen=args.max_points),
            "rssi": deque(maxlen=args.max_points),
            "doppler": deque(maxlen=args.max_points),
            "channel": deque(maxlen=args.max_points),
        }
    )

    fig, axes = plt.subplots(4, 1, figsize=(12, 10), sharex=True)
    colors = plt.rcParams["axes.prop_cycle"].by_key().get("color", ["C0", "C1", "C2", "C3"])
    lines = {}

    axes[0].set_ylabel("Raw phase (rad)")
    axes[1].set_ylabel("Processed residual (rad)")
    axes[2].set_ylabel("RSSI (dBm)")
    axes[3].set_ylabel("Doppler (Hz)")
    axes[3].set_xlabel("Time since capture start (s)")
    for ax in axes:
        ax.grid(True, alpha=0.3)

    def rebuild_processed():
        processed = process_rows(all_rows, criterion=args.criterion, by_channel=True)
        write_tsv(processed_path, processed, PROCESSED_FIELDS)
        write_summary(summary_path, processed)
        return processed

    def refresh_plot(processed):
        plotted.clear()
        for row in processed:
            key = series_label(row)
            plotted[key]["t"].append(to_float(row.get("elapsed_seconds")))
            plotted[key]["raw"].append(to_float(row.get("phase_radians")))
            plotted[key]["processed"].append(to_float(row.get("phase_processed_radians")))
            plotted[key]["raw_res"].append(to_float(row.get("phase_raw_residual_radians")))
            plotted[key]["proc_res"].append(to_float(row.get("phase_processed_residual_radians")))
            plotted[key]["rssi"].append(to_float(row.get("peak_rssi_dbm")))
            plotted[key]["doppler"].append(to_float(row.get("doppler_hz")))
            plotted[key]["channel"].append(to_float(row.get("channel_mhz")))

        for idx, (key, data) in enumerate(sorted(plotted.items())):
            color = colors[idx % len(colors)]
            if key not in lines:
                lines[key] = [
                    axes[0].plot([], [], color=color, linewidth=1.0, label=key)[0],
                    axes[1].plot([], [], color=color, linewidth=1.0, label=key)[0],
                    axes[2].plot([], [], color=color, linewidth=1.0, label=key)[0],
                    axes[3].plot([], [], color=color, linewidth=1.0, label=key)[0],
                ]
                axes[0].legend(loc="upper left", fontsize=8, ncol=2)
            x = np.asarray(data["t"], dtype=float)
            for line, name in zip(lines[key], ("raw", "processed", "rssi", "doppler")):
                y = np.asarray(data[name], dtype=float)
                if name == "processed":
                    y = phase_display_residual(y, data["channel"])
                line.set_data(x, y)

        latest = max((max(data["t"]) for data in plotted.values() if data["t"]), default=0.0)
        if args.window > 0:
            x0 = max(0.0, latest - args.window)
            x1 = max(args.window, latest)
            for ax in axes:
                ax.set_xlim(x0, x1)
        for ax in axes:
            ax.relim()
            ax.autoscale_view(scalex=args.window <= 0, scaley=True)

        tail = ""
        if processed:
            tail_rows = processed[-min(1000, len(processed)) :]
            tail = (
                f" | raw_rms={rms(row.get('phase_raw_residual_radians') for row in tail_rows):.3f} rad"
                f" processed_rms={rms(row.get('phase_processed_residual_radians') for row in tail_rows):.3f} rad"
                f" rssi_std={std(row.get('peak_rssi_dbm') for row in tail_rows):.2f} dB"
                f" dopp_abs={mean_abs(row.get('doppler_hz') for row in tail_rows):.2f} Hz"
            )
        axes[0].set_title(f"{Path(raw_path).name} | rows={len(processed)} | series={len(plotted)}{tail}")

    def update(_frame):
        new_rows = [r for r in follower.read_rows() if keep_row(r, args)]
        if new_rows:
            all_rows.extend(new_rows)
        if new_rows or args.save_plot:
            processed = rebuild_processed()
            refresh_plot(processed)
        return [line for group in lines.values() for line in group]

    if args.save_plot:
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            new_rows = [r for r in follower.read_rows() if keep_row(r, args)]
            if new_rows:
                all_rows.extend(new_rows)
            time.sleep(args.poll)
        processed = rebuild_processed()
        refresh_plot(processed)
        fig.tight_layout()
        fig.savefig(args.save_plot, dpi=140)
        print(f"Saved plot: {args.save_plot}")
        follower.close()
        return 0

    ani = animation.FuncAnimation(fig, update, interval=max(50, int(args.poll * 1000)), blit=False, cache_frame_data=False)
    fig.tight_layout()
    try:
        plt.show()
    finally:
        if all_rows:
            processed = rebuild_processed()
            print(f"Saved processed rows: {len(processed)}")
        follower.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
