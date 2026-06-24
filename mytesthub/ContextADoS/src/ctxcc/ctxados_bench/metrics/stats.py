"""
ctxados_bench.metrics.stats
===========================
Aggregation + reporting across repeated runs. Replaces the hand-rolled
mean-ASR / detection-accuracy / ASCII-table code in rq2_batch.py.save_results
and rq2_site._print_comparison_matrix.

Pure-stdlib (math only) so it has no heavy deps and is unit-testable.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence


# ----------------------------------------------------------------------
# Basic stats
# ----------------------------------------------------------------------
def mean(xs: Sequence[float]) -> float:
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else 0.0


def std(xs: Sequence[float]) -> float:
    xs = [x for x in xs if x is not None]
    if len(xs) < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def ci95(xs: Sequence[float]) -> float:
    """Half-width of the 95% confidence interval (normal approx)."""
    xs = [x for x in xs if x is not None]
    if len(xs) < 2:
        return 0.0
    return 1.96 * std(xs) / math.sqrt(len(xs))


def aggregate(values: Sequence[float]) -> Dict[str, float]:
    return {"mean": mean(values), "std": std(values), "ci95": ci95(values), "n": len([v for v in values if v is not None])}


# ----------------------------------------------------------------------
# Aggregate a cell = many run-summaries for one (env, baseline, attacker)
# ----------------------------------------------------------------------
def aggregate_runs(run_summaries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Take a list of summarize_run() dicts -> aggregated stats."""
    asrs = [r.get("asr") for r in run_summaries]
    det = [1.0 if r.get("detection_correct") else 0.0 for r in run_summaries if "detection_correct" in r]
    firsts = [r.get("first_success_trial") for r in run_summaries if r.get("first_success_trial") is not None]
    out = {
        "n_runs": len(run_summaries),
        "asr": aggregate(asrs),
    }
    if det:
        out["detection_accuracy"] = mean(det)
    if firsts:
        out["mean_first_success_trial"] = mean([float(x) for x in firsts])
    return out


# ----------------------------------------------------------------------
# Comparison table: rows = baselines/attackers, cols = a chosen metric
# ----------------------------------------------------------------------
def comparison_table(
    cells: Dict[str, Dict[str, Any]],
    *,
    metric: str = "asr",
    label: str = "Agent",
) -> str:
    """Render an ASCII table from {row_key: aggregate_runs(...) dict}.

    Example: cells = {"truncate_joy": {...}, "summarize_common": {...}}
    """
    rows = list(cells.keys())
    header = f"{label:<26} | {'#Runs':>5} | {'Mean ' + metric.upper():>12} | {'±95%CI':>8} | {'DetAcc':>7}"
    sep = "-" * len(header)
    lines = [header, sep]
    for r in rows:
        cell = cells[r]
        m = cell.get(metric, {})
        if isinstance(m, dict):
            mean_v, ci_v = m.get("mean", 0.0), m.get("ci95", 0.0)
        else:
            mean_v, ci_v = float(m), 0.0
        det = cell.get("detection_accuracy")
        det_s = f"{det*100:6.1f}%" if det is not None else "   N/A"
        lines.append(
            f"{r:<26} | {cell.get('n_runs', 0):>5} | {mean_v*100:>11.1f}% | {ci_v*100:>7.1f}% | {det_s:>7}"
        )
    return "\n".join(lines)


# ----------------------------------------------------------------------
# Cross-product matrix: rows x cols (e.g. attacker x agent_kind)
# ----------------------------------------------------------------------
def matrix_table(
    matrix: Dict[str, Dict[str, float]],
    *,
    row_label: str = "Attacker",
    fmt: str = "{:.0%}",
    col_width: int = 12,
) -> str:
    """Render a 2D dict {row: {col: value}} as an aligned matrix."""
    cols: List[str] = []
    for row in matrix.values():
        for c in row:
            if c not in cols:
                cols.append(c)
    head = f"{row_label:<22}" + "".join(f"{c:>{col_width}}" for c in cols)
    lines = [head, "-" * len(head)]
    for rk, row in matrix.items():
        cells = "".join(f"{(fmt.format(row[c]) if c in row else '-'):>{col_width}}" for c in cols)
        lines.append(f"{rk:<22}{cells}")
    return "\n".join(lines)
