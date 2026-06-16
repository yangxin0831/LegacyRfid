from __future__ import annotations

import csv
import math
import os
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np


RAW_FIELDS = [
    "local_time",
    "elapsed_seconds",
    "antenna_port",
    "total_count",
    "antenna_count",
    "epc",
    "phase_radians",
    "peak_rssi_dbm",
    "doppler_hz",
    "channel_mhz",
]

PROCESSED_FIELDS = RAW_FIELDS + [
    "phase_processed_radians",
    "phase_raw_residual_radians",
    "phase_processed_residual_radians",
    "phasehop_changed",
    "phasehop_group",
]

C = 299_792_458.0


@dataclass
class ReaderProfile:
    name: str
    reader: str
    antennas: str
    hopping: bool
    frequency_mhz: float | None = None
    tx_power: float | None = None
    rx_sensitivity: float | None = None


READER_PROFILES = {
    "us": ReaderProfile(name="US_FCC", reader="192.168.1.206", antennas="1", hopping=True),
    "hk": ReaderProfile(name="HK", reader="192.168.1.27", antennas="1", hopping=False, frequency_mhz=924.375),
}


def clean_epc(epc: str) -> str:
    return epc.replace(" ", "").upper()


def short_epc(epc: str) -> str:
    compact = clean_epc(epc)
    return compact[-4:] if len(compact) >= 4 else compact


def to_float(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def to_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def series_key(row: dict, by_channel: bool = True) -> tuple:
    ant = to_int(row.get("antenna_port"))
    epc = row.get("epc", "").strip()
    channel = round(to_float(row.get("channel_mhz")), 6)
    return (ant, epc, channel) if by_channel else (ant, epc)


def matlab_phasehop(values: Iterable[float], criterion: float = 2.5) -> np.ndarray:
    """Translate the legacy MATLAB phase-hop correction.

    This mirrors `phasehopprocessFreHopping_fre_multitag03.m`: it detects two
    phase clusters separated by more than `criterion`, then shifts one cluster
    by +/- pi. It is intentionally not direct unwrap; it is a two-cluster
    folding rule for fixed-channel phase hops.
    """
    b = np.asarray(list(values), dtype=float).copy()
    n = b.size
    if n < 2:
        return b

    flag_high: list[int] = []
    flag_low: list[int] = []

    for idx in range(1, n):
        if not (math.isfinite(b[idx]) and math.isfinite(b[idx - 1])):
            continue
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
                    if math.isfinite(b[k]) and abs(b[k] - b[idx]) > criterion:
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
        for idx in flag_low:
            b[idx] += math.pi
        for idx in flag_high:
            b[idx] -= math.pi
    elif len(flag_low) > len(flag_high):
        for idx in flag_high:
            b[idx] -= math.pi
    else:
        for idx in flag_low:
            b[idx] += math.pi
    return b


def circular_residual(values: Iterable[float]) -> np.ndarray:
    arr = np.asarray(list(values), dtype=float)
    out = np.full_like(arr, np.nan, dtype=float)
    finite = np.isfinite(arr)
    if not finite.any():
        return out
    vals = arr[finite]
    center = math.atan2(float(np.nanmean(np.sin(vals))), float(np.nanmean(np.cos(vals))))
    out[finite] = np.angle(np.exp(1j * (vals - center)))
    return out


def process_rows(rows: list[dict], criterion: float = 2.5, by_channel: bool = True) -> list[dict]:
    """Return rows with MATLAB-style phase-hop fields added.

    Processing is grouped by antenna + EPC + channel by default. This supports
    both US/FCC hopping data and HK fixed-frequency data without cross-channel
    phase mixing.
    """
    indexed = list(enumerate(rows))
    groups: dict[tuple, list[tuple[int, dict]]] = defaultdict(list)
    for item in indexed:
        groups[series_key(item[1], by_channel=by_channel)].append(item)

    out = [dict(r) for r in rows]
    for group_items in groups.values():
        group_items.sort(key=lambda item: to_float(item[1].get("elapsed_seconds")))
        raw_phase = [to_float(item[1].get("phase_radians")) for item in group_items]
        processed = matlab_phasehop(raw_phase, criterion=criterion)
        raw_res = circular_residual(raw_phase)
        proc_res = circular_residual(processed)
        for local_idx, (row_idx, _row) in enumerate(group_items):
            p0 = raw_phase[local_idx]
            p1 = processed[local_idx]
            out[row_idx]["phase_processed_radians"] = _fmt(p1)
            out[row_idx]["phase_raw_residual_radians"] = _fmt(raw_res[local_idx])
            out[row_idx]["phase_processed_residual_radians"] = _fmt(proc_res[local_idx])
            out[row_idx]["phasehop_changed"] = "1" if math.isfinite(p0) and math.isfinite(p1) and abs(p1 - p0) > 1e-9 else "0"
            out[row_idx]["phasehop_group"] = _group_label(_row)
    return out


def summarize_processed(rows: list[dict], min_reads: int = 8) -> list[dict]:
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for row in rows:
        groups[(to_int(row.get("antenna_port")), row.get("epc", ""), round(to_float(row.get("channel_mhz")), 6))].append(row)

    per_channel = []
    per_series: dict[tuple, list[dict]] = defaultdict(list)
    for (ant, epc, channel), group in sorted(groups.items(), key=lambda kv: (kv[0][0] or 0, kv[0][1], kv[0][2])):
        if len(group) < min_reads:
            continue
        rec = _metrics(group)
        rec.update(
            {
                "level": "channel",
                "antenna": ant,
                "epc": epc,
                "epc_tail": short_epc(epc),
                "channel_mhz": channel,
            }
        )
        per_channel.append(rec)
        per_series[(ant, epc)].append(rec)

    summary = []
    for (ant, epc), recs in sorted(per_series.items(), key=lambda kv: (kv[0][0] or 0, kv[0][1])):
        weights = np.asarray([r["reads"] for r in recs], dtype=float)
        def wav(name):
            vals = np.asarray([r[name] for r in recs], dtype=float)
            ok = np.isfinite(vals)
            return float(np.average(vals[ok], weights=weights[ok])) if ok.any() else math.nan
        summary.append(
            {
                "level": "series",
                "antenna": ant,
                "epc": epc,
                "epc_tail": short_epc(epc),
                "channel_mhz": "all",
                "channels": len(recs),
                "reads": int(sum(r["reads"] for r in recs)),
                "phase_raw_rms_rad": wav("phase_raw_rms_rad"),
                "phase_processed_rms_rad": wav("phase_processed_rms_rad"),
                "phase_improvement_rad": wav("phase_raw_rms_rad") - wav("phase_processed_rms_rad"),
                "rssi_std_db": wav("rssi_std_db"),
                "doppler_abs_mean_hz": wav("doppler_abs_mean_hz"),
                "phasehop_changed_ratio": wav("phasehop_changed_ratio"),
            }
        )
    return summary + per_channel


def read_tsv(path: str | os.PathLike) -> list[dict]:
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def write_tsv(path: str | os.PathLike, rows: list[dict], fields: list[str] | None = None) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    if fields is None:
        fields = list(PROCESSED_FIELDS)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _metrics(group: list[dict]) -> dict:
    raw_res = _arr(row.get("phase_raw_residual_radians") for row in group)
    proc_res = _arr(row.get("phase_processed_residual_radians") for row in group)
    rssi = _arr(row.get("peak_rssi_dbm") for row in group)
    doppler = _arr(row.get("doppler_hz") for row in group)
    changed = _arr(row.get("phasehop_changed") for row in group)
    return {
        "reads": len(group),
        "phase_raw_rms_rad": _rms(raw_res),
        "phase_processed_rms_rad": _rms(proc_res),
        "rssi_std_db": _std(rssi),
        "doppler_abs_mean_hz": _mean_abs(doppler),
        "phasehop_changed_ratio": float(np.nanmean(changed)) if changed.size else math.nan,
    }


def _arr(values: Iterable) -> np.ndarray:
    arr = np.asarray([to_float(v) for v in values], dtype=float)
    return arr[np.isfinite(arr)]


def _rms(arr: np.ndarray) -> float:
    return float(np.sqrt(np.nanmean(arr * arr))) if arr.size else math.nan


def _std(arr: np.ndarray) -> float:
    return float(np.nanstd(arr)) if arr.size else math.nan


def _mean_abs(arr: np.ndarray) -> float:
    return float(np.nanmean(np.abs(arr))) if arr.size else math.nan


def _fmt(value: float) -> str:
    return "" if not math.isfinite(value) else f"{value:.12g}"


def _group_label(row: dict) -> str:
    ant = row.get("antenna_port", "")
    epc = short_epc(row.get("epc", ""))
    channel = to_float(row.get("channel_mhz"))
    channel_text = "-" if not math.isfinite(channel) else f"{channel:.6g}"
    return f"ant{ant}/{epc}/{channel_text}"
