"""
Compare body-mounted RFID captures: pure static, mixed static-motion-static,
and pure motion.

The mixed capture is annotated with a motion interval, default 20-40 s.
Rows share y-limits across all three columns for direct visual comparison.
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
            if not math.isfinite(t) or not math.isfinite(phase):
                continue
            rows.append(
                (
                    t,
                    phase,
                    to_float(raw.get("peak_rssi_dbm", "")),
                    to_float(raw.get("channel_mhz", "")),
                    to_float(raw.get("doppler_hz", "")),
                    epc,
                )
            )
    if not rows:
        raise ValueError(f"No rows matched epc={epc_filter} antenna={antenna} in {path}")
    rows.sort(key=lambda r: r[0])
    epc = rows[0][5]
    t0 = rows[0][0]
    return epc, Series(
        t=np.array([r[0] - t0 for r in rows], dtype=float),
        phase=np.array([r[1] for r in rows], dtype=float),
        rssi=np.array([r[2] for r in rows], dtype=float),
        channel=np.array([r[3] for r in rows], dtype=float),
        doppler=np.array([r[4] for r in rows], dtype=float),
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


def finite_concat(values: list[np.ndarray]) -> np.ndarray:
    chunks = [v[np.isfinite(v)] for v in values if np.isfinite(v).any()]
    return np.concatenate(chunks) if chunks else np.array([], dtype=float)


def shared_ylim(values: list[np.ndarray], pad: float = 0.08) -> tuple[float, float]:
    finite = finite_concat(values)
    if finite.size == 0:
        return (-1.0, 1.0)
    lo = float(np.nanmin(finite))
    hi = float(np.nanmax(finite))
    if lo == hi:
        return (lo - 1.0, hi + 1.0)
    margin = (hi - lo) * pad
    return (lo - margin, hi + margin)


def rms(y: np.ndarray) -> float:
    y = y[np.isfinite(y)]
    return float(np.sqrt(np.nanmean(y * y))) if y.size else math.nan


def std(y: np.ndarray) -> float:
    y = y[np.isfinite(y)]
    return float(np.nanstd(y)) if y.size else math.nan


def segment_stats(series: Series, y: np.ndarray, start: float, end: float) -> tuple[int, float, float, float]:
    mask = (series.t >= start) & (series.t < end)
    return (
        int(np.sum(mask)),
        std(series.rssi[mask]),
        float(np.nanmean(np.abs(series.doppler[mask]))) if np.any(mask) else math.nan,
        rms(y[mask]),
    )


def plot(static_file: str, mixed_file: str, motion_file: str, epc: str, antenna: int, motion_start: float, motion_end: float, output: str) -> None:
    epc_static, static = read_series(static_file, epc, antenna)
    _, mixed = read_series(mixed_file, epc, antenna)
    _, motion = read_series(motion_file, epc, antenna)
    tail = short_epc(epc_static)

    items = []
    for name, series in [
        ("Pure static", static),
        ("20s static | 20s motion | 20s static", mixed),
        ("Pure motion", motion),
    ]:
        items.append(
            {
                "name": name,
                "series": series,
                "raw": series.phase,
                "direct": direct_unwrap_centered(series.phase),
                "residual": circular_residual(series.phase, series.channel),
            }
        )

    row_limits = [
        shared_ylim([x["series"].rssi for x in items]),
        shared_ylim([x["raw"] for x in items]),
        shared_ylim([x["direct"] for x in items]),
        shared_ylim([x["residual"] for x in items]),
    ]

    fig, axes = plt.subplots(4, 3, figsize=(18, 10), sharex="col")
    fig.suptitle(f"Body-mounted RFID comparison | ant{antenna}/{tail} | mixed motion interval {motion_start:g}-{motion_end:g}s", fontsize=13)

    for col, item in enumerate(items):
        name = item["name"]
        series = item["series"]
        raw = item["raw"]
        direct = item["direct"]
        residual = item["residual"]
        is_mixed = col == 1

        plots = [
            (series.rssi, "#2563EB", "RSSI (dBm)", f"{name} RSSI | std={std(series.rssi):.2f} dB"),
            (raw, "#0F766E", "Raw phase (rad)", f"Raw wrapped phase | span={np.nanmax(raw)-np.nanmin(raw):.2f} rad"),
            (direct, "#C2410C", "Direct unwrap (rad)", f"Direct unwrap centered | span={np.nanmax(direct)-np.nanmin(direct):.2f} rad"),
            (residual, "#7C3AED", "Residual (rad)", f"Circular residual | rms={rms(residual):.2f} rad"),
        ]
        for row, (y, color, ylabel, title) in enumerate(plots):
            ax = axes[row, col]
            ax.plot(series.t, y, linewidth=1.0, color=color)
            if is_mixed:
                ax.axvspan(motion_start, motion_end, color="#FCA5A5", alpha=0.28, label="motion interval" if row == 0 else None)
                ax.axvline(motion_start, color="#DC2626", linewidth=0.9, linestyle="--")
                ax.axvline(motion_end, color="#DC2626", linewidth=0.9, linestyle="--")
                if row == 0:
                    ax.legend(loc="upper right", fontsize=8)
            ax.set_ylim(*row_limits[row])
            ax.set_title(title, fontsize=9)
            ax.set_ylabel(ylabel)
            ax.grid(True, alpha=0.3)
            if row == 3:
                ax.set_xlabel("Time (s)")

    # Print segment metrics for the mixed capture into the lower center title area.
    mixed_res = items[1]["residual"]
    segs = [
        ("static 0-20", 0, motion_start),
        ("motion 20-40", motion_start, motion_end),
        ("static 40-60", motion_end, 60),
    ]
    print(f"Saved: {output}")
    print(f"tag={tail}")
    for label, start, end in segs:
        n, rssi_sd, dop_abs, phase_rms = segment_stats(mixed, mixed_res, start, end)
        print(f"{label}: n={n} rssi_std={rssi_sd:.4g} doppler_abs={dop_abs:.4g} phase_residual_rms={phase_rms:.4g}")

    fig.tight_layout()
    fig.savefig(output, dpi=140)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--static-file", required=True)
    parser.add_argument("--mixed-file", required=True)
    parser.add_argument("--motion-file", required=True)
    parser.add_argument("--epc", required=True)
    parser.add_argument("--antenna", type=int, default=1)
    parser.add_argument("--motion-start", type=float, default=20.0)
    parser.add_argument("--motion-end", type=float, default=40.0)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    plot(
        args.static_file,
        args.mixed_file,
        args.motion_file,
        args.epc,
        args.antenna,
        args.motion_start,
        args.motion_end,
        args.output,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
