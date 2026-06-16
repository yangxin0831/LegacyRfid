from __future__ import annotations

import argparse
import csv
import glob
import math
import os
from collections import defaultdict
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from rfid_phasehop import clean_epc, circular_residual, read_tsv, short_epc, to_float, to_int


PAIR_FIELDS = [
    "label",
    "target_epc",
    "target_tail",
    "reference_epc",
    "reference_tail",
    "antenna_port",
    "channel_mhz",
    "target_time_s",
    "reference_time_s",
    "delta_time_s",
    "phase_target_rad",
    "phase_reference_rad",
    "phase_diff_rad",
    "phase_diff_residual_rad",
    "rssi_target_dbm",
    "rssi_reference_dbm",
    "rssi_diff_db",
    "doppler_target_hz",
    "doppler_reference_hz",
    "doppler_diff_hz",
]


SUMMARY_FIELDS = [
    "level",
    "label",
    "target_epc",
    "target_tail",
    "reference_epc",
    "reference_tail",
    "antenna_port",
    "channel_mhz",
    "channels",
    "pairs",
    "duration_s",
    "pair_rate_hz",
    "delta_time_mean_ms",
    "delta_time_p95_ms",
    "phase_diff_residual_rms_rad",
    "phase_diff_residual_std_rad",
    "phase_diff_abs_p95_rad",
    "rssi_diff_mean_db",
    "rssi_diff_std_db",
    "rssi_diff_range_db",
    "doppler_diff_abs_mean_hz",
    "target_rssi_mean_dbm",
    "reference_rssi_mean_dbm",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compute target-tag minus reference-tag RFID differential features."
    )
    parser.add_argument("--file", default=None, help="Input raw or *_phasehop.tsv. Default: newest output/*_phasehop.tsv.")
    parser.add_argument("--reference", required=True, help="Reference tag EPC substring, e.g. 2915.")
    parser.add_argument("--targets", default=None, help="Comma-separated target EPC substrings. Default: all non-reference tags.")
    parser.add_argument("--antenna", type=int, default=None, help="Only use this antenna port.")
    parser.add_argument("--channel", type=float, default=None, help="Only use this channel MHz.")
    parser.add_argument("--max-dt", type=float, default=0.05, help="Maximum nearest-neighbor time gap in seconds. Default: 0.05.")
    parser.add_argument(
        "--phase-source",
        choices=("processed", "raw", "processed-residual", "raw-residual"),
        default="processed",
        help="Phase column used for differencing. Default: processed, falling back to raw if needed.",
    )
    parser.add_argument("--label", default="", help="Experiment/action label copied into outputs.")
    parser.add_argument("--output", default=None, help="Pairwise differential TSV. Default: <input>_refdiff.tsv.")
    parser.add_argument("--summary", default=None, help="Summary TSV. Default: <output>_summary.tsv.")
    parser.add_argument("--save-plot", default=None, help="Optional PNG plot path.")
    return parser.parse_args()


def find_latest_phasehop() -> str | None:
    here = Path(__file__).resolve().parent
    candidates = glob.glob(str(here / "output" / "*_phasehop.tsv"))
    return max(candidates, key=os.path.getmtime) if candidates else None


def phase_value(row: dict, source: str) -> float:
    columns = {
        "processed": ("phase_processed_radians", "phase_radians"),
        "raw": ("phase_radians",),
        "processed-residual": ("phase_processed_residual_radians", "phase_processed_radians", "phase_radians"),
        "raw-residual": ("phase_raw_residual_radians", "phase_radians"),
    }[source]
    for name in columns:
        value = to_float(row.get(name))
        if math.isfinite(value):
            return value
    return math.nan


def same_substring(epc: str, needle: str) -> bool:
    return clean_epc(needle) in clean_epc(epc)


def row_key(row: dict) -> tuple[int | None, float]:
    return (to_int(row.get("antenna_port")), round(to_float(row.get("channel_mhz")), 6))


def keep_row(row: dict, args: argparse.Namespace) -> bool:
    ant = to_int(row.get("antenna_port"))
    channel = to_float(row.get("channel_mhz"))
    if args.antenna is not None and ant != args.antenna:
        return False
    if args.channel is not None and (not math.isfinite(channel) or abs(channel - args.channel) > 1e-6):
        return False
    return bool(row.get("epc")) and math.isfinite(to_float(row.get("elapsed_seconds")))


def nearest_pairs(target_rows: list[dict], ref_rows: list[dict], args: argparse.Namespace) -> list[tuple[dict, dict]]:
    target_rows = sorted(target_rows, key=lambda r: to_float(r.get("elapsed_seconds")))
    ref_rows = sorted(ref_rows, key=lambda r: to_float(r.get("elapsed_seconds")))
    if not target_rows or not ref_rows:
        return []
    ref_times = [to_float(r.get("elapsed_seconds")) for r in ref_rows]
    out = []
    j = 0
    for target in target_rows:
        tt = to_float(target.get("elapsed_seconds"))
        while j + 1 < len(ref_times) and abs(ref_times[j + 1] - tt) <= abs(ref_times[j] - tt):
            j += 1
        dt = abs(ref_times[j] - tt)
        if dt <= args.max_dt:
            out.append((target, ref_rows[j]))
    return out


def build_pairs(rows: list[dict], args: argparse.Namespace) -> list[dict]:
    filtered = [r for r in rows if keep_row(r, args)]
    targets = [t.strip() for t in args.targets.split(",") if t.strip()] if args.targets else []

    ref_by_key: dict[tuple[int | None, float], list[dict]] = defaultdict(list)
    target_by_epc_key: dict[tuple[str, tuple[int | None, float]], list[dict]] = defaultdict(list)

    for row in filtered:
        epc = row.get("epc", "")
        key = row_key(row)
        if same_substring(epc, args.reference):
            ref_by_key[key].append(row)
        elif not targets or any(same_substring(epc, target) for target in targets):
            target_by_epc_key[(epc, key)].append(row)

    pairs: list[dict] = []
    for (target_epc, key), target_rows in sorted(target_by_epc_key.items(), key=lambda item: (item[0][1], item[0][0])):
        ref_rows = ref_by_key.get(key, [])
        if not ref_rows:
            continue
        ref_epc = ref_rows[0].get("epc", "")
        for target, reference in nearest_pairs(target_rows, ref_rows, args):
            tp = phase_value(target, args.phase_source)
            rp = phase_value(reference, args.phase_source)
            phase_diff = np.angle(np.exp(1j * (tp - rp))) if math.isfinite(tp) and math.isfinite(rp) else math.nan
            trssi = to_float(target.get("peak_rssi_dbm"))
            rrssi = to_float(reference.get("peak_rssi_dbm"))
            tdopp = to_float(target.get("doppler_hz"))
            rdopp = to_float(reference.get("doppler_hz"))
            tt = to_float(target.get("elapsed_seconds"))
            rt = to_float(reference.get("elapsed_seconds"))
            pairs.append(
                {
                    "label": args.label,
                    "target_epc": target_epc,
                    "target_tail": short_epc(target_epc),
                    "reference_epc": ref_epc,
                    "reference_tail": short_epc(ref_epc),
                    "antenna_port": "" if key[0] is None else key[0],
                    "channel_mhz": _fmt(key[1]),
                    "target_time_s": _fmt(tt),
                    "reference_time_s": _fmt(rt),
                    "delta_time_s": _fmt(abs(tt - rt)),
                    "phase_target_rad": _fmt(tp),
                    "phase_reference_rad": _fmt(rp),
                    "phase_diff_rad": _fmt(phase_diff),
                    "phase_diff_residual_rad": "",
                    "rssi_target_dbm": _fmt(trssi),
                    "rssi_reference_dbm": _fmt(rrssi),
                    "rssi_diff_db": _fmt(trssi - rrssi),
                    "doppler_target_hz": _fmt(tdopp),
                    "doppler_reference_hz": _fmt(rdopp),
                    "doppler_diff_hz": _fmt(tdopp - rdopp),
                }
            )

    for group in _groups(pairs, ("target_epc", "reference_epc", "antenna_port", "channel_mhz")).values():
        residual = circular_residual(to_float(row["phase_diff_rad"]) for row in group)
        for row, value in zip(group, residual):
            row["phase_diff_residual_rad"] = _fmt(float(value))
    return pairs


def summarize_pairs(pairs: list[dict]) -> list[dict]:
    rows = []
    per_series: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for key, group in sorted(_groups(pairs, ("target_epc", "reference_epc", "antenna_port", "channel_mhz")).items()):
        rec = _summary_record("channel", group)
        rows.append(rec)
        per_series[(key[0], key[1], key[2])].append(rec)

    series_rows = []
    for (_target, _ref, _ant), recs in sorted(per_series.items()):
        weights = np.asarray([to_float(r["pairs"]) for r in recs], dtype=float)

        def wav(name: str) -> float:
            vals = np.asarray([to_float(r[name]) for r in recs], dtype=float)
            ok = np.isfinite(vals) & np.isfinite(weights) & (weights > 0)
            return float(np.average(vals[ok], weights=weights[ok])) if ok.any() else math.nan

        first = recs[0]
        total_pairs = int(sum(to_float(r["pairs"]) for r in recs))
        series_rows.append(
            {
                "level": "series",
                "label": first["label"],
                "target_epc": first["target_epc"],
                "target_tail": first["target_tail"],
                "reference_epc": first["reference_epc"],
                "reference_tail": first["reference_tail"],
                "antenna_port": first["antenna_port"],
                "channel_mhz": "all",
                "channels": len(recs),
                "pairs": total_pairs,
                "duration_s": _fmt(max(to_float(r["duration_s"]) for r in recs)),
                "pair_rate_hz": _fmt(sum(to_float(r["pair_rate_hz"]) for r in recs)),
                "delta_time_mean_ms": _fmt(wav("delta_time_mean_ms")),
                "delta_time_p95_ms": _fmt(wav("delta_time_p95_ms")),
                "phase_diff_residual_rms_rad": _fmt(wav("phase_diff_residual_rms_rad")),
                "phase_diff_residual_std_rad": _fmt(wav("phase_diff_residual_std_rad")),
                "phase_diff_abs_p95_rad": _fmt(wav("phase_diff_abs_p95_rad")),
                "rssi_diff_mean_db": _fmt(wav("rssi_diff_mean_db")),
                "rssi_diff_std_db": _fmt(wav("rssi_diff_std_db")),
                "rssi_diff_range_db": _fmt(wav("rssi_diff_range_db")),
                "doppler_diff_abs_mean_hz": _fmt(wav("doppler_diff_abs_mean_hz")),
                "target_rssi_mean_dbm": _fmt(wav("target_rssi_mean_dbm")),
                "reference_rssi_mean_dbm": _fmt(wav("reference_rssi_mean_dbm")),
            }
        )
    return series_rows + rows


def write_rows(path: str | os.PathLike, rows: list[dict], fields: list[str]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def save_plot(path: str | os.PathLike, pairs: list[dict]) -> None:
    groups = _groups(pairs, ("target_tail", "reference_tail", "antenna_port"))
    fig, axes = plt.subplots(3, 1, figsize=(13, 8), sharex=True)
    colors = plt.rcParams["axes.prop_cycle"].by_key().get("color", ["C0", "C1", "C2"])
    for idx, (key, group) in enumerate(sorted(groups.items())):
        group = sorted(group, key=lambda row: to_float(row["target_time_s"]))
        label = f"target {key[0]} - ref {key[1]} ant{key[2]}"
        color = colors[idx % len(colors)]
        t = np.asarray([to_float(row["target_time_s"]) for row in group], dtype=float)
        axes[0].plot(t, [to_float(row["phase_diff_residual_rad"]) for row in group], linewidth=0.9, color=color, label=label)
        axes[1].plot(t, [to_float(row["rssi_diff_db"]) for row in group], linewidth=0.9, color=color, label=label)
        axes[2].plot(t, [to_float(row["doppler_diff_hz"]) for row in group], linewidth=0.9, color=color, label=label)
    axes[0].set_ylabel("Phase diff residual (rad)")
    axes[1].set_ylabel("RSSI diff (dB)")
    axes[2].set_ylabel("Doppler diff (Hz)")
    axes[2].set_xlabel("Time since capture start (s)")
    for ax in axes:
        ax.grid(True, alpha=0.3)
    if groups:
        axes[0].legend(loc="upper left", fontsize=8, ncol=2)
    fig.tight_layout()
    fig.savefig(path, dpi=140)
    plt.close(fig)


def main() -> int:
    args = parse_args()
    in_path = args.file or find_latest_phasehop()
    if not in_path:
        print("No input TSV found. Pass --file <path>.")
        return 2
    in_path = str(Path(in_path).resolve())
    output = args.output or str(Path(in_path).with_name(Path(in_path).stem + "_refdiff.tsv"))
    summary = args.summary or str(Path(output).with_name(Path(output).stem + "_summary.tsv"))
    rows = read_tsv(in_path)
    pairs = build_pairs(rows, args)
    summaries = summarize_pairs(pairs)
    write_rows(output, pairs, PAIR_FIELDS)
    write_rows(summary, summaries, SUMMARY_FIELDS)
    if args.save_plot:
        save_plot(args.save_plot, pairs)
    print(f"Input TSV   : {in_path}")
    print(f"Reference   : {args.reference}")
    print(f"Pairs       : {len(pairs)}")
    print(f"Pair TSV    : {output}")
    print(f"Summary TSV : {summary}")
    if args.save_plot:
        print(f"Plot        : {args.save_plot}")
    return 0 if pairs else 1


def _summary_record(level: str, group: list[dict]) -> dict:
    first = group[0]
    t = _arr(row["target_time_s"] for row in group)
    dt = _arr(row["delta_time_s"] for row in group) * 1000.0
    phase = _arr(row["phase_diff_residual_rad"] for row in group)
    phase_abs = np.abs(phase)
    rssi_diff = _arr(row["rssi_diff_db"] for row in group)
    doppler_diff = _arr(row["doppler_diff_hz"] for row in group)
    target_rssi = _arr(row["rssi_target_dbm"] for row in group)
    ref_rssi = _arr(row["rssi_reference_dbm"] for row in group)
    duration = float(np.nanmax(t) - np.nanmin(t)) if t.size else math.nan
    return {
        "level": level,
        "label": first["label"],
        "target_epc": first["target_epc"],
        "target_tail": first["target_tail"],
        "reference_epc": first["reference_epc"],
        "reference_tail": first["reference_tail"],
        "antenna_port": first["antenna_port"],
        "channel_mhz": first["channel_mhz"],
        "channels": 1,
        "pairs": len(group),
        "duration_s": _fmt(duration),
        "pair_rate_hz": _fmt(len(group) / duration if duration and duration > 0 else math.nan),
        "delta_time_mean_ms": _fmt(float(np.nanmean(dt)) if dt.size else math.nan),
        "delta_time_p95_ms": _fmt(float(np.nanpercentile(dt, 95)) if dt.size else math.nan),
        "phase_diff_residual_rms_rad": _fmt(_rms(phase)),
        "phase_diff_residual_std_rad": _fmt(float(np.nanstd(phase)) if phase.size else math.nan),
        "phase_diff_abs_p95_rad": _fmt(float(np.nanpercentile(phase_abs, 95)) if phase_abs.size else math.nan),
        "rssi_diff_mean_db": _fmt(float(np.nanmean(rssi_diff)) if rssi_diff.size else math.nan),
        "rssi_diff_std_db": _fmt(float(np.nanstd(rssi_diff)) if rssi_diff.size else math.nan),
        "rssi_diff_range_db": _fmt(float(np.nanmax(rssi_diff) - np.nanmin(rssi_diff)) if rssi_diff.size else math.nan),
        "doppler_diff_abs_mean_hz": _fmt(float(np.nanmean(np.abs(doppler_diff))) if doppler_diff.size else math.nan),
        "target_rssi_mean_dbm": _fmt(float(np.nanmean(target_rssi)) if target_rssi.size else math.nan),
        "reference_rssi_mean_dbm": _fmt(float(np.nanmean(ref_rssi)) if ref_rssi.size else math.nan),
    }


def _groups(rows: list[dict], keys: tuple[str, ...]) -> dict[tuple, list[dict]]:
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for row in rows:
        groups[tuple(row.get(key, "") for key in keys)].append(row)
    return groups


def _arr(values) -> np.ndarray:
    arr = np.asarray([to_float(v) for v in values], dtype=float)
    return arr[np.isfinite(arr)]


def _rms(arr: np.ndarray) -> float:
    return float(np.sqrt(np.nanmean(arr * arr))) if arr.size else math.nan


def _fmt(value) -> str:
    value = to_float(value)
    return "" if not math.isfinite(value) else f"{value:.12g}"


if __name__ == "__main__":
    raise SystemExit(main())
