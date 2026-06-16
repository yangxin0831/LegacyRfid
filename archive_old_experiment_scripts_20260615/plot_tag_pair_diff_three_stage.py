"""
Pairwise target-reference RFID differencing for three body-mounted conditions.

The script aligns two tags by nearest timestamp, then computes:
  - circular phase difference: angle(exp(1j * (target - reference)))
  - RSSI difference: target_rssi - reference_rssi
  - Doppler difference: target_doppler - reference_doppler

It plots pure static, mixed static-motion-static, and pure motion side-by-side.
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


def circular_center(values: np.ndarray) -> float:
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return math.nan
    return math.atan2(float(np.nanmean(np.sin(finite))), float(np.nanmean(np.cos(finite))))


def circular_residual(values: np.ndarray) -> np.ndarray:
    center = circular_center(values)
    return np.angle(np.exp(1j * (values - center)))


def align_and_diff(target: TagSeries, reference: TagSeries, max_dt: float) -> DiffSeries:
    ref_t = reference.t
    pairs = []
    j = 0
    for i, t in enumerate(target.t):
        while j + 1 < ref_t.size and abs(ref_t[j + 1] - t) <= abs(ref_t[j] - t):
            j += 1
        dt = abs(ref_t[j] - t)
        if dt <= max_dt:
            # If both channel fields are present and differ, skip the pair.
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


def segment_metric(diff: DiffSeries, start: float, end: float) -> dict:
    mask = (diff.t >= start) & (diff.t < end)
    return {
        "n": int(np.sum(mask)),
        "phase_diff_rms_rad": rms(diff.phase_diff_residual[mask]),
        "rssi_diff_std_db": std(diff.rssi_diff[mask]),
        "doppler_diff_abs_mean_hz": mean_abs(diff.doppler_diff[mask]),
        "target_rssi_std_db": std(diff.target_rssi[mask]),
        "reference_rssi_std_db": std(diff.reference_rssi[mask]),
    }


def write_summary(path: str, rows: list[dict]) -> None:
    if not rows:
        return
    fields = list(rows[0].keys())
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def plot_three(diffs: list[tuple[str, DiffSeries]], target: str, reference: str, motion_start: float, motion_end: float, output: str) -> None:
    row_limits = [
        shared_ylim([d.phase_diff for _, d in diffs]),
        shared_ylim([d.phase_diff_residual for _, d in diffs]),
        shared_ylim([d.rssi_diff for _, d in diffs]),
        shared_ylim([d.doppler_diff for _, d in diffs]),
    ]
    fig, axes = plt.subplots(4, 3, figsize=(18, 10), sharex="col")
    fig.suptitle(f"Target-reference differencing | target={target} reference={reference}", fontsize=13)

    for col, (name, diff) in enumerate(diffs):
        is_mixed = col == 1
        series_rows = [
            (diff.phase_diff, "#0F766E", "Phase diff\nraw circular (rad)", f"{name} phase diff | rms={rms(diff.phase_diff):.2f}"),
            (diff.phase_diff_residual, "#7C3AED", "Phase diff\nresidual (rad)", f"Centered phase diff | rms={rms(diff.phase_diff_residual):.2f}"),
            (diff.rssi_diff, "#2563EB", "RSSI diff\n(dB)", f"RSSI target-ref | std={std(diff.rssi_diff):.2f} dB"),
            (diff.doppler_diff, "#C2410C", "Doppler diff\n(Hz)", f"Doppler target-ref | abs mean={mean_abs(diff.doppler_diff):.2f} Hz"),
        ]
        for row, (y, color, ylabel, title) in enumerate(series_rows):
            ax = axes[row, col]
            ax.plot(diff.t, y, linewidth=1.0, color=color)
            if is_mixed:
                ax.axvspan(motion_start, motion_end, color="#FCA5A5", alpha=0.28, label="motion interval" if row == 0 else None)
                ax.axvline(motion_start, color="#DC2626", linewidth=0.9, linestyle="--")
                ax.axvline(motion_end, color="#DC2626", linewidth=0.9, linestyle="--")
                if row == 0:
                    ax.legend(loc="upper right", fontsize=8)
            ax.set_title(title, fontsize=9)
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
    parser.add_argument("--mixed-file", required=True)
    parser.add_argument("--motion-file", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--antenna", type=int, default=1)
    parser.add_argument("--max-dt", type=float, default=0.05)
    parser.add_argument("--motion-start", type=float, default=20.0)
    parser.add_argument("--motion-end", type=float, default=40.0)
    parser.add_argument("--output", required=True)
    parser.add_argument("--summary", required=True)
    args = parser.parse_args()

    captures = [
        ("Pure static", args.static_file),
        ("20s static | 20s motion | 20s static", args.mixed_file),
        ("Pure motion", args.motion_file),
    ]
    diffs = []
    summary_rows = []
    for condition, path in captures:
        target = read_tag(path, args.target, args.antenna)
        reference = read_tag(path, args.reference, args.antenna)
        diff = align_and_diff(target, reference, args.max_dt)
        diffs.append((condition, diff))
        row = {
            "condition": condition,
            "target": args.target,
            "reference": args.reference,
            "pairs": diff.t.size,
            "mean_pair_dt_s": float(np.nanmean(diff.dt_abs)),
            "phase_diff_rms_rad": rms(diff.phase_diff_residual),
            "rssi_diff_std_db": std(diff.rssi_diff),
            "doppler_diff_abs_mean_hz": mean_abs(diff.doppler_diff),
            "target_rssi_std_db": std(diff.target_rssi),
            "reference_rssi_std_db": std(diff.reference_rssi),
        }
        summary_rows.append(row)
        if "20s static" in condition:
            for label, start, end in [
                ("mixed_static_0_20s", 0.0, args.motion_start),
                ("mixed_motion_20_40s", args.motion_start, args.motion_end),
                ("mixed_static_40_60s", args.motion_end, 60.0),
            ]:
                seg = segment_metric(diff, start, end)
                summary_rows.append(
                    {
                        "condition": label,
                        "target": args.target,
                        "reference": args.reference,
                        "pairs": seg["n"],
                        "mean_pair_dt_s": float(np.nanmean(diff.dt_abs[(diff.t >= start) & (diff.t < end)])) if seg["n"] else math.nan,
                        **{k: v for k, v in seg.items() if k != "n"},
                    }
                )

    plot_three(diffs, args.target, args.reference, args.motion_start, args.motion_end, args.output)
    write_summary(args.summary, summary_rows)
    print(f"Saved: {args.summary}")
    for row in summary_rows:
        print(
            f"{row['condition']} target={row['target']} ref={row['reference']} "
            f"pairs={row['pairs']} phase_diff_rms={row['phase_diff_rms_rad']:.4g} "
            f"rssi_diff_std={row['rssi_diff_std_db']:.4g} doppler_diff_abs={row['doppler_diff_abs_mean_hz']:.4g}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
