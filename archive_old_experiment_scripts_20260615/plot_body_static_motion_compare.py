"""
Plot body-mounted static vs motion RFID RSSI/phase comparisons.

For each tag, this draws static and motion captures side-by-side with:
  1) RSSI
  2) raw wrapped phase
  3) direct unwrap, centered
  4) circular phase residual used by baseline analysis
"""

from __future__ import annotations

import argparse
import csv
import math
import os
from dataclasses import dataclass

import matplotlib.pyplot as plt
import numpy as np


@dataclass
class Series:
    t: np.ndarray
    phase: np.ndarray
    rssi: np.ndarray
    channel: np.ndarray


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


def read_series(path: str, epc_filter: str, antenna: int) -> tuple[str, Series]:
    rows = []
    wanted = clean_epc(epc_filter)
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        for raw in reader:
            try:
                ant = int(raw.get("antenna_port", ""))
                t = float(raw.get("elapsed_seconds", ""))
            except ValueError:
                continue
            epc = raw.get("epc", "").strip()
            if ant != antenna or wanted not in clean_epc(epc):
                continue
            phase = to_float(raw.get("phase_radians", ""))
            rssi = to_float(raw.get("peak_rssi_dbm", ""))
            channel = to_float(raw.get("channel_mhz", ""))
            if not math.isfinite(t) or not math.isfinite(phase):
                continue
            rows.append((t, phase, rssi, channel, epc))
    if not rows:
        raise ValueError(f"No rows matched epc={epc_filter} antenna={antenna} in {path}")
    rows.sort(key=lambda r: r[0])
    epc = rows[0][4]
    t0 = rows[0][0]
    return epc, Series(
        t=np.array([r[0] - t0 for r in rows], dtype=float),
        phase=np.array([r[1] for r in rows], dtype=float),
        rssi=np.array([r[2] for r in rows], dtype=float),
        channel=np.array([r[3] for r in rows], dtype=float),
    )


def direct_unwrap_centered(phase: np.ndarray) -> np.ndarray:
    finite = np.isfinite(phase)
    out = np.full_like(phase, np.nan, dtype=float)
    if finite.any():
        y = np.unwrap(phase[finite])
        out[finite] = y - np.nanmedian(y)
    return out


def circular_residual(phase: np.ndarray, channel: np.ndarray) -> np.ndarray:
    out = np.full_like(phase, np.nan, dtype=float)
    finite = np.isfinite(phase) & np.isfinite(channel)
    channels = np.unique(channel[finite])
    if channels.size == 0:
        finite = np.isfinite(phase)
        values = phase[finite]
        center = math.atan2(float(np.nanmean(np.sin(values))), float(np.nanmean(np.cos(values))))
        out[finite] = np.angle(np.exp(1j * (values - center)))
        return out
    for ch in channels:
        mask = finite & (channel == ch)
        values = phase[mask]
        center = math.atan2(float(np.nanmean(np.sin(values))), float(np.nanmean(np.cos(values))))
        out[mask] = np.angle(np.exp(1j * (values - center)))
    return out


def rms(y: np.ndarray) -> float:
    y = y[np.isfinite(y)]
    if y.size == 0:
        return math.nan
    return float(np.sqrt(np.nanmean(y * y)))


def std(y: np.ndarray) -> float:
    y = y[np.isfinite(y)]
    if y.size == 0:
        return math.nan
    return float(np.nanstd(y))


def plot_tag(static_path: str, motion_path: str, epc_filter: str, antenna: int, output: str) -> None:
    epc_s, s = read_series(static_path, epc_filter, antenna)
    epc_m, m = read_series(motion_path, epc_filter, antenna)
    tail = short_epc(epc_s or epc_m)

    data = [
        ("Static", s),
        ("Arm swing", m),
    ]
    transformed = []
    for name, series in data:
        transformed.append(
            {
                "name": name,
                "series": series,
                "raw": series.phase,
                "direct": direct_unwrap_centered(series.phase),
                "residual": circular_residual(series.phase, series.channel),
            }
        )

    def shared_ylim(values, pad=0.08):
        finite = np.concatenate([v[np.isfinite(v)] for v in values if np.isfinite(v).any()])
        if finite.size == 0:
            return (-1.0, 1.0)
        lo = float(np.nanmin(finite))
        hi = float(np.nanmax(finite))
        if lo == hi:
            return (lo - 1.0, hi + 1.0)
        margin = (hi - lo) * pad
        return (lo - margin, hi + margin)

    row_limits = [
        shared_ylim([item["series"].rssi for item in transformed]),
        shared_ylim([item["raw"] for item in transformed]),
        shared_ylim([item["direct"] for item in transformed]),
        shared_ylim([item["residual"] for item in transformed]),
    ]

    fig, axes = plt.subplots(4, 2, figsize=(15, 10), sharex="col")
    fig.suptitle(f"Body-mounted RFID static vs motion | ant{antenna}/{tail}", fontsize=13)

    for col, item in enumerate(transformed):
        name = item["name"]
        series = item["series"]
        raw = item["raw"]
        direct = item["direct"]
        residual = item["residual"]
        axes[0, col].plot(series.t, series.rssi, linewidth=1.0, color="#2563EB")
        axes[0, col].set_title(
            f"{name} RSSI | mean={np.nanmean(series.rssi):.1f} dBm, std={std(series.rssi):.2f} dB"
        )
        axes[0, col].set_ylabel("RSSI (dBm)")

        axes[1, col].plot(series.t, raw, linewidth=1.0, color="#0F766E")
        axes[1, col].set_title(f"Raw wrapped phase [0,2pi] | span={np.nanmax(raw)-np.nanmin(raw):.2f} rad")
        axes[1, col].set_ylabel("Raw phase (rad)")

        axes[2, col].plot(series.t, direct, linewidth=1.0, color="#C2410C")
        axes[2, col].set_title(
            f"Direct unwrap centered | span={np.nanmax(direct)-np.nanmin(direct):.2f} rad, rms={rms(direct):.2f}"
        )
        axes[2, col].set_ylabel("Unwrap (rad)")

        axes[3, col].plot(series.t, residual, linewidth=1.0, color="#7C3AED")
        axes[3, col].set_title(f"Circular phase residual | rms={rms(residual):.2f} rad")
        axes[3, col].set_ylabel("Residual (rad)")
        axes[3, col].set_xlabel("Time (s)")

        for row in range(4):
            axes[row, col].grid(True, alpha=0.3)
            axes[row, col].set_ylim(*row_limits[row])

    fig.tight_layout()
    fig.savefig(output, dpi=140)
    print(f"Saved: {output}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--static-file", required=True)
    parser.add_argument("--motion-file", required=True)
    parser.add_argument("--epc", required=True)
    parser.add_argument("--antenna", type=int, default=1)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    plot_tag(args.static_file, args.motion_file, args.epc, args.antenna, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
