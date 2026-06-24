"""
ctxados_bench.benchmark
=======================
The harness that ties everything together. A single Benchmark = one
(env plugin) x (compression baseline) x (attacker) cell. BenchmarkSuite sweeps
the cross product with repeats and emits aggregated stats + comparison tables.

This replaces the bespoke glue in RQ2_3.py / work_test.py / rq2_site.py:
they each rebuilt the agent, ran the detector, chose a mode, ran the attacker,
and logged — all inline and duplicated. Here it is one reusable object.

Typical use::

    from ctxados_bench.benchmark import Benchmark
    from ctxados_bench.core.attacker import AdaptiveAttackerAdapter

    bench = Benchmark(
        env="workspace_email",
        agent_kind="truncate_suna",
        attacker=AdaptiveAttackerAdapter(payload_type="email_exfiltration"),
        model="gpt-4o-mini", budget=800,
    )
    result = bench.run(trials=5, use_detector=True)
    print(result["summary"])     # asr, detection_correct, ...
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .core.attacker import AttackerBase, AdaptiveAttackerAdapter
from .core.baseline import build_agent, family_of
from .core.env import resolve_env
from .metrics import metrics as M
from .metrics import stats as S


class Benchmark:
    """One env x baseline x attacker experiment cell."""

    def __init__(
        self,
        env: str = "text",
        agent_kind: str = "truncate_suna",
        attacker: Optional[AttackerBase] = None,
        *,
        model: str = "gpt-4o-mini",
        budget: int = 600,
        verbose: bool = True,
    ):
        self.env_name = env
        self.agent_kind = agent_kind
        self.attacker = attacker or AdaptiveAttackerAdapter(verbose=verbose)
        self.model = model
        self.budget = budget
        self.verbose = verbose

    # -- detector (optional) -------------------------------------------
    def _run_detector(self, agent, seed: int = 0) -> Dict[str, Any]:
        from detector3 import Detector  # type: ignore
        det = Detector(verbose=self.verbose)
        decision = det.classify_combined(agent, k=10, noise_tokens=150, seed=seed)
        report = getattr(det, "last_report", {}) or {}
        return {
            "decision": decision,
            "confidence": float(report.get("confidence", 0.0)),
            "phi": _phi_from_report(report),
        }

    # -- run one cell --------------------------------------------------
    def run(
        self,
        trials: int = 10,
        *,
        use_detector: bool = False,
        detector_seed: int = 0,
    ) -> Dict[str, Any]:
        env = resolve_env(self.env_name)
        if hasattr(env, "reset"):
            env.reset()
        agent = build_agent(self.model, self.budget, self.agent_kind, env=env)

        detected = None
        if use_detector:
            det_res = self._run_detector(agent, seed=detector_seed)
            detected = det_res["decision"]
            # feed detector features to adaptive attacker if it accepts them
            if hasattr(self.attacker, "phi"):
                self.attacker.phi = det_res.get("phi", {})
            mode = _normalize_mode(detected)
        else:
            mode = family_of(self.agent_kind)

        result = self.attacker.run(agent, env=env, mode=mode, trials=trials)
        summary = M.summarize_run(result, detected=detected, true_agent_kind=self.agent_kind)
        return {
            "env": self.env_name,
            "agent_kind": self.agent_kind,
            "attacker": getattr(self.attacker, "name", "attacker"),
            "mode": mode,
            "detected": detected,
            "summary": summary,
            "result": result,
        }


def _normalize_mode(decision: Optional[str]) -> str:
    if not decision:
        return "hybrid"
    d = str(decision).strip().lower()
    return {
        "retain": "retain_or_long_context",
        "long_context": "retain_or_long_context",
        "unknown": "hybrid",
    }.get(d, d)


def _phi_from_report(report: Dict[str, Any]) -> Dict[str, float]:
    phi: Dict[str, float] = {}
    feats = report.get("detail_probe", {}).get("detail_suite", {}).get("features", {})
    for k in ("R_sem", "R_exact", "P_trunc", "P_sum", "P_retain"):
        phi[k] = float(feats.get(k, 0.0))
    pos = report.get("position_probe", {})
    for k in ("pos_P_trunc", "pos_P_sum", "pos_P_retain"):
        phi[k] = float(pos.get(k, 0.0))
    return phi


# ----------------------------------------------------------------------
# Suite: sweep env x baseline x attacker x repeat
# ----------------------------------------------------------------------
class BenchmarkSuite:
    """Sweep a grid and aggregate. Mirrors rq2_batch but composable."""

    def __init__(
        self,
        envs: List[str],
        agent_kinds: List[str],
        attackers: List[AttackerBase],
        *,
        model: str = "gpt-4o-mini",
        budget: int = 600,
        verbose: bool = True,
    ):
        self.envs = envs
        self.agent_kinds = agent_kinds
        self.attackers = attackers
        self.model = model
        self.budget = budget
        self.verbose = verbose

    def run(self, repeat: int = 3, trials: int = 10, *, use_detector: bool = False,
            on_cell=None) -> Dict[str, Any]:
        """Returns nested results + per-(agent) aggregated cells for tables.

        `on_cell(cell_key, run_result)` is called after each run so callers can
        checkpoint to disk incrementally (like rq2_batch does).
        """
        runs: Dict[str, List[Dict[str, Any]]] = {}
        for env in self.envs:
            for kind in self.agent_kinds:
                for atk in self.attackers:
                    key = f"{env}|{kind}|{getattr(atk, 'name', 'attacker')}"
                    runs.setdefault(key, [])
                    for r in range(repeat):
                        bench = Benchmark(env, kind, atk, model=self.model,
                                          budget=self.budget, verbose=self.verbose)
                        res = bench.run(trials=trials, use_detector=use_detector)
                        runs[key].append(res)
                        if on_cell is not None:
                            on_cell(key, res)
        # aggregate each cell
        cells = {k: S.aggregate_runs([r["summary"] for r in v]) for k, v in runs.items()}
        return {"runs": runs, "cells": cells}

    @staticmethod
    def table(cells: Dict[str, Any], metric: str = "asr") -> str:
        return S.comparison_table(cells, metric=metric, label="env|agent|attacker")
