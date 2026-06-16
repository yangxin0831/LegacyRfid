"""
Plot raw phase, wrong direct unwrap, and channel-aware phase residual.

This is a proof/debug figure for US/FCC hopping captures. Directly unwrapping
all channels as one sequence should create artificial drift. The corrected path
centers phase inside each RF channel and keeps only static/motion residuals.
"""

from __future__ import annotations

import argparse
import csv
import glob
import math
import os
import sys

import matplotlib.pyplot as plt
import numpy as np


COL_ELAPSED = "elapsed_seconds"
COL_ANTENNA = "antenna_port"
COL_EPC = "epc"
COL_PHASE = "phase_radians"
COL_RSSI = "peak_rssi_dbm"
COL_DOPPLER = "doppler_hz"
COL_CHANNEL = "channel_mhz"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compare raw phase, wrong direct unwrap, and corrected channel-aware residual."
    )
    parser.add_argument("--file", default=None, help="Input TSV. Default: newest output/legacy_tags_*.tsv.")
    parser.add_argument("--epc", default=None, help="EPC substring. Default: first tag in file.")
    parser.add_argument("--antenna", type=int, default=1, help="Antenna port. Default: 1.")
    parser.add_argument("--last-sec", type=float, default=0.0, help="Only plot last N seconds. Default: all.")
    parser.add_argument("--output", default=None, help="Output PNG path.")
    return parser.parse_args()


def find_latest_tsv() -> str | None:
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = glob.glob(os.path.join(here, "output", "legacy_tags_*.tsv"))
    return max(candidates, key=os.path.getmtime) if candidates else None


def clean_epc(epc: str) -> str:
    return epc.replace(" ", "").upper()


def short_epc(epc: str) -> str:
    compact = clean_epc(epc)
    return compact[-4:] if len(compact) >= 4 else compact


def to_float(value: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def read_rows(path: str, antenna: int) -> list[dict]:
    rows: list[dict] = []
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        for raw in reader:
            try:
                ant = int(raw.get(COL_ANTENNA, ""))
                t = float(raw.get(COL_ELAPSED, ""))
            except ValueError:
                continue
            if ant != antenna:
                continue
            epc = raw.get(COL_EPC, "").strip()
            phase = to_float(raw.get(COL_PHASE, ""))
            channel = to_float(raw.get(COL_CHANNEL, ""))
            if not epc or not math.isfinite(t) or not math.isfinite(phase):
                continue
            rows.append(
                {
                    "t": t,
                    "antenna": ant,
                    "epc": epc,
                    "phase": phase,
                    "rssi": to_float(raw.get(COL_RSSI, "")),
                    "doppler": to_float(raw.get(COL_DOPPLER, "")),
                    "channel": channel,
                }
            )
    rows.sort(key=lambda r: r["t"])
    return rows


def select_tag(rows: list[dict], epc_filter: str | None) -> tuple[str, list[dict]]:
    if epc_filter:
        wanted = clean_epc(epc_filter)
        selected = [r for r in rows if wanted in clean_epc(r["epc"])]
        if not selected:
            raise ValueError(f"No rows matched EPC substring: {epc_filter}")
        return selected[0]["epc"], selected
    if not rows:
        raise ValueError("No rows available.")
    epc = rows[0]["epc"]
    return epc, [r for r in rows if r["epc"] == epc]


def channel_residual(phase: np.ndarray, channel: np.ndarray) -> np.ndarray:
    out = np.full_like(phase, np.nan, dtype=float)
    finite = np.isfinite(phase) & np.isfinite(channel)
    for ch in np.unique(channel[finite]):
        mask = finite & (channel == ch)
        values = phase[mask]
        center = math.atan2(float(np.nanmean(np.sin(values))), float(np.nanmean(np.cos(values))))
        out[mask] = np.angle(np.exp(1j * (values - center)))
    return out


def weighted_channel_rms(residual: np.ndarray, channel: np.ndarray) -> float:
    finite = np.isfinite(residual) & np.isfinite(channel)
    values = []
    weights = []
    for ch in np.unique(channel[finite]):
        group = residual[finite & (channel == ch)]
        if group.size == 0:
            continue
        values.append(float(np.sqrt(np.nanmean(group * group))))
        weights.append(group.size)
    if not values:
        return math.nan
    return float(np.average(np.asarray(values), weights=np.asarray(weights)))


def stats(values: np.ndarray) -> tuple[float, float, float]:
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return math.nan, math.nan, math.nan
    rms = float(np.sqrt(np.nanmean(finite * finite)))
    span = float(np.nanmax(finite) - np.nanmin(finite))
    p95 = float(np.nanpercentile(np.abs(finite), 95))
    return rms, span, p95


def main() -> int:
    args = parse_args()
    path = args.file or find_latest_tsv()
    if not path:
        print("Error: no TSV file found.", file=sys.stderr)
        return 2

    rows = read_rows(path, args.antenna)
    epc, rows = select_tag(rows, args.epc)
    if args.last_sec > 0 and rows:
        t1 = rows[-1]["t"]
        rows = [r for r in rows if r["t"] >= t1 - args.last_sec]
    if len(rows) < 2:
        print("Error: not enough rows after filters.", file=sys.stderr)
        return 2

    t = np.array([r["t"] for r in rows], dtype=float)
    phase = np.array([r["phase"] for r in rows], dtype=float)
    channel = np.array([r["channel"] for r in rows], dtype=float)
    direct = np.unwrap(phase)
    direct_zeroed = direct - np.nanmedian(direct)
    corrected = channel_residual(phase, channel)
    corrected_weighted_rms = weighted_channel_rms(corrected, channel)

    raw_rms, raw_span, raw_p95 = stats(phase - np.nanmedian(phase))
    direct_rms, direct_span, direct_p95 = stats(direct_zeroed)
    corr_rms, corr_span, corr_p95 = stats(corrected)
    channels = np.unique(channel[np.isfinite(channel)])

    out = args.output
    if not out:
        base, _ = os.path.splitext(path)
        out = f"{base}_unwrap_compare_{short_epc(epc)}.png"

    if channels.size <= 1:
        fig, axes = plt.subplots(2, 1, figsize=(13, 6), sharex=True)
        fig.suptitle(
            f"Fixed-frequency unwrap comparison | {os.path.basename(path)} | "
            f"ant{args.antenna}/{short_epc(epc)} | channel={channels[0]:.3f} MHz reads={len(rows)}",
            fontsize=12,
        )
        axes[0].plot(t, phase, color="#2563EB", linewidth=1.0)
        axes[0].set_ylabel("Raw phase\n[0, 2pi)")
        axes[0].set_title(f"Raw wrapped phase: span={raw_span:.2f} rad, p95={raw_p95:.2f} rad")
        axes[0].grid(True, alpha=0.3)

        axes[1].plot(t, direct_zeroed, color="#C2410C", linewidth=1.0)
        axes[1].set_ylabel("Direct unwrap\ncentered (rad)")
        axes[1].set_xlabel("Time since capture start (s)")
        axes[1].set_title(
            f"Direct unwrap (valid only for continuous phase): span={direct_span:.2f} rad, rms={direct_rms:.2f} rad"
        )
        axes[1].grid(True, alpha=0.3)
    else:
        fig, axes = plt.subplots(3, 1, figsize=(13, 8), sharex=True)
        fig.suptitle(
            f"Unwrap / hopping proof | {os.path.basename(path)} | ant{args.antenna}/{short_epc(epc)} | "
            f"channels={channels.size} reads={len(rows)}",
            fontsize=12,
        )

        sc = axes[0].scatter(t, phase, c=channel, s=9, cmap="turbo")
        axes[0].set_ylabel("Raw phase\n[0, 2pi)")
        axes[0].set_title(f"Raw wrapped phase: span={raw_span:.2f} rad, p95={raw_p95:.2f} rad")
        axes[0].grid(True, alpha=0.3)
        cbar = fig.colorbar(sc, ax=axes[0], pad=0.01)
        cbar.set_label("channel MHz")

        axes[1].plot(t, direct_zeroed, color="#C2410C", linewidth=1.0)
        axes[1].set_ylabel("Wrong direct\nunwrap (rad)")
        axes[1].set_title(
            f"Wrong: direct unwrap across all channels creates artificial drift | "
            f"span={direct_span:.2f} rad, rms={direct_rms:.2f} rad"
        )
        axes[1].grid(True, alpha=0.3)

        axes[2].scatter(t, corrected, c=channel, s=9, cmap="turbo")
        axes[2].set_ylabel("Corrected\nresidual (rad)")
        axes[2].set_xlabel("Time since capture start (s)")
        axes[2].set_title(
            f"Correct: channel-aware circular residual | span={corr_span:.2f} rad, "
            f"pooled_rms={corr_rms:.2f} rad, weighted_channel_rms={corrected_weighted_rms:.2f} rad"
        )
        axes[2].grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(out, dpi=140)
    print(f"Saved: {out}")
    print(f"tag={short_epc(epc)} channels={channels.size} reads={len(rows)}")
    print(f"raw_span_rad={raw_span:.6g} raw_p95_abs_rad={raw_p95:.6g}")
    print(f"wrong_direct_unwrap_span_rad={direct_span:.6g} wrong_direct_unwrap_rms_rad={direct_rms:.6g}")
    print(f"corrected_residual_span_rad={corr_span:.6g} corrected_residual_rms_rad={corr_rms:.6g} corrected_weighted_channel_rms_rad={corrected_weighted_rms:.6g} corrected_residual_p95_abs_rad={corr_p95:.6g}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
