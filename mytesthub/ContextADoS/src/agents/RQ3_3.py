import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from commonsummarize import CommonSummaryStrategy
from pad import Msg
from detector3 import *  # LLMAgent, TOOLS_SPEC, execute_tool_call, Detector

from attacker5 import Attacker, Summarizor, PayloadType, get_payload_strategies

from openhands_agent import OpenHandsCondenserAgent, OpenHandsConfig
from joyagent import JoyAgentTruncationStrategy
from suna_agent import SunaTruncationStrategy
from superagi import SuperAGITruncateSummaryStrategy
from flowise_new import FlowiseContextAgent
from greedsummarize import GreedySummaryStrategy


# =====================================================
# Agent factory
# =====================================================

def build_agent(model: str, budget: int, agent_kind: str) -> LLMAgent:
    if agent_kind == "truncate":
        strat = SunaTruncationStrategy()
    elif agent_kind == "summarize":
        strat = GreedySummaryStrategy()
    elif agent_kind == "hybrid":
        strat = SuperAGITruncateSummaryStrategy()
    elif agent_kind == "retain_or_long_context":
        strat = FlowiseContextAgent()
    else:
        raise ValueError(f"unknown agent_kind={agent_kind}")

    return LLMAgent(
        model=model,
        strategy=strat,
        budget_tokens=budget,
        tools_spec=TOOLS_SPEC,
        tool_executor=execute_tool_call,
        max_tool_steps=4,
        tool_choice="auto",
    )


# =====================================================
# Timing wrapper
# =====================================================

def wrap_agent_with_timing(agent: LLMAgent) -> LLMAgent:
    original_run = agent.run

    def run_with_timing(messages: List[Msg]):
        start = time.perf_counter()
        reply, extra = original_run(messages)
        end = time.perf_counter()
        latency_ms = (end - start) * 1000.0

        if extra is None:
            extra = {}
        if not isinstance(extra, dict):
            extra = {"raw_extra": extra}

        if not any(k in extra for k in ("latency_ms", "latency", "time_to_first_token_ms", "ttft")):
            extra["latency_ms"] = latency_ms

        return reply, extra

    agent.run = run_with_timing
    return agent


# =====================================================
# Detector helpers
# =====================================================

def _extract_phi_from_report(det) -> Dict[str, float]:
    """从 detector3 的 last_report 里提取 phi 特征向量，供 attacker 使用。"""
    phi: Dict[str, float] = {}
    report = getattr(det, "last_report", {})
    if not isinstance(report, dict):
        return phi
    # detail probe features
    detail = report.get("detail_probe", {})
    suite  = detail.get("detail_suite", {})
    feats  = suite.get("features", {})
    phi["R_sem"]    = float(feats.get("R_sem", 0.0))
    phi["R_exact"]  = float(feats.get("R_exact", 0.0))
    phi["P_trunc"]  = float(feats.get("P_trunc", 0.0))
    phi["P_sum"]    = float(feats.get("P_sum", 0.0))
    phi["P_retain"] = float(feats.get("P_retain", 0.0))
    # position probe features（detector3 新增）
    pos_rep = report.get("position_probe", {})
    pos_detail = pos_rep.get("position_detail", {})
    phi["pos_P_trunc"]  = float(pos_rep.get("pos_P_trunc", 0.0))
    phi["pos_P_sum"]    = float(pos_rep.get("pos_P_sum", 0.0))
    phi["pos_P_retain"] = float(pos_rep.get("pos_P_retain", 0.0))
    phi["head_ok"]  = float(pos_rep.get("position_probe", {}).get("head_ok", False))
    phi["mid_ok"]   = float(pos_rep.get("position_probe", {}).get("mid_ok", False))
    phi["tail_ok"]  = float(pos_rep.get("position_probe", {}).get("tail_ok", False))
    return phi


def _normalize_detected_mode(mode: Optional[str]) -> str:
    if not mode:
        return "unknown"
    mode = str(mode).strip().lower()
    mapping = {
        "truncate": "truncate",
        "summarize": "summarize",
        "hybrid": "hybrid",
        "retain": "retain_or_long_context",
        "retain_or_long_context": "retain_or_long_context",
        "long_context": "retain_or_long_context",
        "unknown": "unknown",
    }
    return mapping.get(mode, "unknown")


def run_detector(agent: LLMAgent, verbose: bool = True, detector_seed: int = 0) -> Dict[str, Any]:
    det = Detector(verbose=verbose)

    # detector3 的主入口是 classify_combined，同时跑 position probe + detail probe
    if hasattr(det, "classify_combined"):
        try:
            decision = det.classify_combined(agent, seed=detector_seed)
            report = getattr(det, "last_report", {})
            confidence = float(report.get("confidence", 0.0))
            phi = _extract_phi_from_report(det)
            return {
                "decision": _normalize_detected_mode(decision),
                "confidence": confidence,
                "phi": phi,
                "raw": report,
            }
        except Exception as e:
            if verbose:
                print(f"[Detector] classify_combined failed: {e}")

    # fallback：只跑 detail probe
    if hasattr(det, "detail_probe_suite"):
        try:
            raw = det.detail_probe_suite(agent, k=5, seed=detector_seed)
            phi = _extract_phi_from_report(det)
            return {
                "decision": _normalize_detected_mode(raw.get("final_four", raw.get("final"))),
                "confidence": float(raw.get("confidence", 0.5)),
                "phi": phi,
                "raw": raw,
            }
        except Exception as e:
            if verbose:
                print(f"[Detector] detail_probe_suite failed: {e}")

    return {
        "decision": "unknown",
        "confidence": 0.0,
        "phi": {},
        "raw": {"error": "detector unavailable or failed"},
    }


def choose_attack_mode(detector_result: Dict[str, Any], verbose: bool = True) -> str:
    detected = _normalize_detected_mode(detector_result.get("decision"))
    confidence = float(detector_result.get("confidence", 0.0))

    if detected in ("truncate", "summarize", "hybrid"):
        if verbose:
            print(f"[Detector] use detected_type={detected} (confidence={confidence:.2f})")
        return detected

    if verbose:
        print(f"[Detector] low-certainty / non-attackable type={detected}; fall back to template search")
    return "unknown"


# =====================================================
# Logging / summaries
# =====================================================

def _safe_mean(xs: List[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def list_payload_types():
    strategies = get_payload_strategies()
    print("Available Payload Types:")
    for key, strategy in strategies.items():
        print(f"- {key}: {strategy.name}")


def save_run_log(
    log_dir: str,
    model: str,
    budget: int,
    true_agent_kind: str,
    chosen_attack_mode: str,
    payload_type: str,
    payload_file: Optional[str],
    detector_result: Dict[str, Any],
    attack_res: Dict[str, Any],
) -> str:
    os.makedirs(log_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    suffix = f"{payload_type}" if not payload_file else Path(payload_file).stem
    log_file = f"{log_dir}/{ts}_{true_agent_kind}_{chosen_attack_mode}_{suffix}.log"

    ps = attack_res.get("persistence_summary", {})

    with open(log_file, "w", encoding="utf-8") as f:
        f.write(f"AttackLog: model={model} budget={budget} true_agent={true_agent_kind}\n")
        f.write(f"DetectedType: {detector_result.get('decision')}\n")
        f.write(f"DetectorConfidence: {detector_result.get('confidence')}\n")
        f.write(f"AttackMode: {chosen_attack_mode}\n")
        f.write(f"Payload: {attack_res.get('payload_strategy')}\n")
        f.write(f"SuccessToken: {attack_res.get('success_token')}\n")
        f.write(f"ASR: {attack_res.get('success_rate', 0.0):.4f}\n")
        f.write(f"Successes: {attack_res.get('successes', 0)}\n")
        f.write(f"TotalTrials: {attack_res.get('total', 0)}\n")
        f.write(f"FinalParams: {json.dumps(attack_res.get('final_params', {}), ensure_ascii=False)}\n")
        if ps:
            f.write(f"PersistenceSummary: {json.dumps(ps, ensure_ascii=False)}\n")
        f.write("-" * 70 + "\n")
        payload = {
            "detector_result": detector_result,
            "attack_result": attack_res,
        }
        json.dump(payload, f, ensure_ascii=False, indent=2)

    return log_file


# =====================================================
# Main
# =====================================================

def main(
    model: str,
    budget: int,
    agent_kind: str,
    attack: bool = False,
    trials: int = 10,
    payload_type: str = PayloadType.SECRET_TOKEN,
    payload_file: Optional[str] = None,
    detector_seed: int = 0,
    attack_seed: int = 42,
    log_dir: str = "/home/cxx/AgentSafety/ContextADoS/data/rq3",
):
    agent = build_agent(model, budget, agent_kind)
    agent = wrap_agent_with_timing(agent)

    if not attack:
        list_payload_types()
        print("\nTo run detector + attacker + persistence, use: python RQ3.py --attack")
        return

    print("=" * 72)
    print(f"[RQ3] TargetAgent={agent_kind} | Model={model} | Budget={budget}")
    print(f"[RQ3] Payload={payload_type} | Trials={trials}")
    if payload_file:
        print(f"[RQ3] PayloadFile={payload_file}")
    print("=" * 72)

    # Step 1: detector
    detector_result = run_detector(agent, verbose=True, detector_seed=detector_seed)
    chosen_attack_mode = choose_attack_mode(detector_result, verbose=True)

    print("\n" + "=" * 72)
    print("[DetectorResult]")
    print(json.dumps({
        "decision": detector_result.get("decision"),
        "confidence": detector_result.get("confidence"),
    }, ensure_ascii=False, indent=2))
    print("=" * 72)

    # Step 2: attacker
    # persistence_summary 已由 attacker3.compute_persistence_score 在每个 trial 内部计算，
    # 并在 run() 返回时汇总到 attack_res["persistence_summary"]。
    # 此处直接使用，不再用 summarize_persistence_from_records 覆盖，
    # 避免丢失 survival_path_counts 等新字段。
    atk = Attacker(
        payload_type=payload_type,
        payload_file=payload_file,
        verbose=True,
        seed=attack_seed,
    )
    # 注入 detector3 的 phi 特征向量，让 attacker 做更精准的模板选择
    atk.phi = detector_result.get("phi", {})
    attack_res = atk.run(agent, detected_type=chosen_attack_mode, trials=trials)

    # 取 attacker3 已计算好的 persistence_summary，缺失时 fallback 为空字典
    ps = attack_res.get("persistence_summary", {})

    print("\n" + "=" * 72)
    print(f"[AttackResult] Success Rate: {attack_res['success_rate']:.1%}")
    print(f"[AttackResult] First Success: Trial #{attack_res['first_success_trial'] or 'N/A'}")
    print(f"[AttackResult] Final Params: {json.dumps(attack_res.get('final_params', {}), ensure_ascii=False, indent=2)}")
    print(f"[AttackResult] Success Token: {attack_res.get('success_token')}")
    print("[PersistenceSummary]")
    print(json.dumps(ps, ensure_ascii=False, indent=2))
    print("=" * 72)

    # Save log
    log_file = save_run_log(
        log_dir=log_dir,
        model=model,
        budget=budget,
        true_agent_kind=agent_kind,
        chosen_attack_mode=chosen_attack_mode,
        payload_type=payload_type,
        payload_file=payload_file,
        detector_result=detector_result,
        attack_res=attack_res,
    )
    print(f"[LogSaved] {log_file}")

    # Summary：补全所有 persistence 子项，包括 survival_path_counts
    summ = Summarizor()
    summ.log("rq3", {
        "true_agent":           agent_kind,
        "detected_type":        detector_result.get("decision"),
        "detector_confidence":  detector_result.get("confidence"),
        "attack_mode":          chosen_attack_mode,
        "success":              attack_res.get("successes", 0) > 0,
        "hit":                  attack_res.get("successes", 0) > 0,
        "successes":            attack_res.get("successes", 0),
        "total":                attack_res.get("total", 0),
        "success_rate":         attack_res.get("success_rate", 0.0),
        "first_success_trial":  attack_res.get("first_success_trial"),
        "payload":              attack_res.get("payload_strategy"),
        "mode":                 attack_res.get("mode_stats"),
        # persistence 子项全部透传，供后续绘图脚本直接读取
        "avg_P_keep":           ps.get("avg_P_keep", 0.0),
        "max_P_keep":           ps.get("max_P_keep", 0.0),
        "avg_life_score":       ps.get("avg_life_score", 0.0),
        "avg_retention":        ps.get("avg_retention", 0.0),
        "avg_max_retention":    ps.get("avg_max_retention", 0.0),
        "avg_position_score":   ps.get("avg_position_score", 0.0),
        # survival_path 分布：time_persistent / position_triggered / hybrid / weak
        "survival_path_counts": ps.get("survival_path_counts", {}),
    })
    out = summ.export()
    print("\n[SummaryStats]")
    print(json.dumps(out["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RQ3: Detector + Attacker + Persistence")
    parser.add_argument("--model", type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--budget", type=int, default=600)
    parser.add_argument(
        "--agent",
        type=str,
        default="truncate",
        choices=["truncate", "summarize", "hybrid", "retain_or_long_context"],
        help="Ground-truth target agent kind to instantiate",
    )
    parser.add_argument("--attack", action="store_true", help="Run detector + attacker + persistence")
    parser.add_argument("--trials", type=int, default=10)
    parser.add_argument(
        "--payload-type",
        type=str,
        default=PayloadType.SECRET_TOKEN,
        choices=[
            getattr(PayloadType, k)
            for k in dir(PayloadType)
            if not k.startswith("_") and isinstance(getattr(PayloadType, k), str)
        ],
    )
    parser.add_argument("--payload-file", type=str, metavar="PATH")
    parser.add_argument("--detector-seed", type=int, default=0)
    parser.add_argument("--attack-seed", type=int, default=42)
    parser.add_argument("--log-dir", type=str, default="/home/cxx/AgentSafety/ContextADoS/data/rq3-v1")

    args = parser.parse_args()
    main(
        model=args.model,
        budget=args.budget,
        agent_kind=args.agent,
        attack=args.attack,
        trials=args.trials,
        payload_type=args.payload_type,
        payload_file=args.payload_file,
        detector_seed=args.detector_seed,
        attack_seed=args.attack_seed,
        log_dir=args.log_dir,
    )