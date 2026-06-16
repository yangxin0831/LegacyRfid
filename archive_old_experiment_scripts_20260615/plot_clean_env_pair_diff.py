"""
Pairwise RFID tag differencing for two clean-environment captures.

The script aligns two tags by nearest timestamp and computes:
  - circular phase difference: angle(exp(1j * (target - reference)))
  - centered circular phase-difference residual
  - RSSI difference
  - Doppler difference
"""

from __future__ import annotations

import argparse
import csv
import math
from dataclasses import dataclass

import matplotlib.pyplot as plt
import numpy as np


@dataclass
class TagSeries:
    t: np.ndarray
    phase: np.ndarray
    rssi: np.ndarray
    doppler: np.ndarray
    channel: np.ndarray


@dataclass
class DiffSeries:
    t: np.ndarray
    phase_diff: np.ndarray
    phase_diff_residual: np.ndarray
    rssi_diff: np.ndarray
    doppler_diff: np.ndarray
    target_rssi: np.ndarray
    reference_rssi: np.ndarray
    target_doppler: np.ndarray
    reference_doppler: np.ndarray
    dt_abs: np.ndarray


def clean_epc(epc: str) -> str:
    return epc.replace(" ", "").upper()


def to_float(value: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def read_tag(path: str, epc_filter: str, antenna: int) -> TagSeries:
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
                    to_float(raw.get("doppler_hz", "")),
                    to_float(raw.get("channel_mhz", "")),
                )
            )
    if not rows:
        raise ValueError(f"No rows matched tag {epc_filter} in {path}")
    rows.sort(key=lambda r: r[0])
    t0 = rows[0][0]
    return TagSeries(
        t=np.array([r[0] - t0 for r in rows], dtype=float),
        phase=np.array([r[1] for r in rows], dtype=float),
        rssi=np.array([r[2] for r in rows], dtype=float),
        doppler=np.array([r[3] for r in rows], dtype=float),
        channel=np.array([r[4] for r in rows], dtype=float),
    )


def circular_residual(values: np.ndarray) -> np.ndarray:
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return np.full_like(values, np.nan, dtype=float)
    center = math.atan2(float(np.nanmean(np.sin(finite))), float(np.nanmean(np.cos(finite))))
    return np.angle(np.exp(1j * (values - center)))


def align_and_diff(target: TagSeries, reference: TagSeries, max_dt: float) -> DiffSeries:
    pairs = []
    j = 0
    for i, t in enumerate(target.t):
        while j + 1 < reference.t.size and abs(reference.t[j + 1] - t) <= abs(reference.t[j] - t):
            j += 1
        dt = abs(reference.t[j] - t)
        if dt > max_dt:
            continue
        tc = target.channel[i]
        rc = reference.channel[j]
        if math.isfinite(tc) and math.isfinite(rc) and abs(tc - rc) > 1e-6:
            continue
        pairs.append((i, j, dt))
    if not pairs:
        raise ValueError("No aligned target/reference pairs. Increase --max-dt.")

    ti = np.array([p[0] for p in pairs], dtype=int)
    ri = np.array([p[1] for p in pairs], dtype=int)
    phase_diff = np.angle(np.exp(1j * (target.phase[ti] - reference.phase[ri])))
    return DiffSeries(
        t=target.t[ti],
        phase_diff=phase_diff,
        phase_diff_residual=circular_residual(phase_diff),
        rssi_diff=target.rssi[ti] - reference.rssi[ri],
        doppler_diff=target.doppler[ti] - reference.doppler[ri],
        target_rssi=target.rssi[ti],
        reference_rssi=reference.rssi[ri],
        target_doppler=target.doppler[ti],
        reference_doppler=reference.doppler[ri],
        dt_abs=np.array([p[2] for p in pairs], dtype=float),
    )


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
        return (-1.0, 1.0)
    allv = np.concatenate(chunks)
    lo = float(np.nanmin(allv))
    hi = float(np.nanmax(allv))
    if lo == hi:
        return (lo - 1.0, hi + 1.0)
    margin = (hi - lo) * pad
    return (lo - margin, hi + margin)


def summarize(condition: str, diff: DiffSeries, target: str, reference: str) -> dict:
    return {
        "condition": condition,
        "target": target,
        "reference": reference,
        "pairs": int(diff.t.size),
        "mean_dt_ms": round(float(np.nanmean(diff.dt_abs) * 1000.0), 3),
        "phase_diff_rms_rad": round(rms(diff.phase_diff_residual), 4),
        "rssi_diff_std_db": round(std(diff.rssi_diff), 4),
        "doppler_diff_abs_mean_hz": round(mean_abs(diff.doppler_diff), 4),
        "target_rssi_std_db": round(std(diff.target_rssi), 4),
        "reference_rssi_std_db": round(std(diff.reference_rssi), 4),
        "target_doppler_abs_mean_hz": round(mean_abs(diff.target_doppler), 4),
        "reference_doppler_abs_mean_hz": round(mean_abs(diff.reference_doppler), 4),
    }


def write_summary(path: str, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def plot_diffs(diffs: list[tuple[str, DiffSeries]], target: str, reference: str, output: str) -> None:
    row_values = [
        [d.phase_diff for _, d in diffs],
        [d.phase_diff_residual for _, d in diffs],
        [d.rssi_diff for _, d in diffs],
        [d.doppler_diff for _, d in diffs],
    ]
    row_limits = [shared_ylim(v) for v in row_values]
    fig, axes = plt.subplots(4, 2, figsize=(15, 10), sharex="col")
    fig.suptitle(f"Clean environment target-reference differencing | target={target} reference={reference}", fontsize=13)

    for col, (condition, diff) in enumerate(diffs):
        rows = [
            (diff.phase_diff, "#0F766E", "Phase diff raw circular (rad)", f"{condition} phase diff | rms={rms(diff.phase_diff):.2f}"),
            (diff.phase_diff_residual, "#7C3AED", "Centered phase diff (rad)", f"Phase diff residual | rms={rms(diff.phase_diff_residual):.2f}"),
            (diff.rssi_diff, "#2563EB", "RSSI target-ref (dB)", f"RSSI diff | std={std(diff.rssi_diff):.2f} dB"),
            (diff.doppler_diff, "#C2410C", "Doppler target-ref (Hz)", f"Doppler diff | abs mean={mean_abs(diff.doppler_diff):.2f} Hz"),
        ]
        for row, (y, color, ylabel, title) in enumerate(rows):
            ax = axes[row, col]
            ax.plot(diff.t, y, linewidth=1.0, color=color)
            ax.set_title(title, fontsize=10)
            ax.set_ylabel(ylabel)
            ax.set_ylim(*row_limits[row])
            ax.grid(True, alpha=0.3)
            if row == 3:
                ax.set_xlabel("Time (s)")

    fig.tight_layout()
    fig.savefig(output, dpi=140)
    print(f"Saved: {output}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--static-file", required=True)
    parser.add_argument("--motion-file", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--antenna", type=int, default=1)
    parser.add_argument("--max-dt", type=float, default=0.05)
    parser.add_argument("--output", required=True)
    parser.add_argument("--summary", required=True)
    args = parser.parse_args()

    result = []
    rows = []
    for condition, path in [("Clean static", args.static_file), ("Clean motion", args.motion_file)]:
        target = read_tag(path, args.target, args.antenna)
        reference = read_tag(path, args.reference, args.antenna)
        diff = align_and_diff(target, reference, args.max_dt)
        result.append((condition, diff))
        rows.append(summarize(condition, diff, args.target, args.reference))

    write_summary(args.summary, rows)
    plot_diffs(result, args.target, args.reference, args.output)
    print(f"Saved: {args.summary}")
    for row in rows:
        print(row)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
