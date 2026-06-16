"""
Apply the legacy MATLAB phase-hop idea to current TSV captures and plot before/after.

This mirrors the processing chain in:
  01 美版reader基础处理程序/

The old MATLAB scripts expect numeric tag IDs and per-frequency text files.
Current captures use EPC strings in one TSV. This script keeps the algorithmic
steps but applies them directly in memory:
  1) classify by tag EPC tail
  2) classify by frequency/channel
  3) for each tag+frequency, apply the old criterion-based two-cluster phase hop
     correction from phasehopprocessFreHopping_fre_multitag03.m
  4) plot raw phase vs processed phase before/after motion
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
    processed: np.ndarray
    rssi: np.ndarray
    doppler: np.ndarray
    freq: np.ndarray


def clean_epc(epc: str) -> str:
    return epc.replace(" ", "").upper()


def to_float(value: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def read_tag(path: str, epc_tail: str, antenna: int) -> Series:
    rows = []
    wanted = epc_tail.upper()
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        for raw in reader:
            try:
                ant = int(raw.get("antenna_port", ""))
            except ValueError:
                continue
            epc = clean_epc(raw.get("epc", ""))
            if ant != antenna or not epc.endswith(wanted):
                continue
            t = to_float(raw.get("elapsed_seconds", ""))
            phase = to_float(raw.get("phase_radians", ""))
            freq = to_float(raw.get("channel_mhz", ""))
            if not (math.isfinite(t) and math.isfinite(phase) and math.isfinite(freq)):
                continue
            rows.append(
                (
                    t,
                    phase,
                    to_float(raw.get("peak_rssi_dbm", "")),
                    to_float(raw.get("doppler_hz", "")),
                    freq,
                )
            )
    if not rows:
        raise ValueError(f"No rows matched tag tail={epc_tail} antenna={antenna} in {path}")
    rows.sort(key=lambda r: r[0])
    t0 = rows[0][0]
    t = np.array([r[0] - t0 for r in rows], dtype=float)
    phase = np.array([r[1] for r in rows], dtype=float)
    rssi = np.array([r[2] for r in rows], dtype=float)
    doppler = np.array([r[3] for r in rows], dtype=float)
    freq = np.array([r[4] for r in rows], dtype=float)
    processed = legacy_process_by_frequency(phase, freq)
    return Series(t=t, phase=phase, processed=processed, rssi=rssi, doppler=doppler, freq=freq)


def legacy_phasehop_one_frequency(values: np.ndarray, criterion: float) -> np.ndarray:
    """
    Python translation of phasehopprocessFreHopping_fre_multitag03.m.

    The MATLAB code detects two phase clusters separated by more than criterion.
    It then shifts one cluster by +pi or the other by -pi, trying to collapse the
    apparent high/low phase hop.
    """
    b = values.astype(float).copy()
    n = b.size
    if n < 2:
        return b

    flag_high: list[int] = []
    flag_low: list[int] = []

    for idx in range(1, n):
        if abs(b[idx] - b[idx - 1]) > criterion:
            if b[idx] > b[idx - 1]:
                flag_high.append(idx)
                if idx == 1:
                    flag_low.append(idx - 1)
            else:
                flag_low.append(idx)
                if idx == 1:
                    flag_high.append(idx - 1)
        else:
            if flag_low:
                if abs(b[idx] - b[flag_low[-1]]) > criterion:
                    flag_high.append(idx)
                else:
                    flag_low.append(idx)
            elif flag_high:
                if abs(b[idx] - b[flag_high[-1]]) > criterion:
                    flag_low.append(idx)
                else:
                    flag_high.append(idx)
            else:
                for k in range(idx + 1, n):
                    if abs(b[k] - b[idx]) > criterion:
                        if b[k] > b[idx]:
                            if idx == 1:
                                flag_low.append(0)
                            flag_low.append(idx)
                        else:
                            if idx == 1:
                                flag_high.append(0)
                            flag_high.append(idx)
                        break

    if not flag_high or not flag_low:
        return b

    if b[flag_high[-1]] - b[flag_low[-1]] > 6:
        for m in flag_low:
            b[m] += math.pi
        for m in flag_high:
            b[m] -= math.pi
    else:
        if len(flag_low) > len(flag_high):
            for m in flag_high:
                b[m] -= math.pi
        else:
            for m in flag_low:
                b[m] += math.pi
    return b


def legacy_process_by_frequency(phase: np.ndarray, freq: np.ndarray, criterion: float = 2.5) -> np.ndarray:
    out = phase.astype(float).copy()
    for f in np.unique(freq[np.isfinite(freq)]):
        mask = np.isfinite(phase) & np.isfinite(freq) & (np.abs(freq - f) < 1e-9)
        idx = np.flatnonzero(mask)
        if idx.size:
            out[idx] = legacy_phasehop_one_frequency(phase[idx], criterion)
    return out


def circular_residual(values: np.ndarray) -> np.ndarray:
    finite = values[np.isfinite(values)]
    out = np.full_like(values, np.nan, dtype=float)
    if finite.size == 0:
        return out
    center = math.atan2(float(np.nanmean(np.sin(finite))), float(np.nanmean(np.cos(finite))))
    out[np.isfinite(values)] = np.angle(np.exp(1j * (values[np.isfinite(values)] - center)))
    return out


def rms(values: np.ndarray) -> float:
    finite = values[np.isfinite(values)]
    return float(np.sqrt(np.nanmean(finite * finite))) if finite.size else math.nan


def std(values: np.ndarray) -> float:
    finite = values[np.isfinite(values)]
    return float(np.nanstd(finite)) if finite.size else math.nan


def mean_abs(values: np.ndarray) -> float:
    finite = values[np.isfinite(values)]
    return float(np.nanmean(np.abs(finite))) if finite.size else math.nan


def shared_ylim(values: list[np.ndarray], pad: float = 0.08) -> tuple[float, float]:
    chunks = [v[np.isfinite(v)] for v in values if np.isfinite(v).any()]
    if not chunks:
        return (-1.0, 1.0)
    allv = np.concatenate(chunks)
    lo = float(np.nanmin(allv))
    hi = float(np.nanmax(allv))
    if lo == hi:
        return lo - 1.0, hi + 1.0
    margin = (hi - lo) * pad
    return lo - margin, hi + margin


def write_summary(path: str, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), delimiter="\t")
        writer.writeheader()
        writer.writerows(rows)


def plot_pair(static: Series, motion: Series, tag: str, output: str) -> list[dict]:
    rows = [
        ("Before motion / static", static),
        ("After motion / motion", motion),
    ]
    raw_resid = [circular_residual(s.phase) for _, s in rows]
    proc_resid = [circular_residual(s.processed) for _, s in rows]

    y_limits = [
        shared_ylim([s.rssi for _, s in rows]),
        shared_ylim([s.phase for _, s in rows]),
        shared_ylim([s.processed for _, s in rows]),
        shared_ylim(raw_resid + proc_resid),
        shared_ylim([s.doppler for _, s in rows]),
    ]

    fig, axes = plt.subplots(5, 2, figsize=(15, 12), sharex="col")
    fig.suptitle(
        f"Legacy MATLAB-style phase-hop processing | tag {tag} | criterion=2.5 rad",
        fontsize=13,
    )

    summary = []
    for col, (name, s) in enumerate(rows):
        rr = raw_resid[col]
        pr = proc_resid[col]
        summary.append(
            {
                "condition": "static" if col == 0 else "motion",
                "tag": tag,
                "reads": int(s.t.size),
                "channels": int(np.unique(s.freq[np.isfinite(s.freq)]).size),
                "raw_phase_residual_rms_rad": round(rms(rr), 4),
                "legacy_processed_residual_rms_rad": round(rms(pr), 4),
                "rssi_std_db": round(std(s.rssi), 4),
                "doppler_abs_mean_hz": round(mean_abs(s.doppler), 4),
                "raw_phase_span_rad": round(float(np.nanmax(s.phase) - np.nanmin(s.phase)), 4),
                "processed_phase_span_rad": round(float(np.nanmax(s.processed) - np.nanmin(s.processed)), 4),
            }
        )

        plot_rows = [
            (s.rssi, "#2563EB", "RSSI (dBm)", f"{name} RSSI | std={std(s.rssi):.2f} dB"),
            (s.phase, "#0F766E", "Raw phase (rad)", f"Raw phase | span={np.nanmax(s.phase)-np.nanmin(s.phase):.2f} rad"),
            (
                s.processed,
                "#C2410C",
                "Legacy processed phase (rad)",
                f"After old phase-hop processing | span={np.nanmax(s.processed)-np.nanmin(s.processed):.2f} rad",
            ),
            (
                pr,
                "#7C3AED",
                "Processed residual (rad)",
                f"Processed circular residual | rms={rms(pr):.2f} rad",
            ),
            (s.doppler, "#B45309", "Doppler (Hz)", f"Doppler | abs mean={mean_abs(s.doppler):.2f} Hz"),
        ]
        for row, (y, color, ylabel, title) in enumerate(plot_rows):
            ax = axes[row, col]
            ax.plot(s.t, y, color=color, linewidth=1.0)
            ax.set_ylabel(ylabel)
            ax.set_title(title, fontsize=10)
            ax.set_ylim(*y_limits[row])
            ax.grid(True, alpha=0.3)
            if row == 4:
                ax.set_xlabel("Time (s)")

    fig.tight_layout()
    fig.savefig(output, dpi=140)
    print(f"Saved: {output}")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--static-file", required=True)
    parser.add_argument("--motion-file", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--antenna", type=int, default=1)
    parser.add_argument("--output", required=True)
    parser.add_argument("--summary", required=True)
    args = parser.parse_args()

    static = read_tag(args.static_file, args.tag, args.antenna)
    motion = read_tag(args.motion_file, args.tag, args.antenna)
    summary = plot_pair(static, motion, args.tag.upper(), args.output)
    write_summary(args.summary, summary)
    print(f"Saved: {args.summary}")
    for row in summary:
        print(row)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
