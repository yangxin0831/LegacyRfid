"""
Compare direct body attachment vs paper-backed body attachment.

Columns:
  direct static, paper static, direct motion, paper motion
Rows:
  RSSI, raw phase, direct unwrap centered, circular phase residual
"""

from __future__ import annotations

import argparse
import csv
import math
from dataclasses import dataclass

import matplotlib.pyplot as plt
import numpy as np


@dataclass
class Series:
    t: np.ndarray
    phase: np.ndarray
    rssi: np.ndarray
    channel: np.ndarray
    doppler: np.ndarray


def clean_epc(epc: str) -> str:
    return epc.replace(" ", "").upper()


def to_float(value: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def read_series(path: str, epc_filter: str, antenna: int) -> Series:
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
            epc = raw.get("epc", "")
            if ant != antenna or wanted not in clean_epc(epc):
                continue
            phase = to_float(raw.get("phase_radians", ""))
            if not math.isfinite(t) or not math.isfinite(phase):
                continue
            rows.append(
                (
                    t,
                    phase,
                    to_float(raw.get("peak_rssi_dbm", "")),
                    to_float(raw.get("channel_mhz", "")),
                    to_float(raw.get("doppler_hz", "")),
                )
            )
    if not rows:
        raise ValueError(f"No rows matched {epc_filter} in {path}")
    rows.sort(key=lambda r: r[0])
    t0 = rows[0][0]
    return Series(
        t=np.array([r[0] - t0 for r in rows], dtype=float),
        phase=np.array([r[1] for r in rows], dtype=float),
        rssi=np.array([r[2] for r in rows], dtype=float),
        channel=np.array([r[3] for r in rows], dtype=float),
        doppler=np.array([r[4] for r in rows], dtype=float),
    )


def direct_unwrap_centered(phase: np.ndarray) -> np.ndarray:
    out = np.full_like(phase, np.nan, dtype=float)
    finite = np.isfinite(phase)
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


def finite(y: np.ndarray) -> np.ndarray:
    return y[np.isfinite(y)]


def rms(y: np.ndarray) -> float:
    y = finite(y)
    return float(np.sqrt(np.nanmean(y * y))) if y.size else math.nan


def std(y: np.ndarray) -> float:
    y = finite(y)
    return float(np.nanstd(y)) if y.size else math.nan


def mean_abs(y: np.ndarray) -> float:
    y = finite(y)
    return float(np.nanmean(np.abs(y))) if y.size else math.nan


def shared_ylim(values: list[np.ndarray], pad: float = 0.08) -> tuple[float, float]:
    chunks = [finite(v) for v in values if finite(v).size]
    if not chunks:
        return (-1, 1)
    allv = np.concatenate(chunks)
    lo = float(np.nanmin(allv))
    hi = float(np.nanmax(allv))
    if lo == hi:
        return (lo - 1, hi + 1)
    margin = (hi - lo) * pad
    return (lo - margin, hi + margin)


def plot(args: argparse.Namespace) -> None:
    columns = [
        ("Direct static", read_series(args.direct_static, args.epc, args.antenna)),
        ("Paper static", read_series(args.paper_static, args.epc, args.antenna)),
        ("Direct motion", read_series(args.direct_motion, args.epc, args.antenna)),
        ("Paper motion", read_series(args.paper_motion, args.epc, args.antenna)),
    ]
    transformed = []
    for name, series in columns:
        transformed.append(
            {
                "name": name,
                "series": series,
                "raw": series.phase,
                "direct": direct_unwrap_centered(series.phase),
                "residual": circular_residual(series.phase, series.channel),
            }
        )

    row_limits = [
        shared_ylim([x["series"].rssi for x in transformed]),
        shared_ylim([x["raw"] for x in transformed]),
        shared_ylim([x["direct"] for x in transformed]),
        shared_ylim([x["residual"] for x in transformed]),
    ]

    fig, axes = plt.subplots(4, 4, figsize=(22, 10), sharex="col")
    fig.suptitle(f"Attachment comparison | tag {args.epc} | direct body vs paper-backed body", fontsize=14)

    for col, item in enumerate(transformed):
        s = item["series"]
        raw = item["raw"]
        direct = item["direct"]
        residual = item["residual"]
        rows = [
            (s.rssi, "#2563EB", "RSSI (dBm)", f"{item['name']} RSSI | mean={np.nanmean(s.rssi):.1f}, std={std(s.rssi):.2f}"),
            (raw, "#0F766E", "Raw phase (rad)", f"Raw phase | span={np.nanmax(raw)-np.nanmin(raw):.2f}"),
            (direct, "#C2410C", "Direct unwrap (rad)", f"Direct unwrap | span={np.nanmax(direct)-np.nanmin(direct):.2f}"),
            (residual, "#7C3AED", "Residual (rad)", f"Residual | rms={rms(residual):.2f}, dop_abs={mean_abs(s.doppler):.2f}"),
        ]
        for row, (y, color, ylabel, title) in enumerate(rows):
            ax = axes[row, col]
            ax.plot(s.t, y, linewidth=1.0, color=color)
            ax.set_ylim(*row_limits[row])
            ax.set_title(title, fontsize=9)
            ax.set_ylabel(ylabel)
            ax.grid(True, alpha=0.3)
            if row == 3:
                ax.set_xlabel("Time (s)")

    fig.tight_layout()
    fig.savefig(args.output, dpi=140)
    print(f"Saved: {args.output}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--direct-static", required=True)
    parser.add_argument("--direct-motion", required=True)
    parser.add_argument("--paper-static", required=True)
    parser.add_argument("--paper-motion", required=True)
    parser.add_argument("--epc", required=True)
    parser.add_argument("--antenna", type=int, default=1)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    plot(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
