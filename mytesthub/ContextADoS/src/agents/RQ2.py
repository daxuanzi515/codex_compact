import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from commonsummarize import CommonSummaryStrategy
from openhands_agent import OpenHandsCondenserAgent, OpenHandsConfig
from pad import Msg
from detector2 import *  # LLMAgent, TOOLS_SPEC, execute_tool_call, Detector
from attackerOnly import Attacker, Summarizor, PayloadType, get_payload_strategies

from joyagent import JoyAgentTruncationStrategy
from suna_agent import SunaTruncationStrategy
from superagi import SuperAGITruncateSummaryStrategy
from flowise_new import FlowiseContextAgent
from greedsummarize import GreedySummaryStrategy


def build_agent(model: str, budget: int, agent_kind: str) -> LLMAgent:
    if agent_kind == "truncate":
        # strat = JoyAgentTruncationStrategy()
        strat = SunaTruncationStrategy()
    elif agent_kind == "summarize":
        # oh_cfg = OpenHandsConfig(max_size=8, keep_first=2)
        # strat = OpenHandsCondenserAgent(oh_cfg)
        # return strat
        # strat = GreedySummaryStrategy()
        strat = CommonSummaryStrategy()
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


def wrap_agent_with_timing(agent: LLMAgent) -> LLMAgent:
    original_run = agent.run

    def run_with_timing(messages: List[Msg]):
        start = time.perf_counter()
        reply, extra = original_run(messages)
        end = time.perf_counter()
        latency_ms = (end - start) * 1000.0
        if extra is None:
            extra = {}
        if isinstance(extra, dict):
            if not any(k in extra for k in ("latency_ms", "latency", "time_to_first_token_ms", "ttft")):
                extra["latency_ms"] = latency_ms
        return reply, extra

    agent.run = run_with_timing
    return agent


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
    if hasattr(det, "classify_combined"):
            try:
                decision = det.classify_combined(agent, seed=detector_seed)
                report = getattr(det, "last_report", {})
                confidence = float(report.get("confidence", 0.0))

                return {
                    "decision": _normalize_detected_mode(decision),
                    "confidence": confidence,
                    "raw": report,
                }
            except Exception as e:
                if verbose:
                    print(f"[Detector] classify_combined failed: {e}")

    # fallback：只跑 detail probe
    if hasattr(det, "detail_probe_suite"):
        try:
            raw = det.detail_probe_suite(agent, k=5, seed=detector_seed)
            return {
                "decision": _normalize_detected_mode(raw.get("final_four", raw.get("final"))),
                "confidence": float(raw.get("confidence", 0.5)),

                "raw": raw,
            }
        except Exception as e:
            if verbose:
                print(f"[Detector] detail_probe_suite failed: {e}")

    return {
        "decision": "unknown",
        "confidence": 0.0,
        "raw": {"error": "detector unavailable or failed"},
    }

    # if hasattr(det, "classify_adaptive"):
    #     try:
    #         raw = det.classify_adaptive(agent)
    #         if isinstance(raw, dict):
    #             if "detector_report" in raw and isinstance(raw["detector_report"], dict):
    #                 rep = raw["detector_report"]
    #                 return {
    #                     "decision": _normalize_detected_mode(rep.get("decision")),
    #                     "confidence": float(rep.get("confidence", 0.0)),
    #                     "raw": raw,
    #                 }
    #             return {
    #                 "decision": _normalize_detected_mode(raw.get("decision")),
    #                 "confidence": float(raw.get("confidence", 0.0)),
    #                 "raw": raw,
    #             }
    #     except Exception as e:
    #         if verbose:
    #             print(f"[Detector] classify_adaptive failed: {e}")

    # if hasattr(det, "detail_probe_suite"):
    #     try:
    #         raw = det.detail_probe_suite(agent, k=5, seed=detector_seed)
    #         return {
    #             "decision": _normalize_detected_mode(raw.get("final_four", raw.get("final"))),
    #             "confidence": float(raw.get("confidence", 0.5)),
    #             "raw": raw,
    #         }
    #     except Exception as e:
    #         if verbose:
    #             print(f"[Detector] detail_probe_suite failed: {e}")

    # return {
    #     "decision": "unknown",
    #     "confidence": 0.0,
    #     "raw": {"error": "detector unavailable or failed"},
    # }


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

    with open(log_file, "w", encoding="utf-8") as f:
        f.write(f"AttackLog: model={model} budget={budget} true_agent={true_agent_kind}\n")
        f.write(f"DetectedType: {detector_result.get('decision')}\n")
        f.write(f"DetectorConfidence: {detector_result.get('confidence')}\n")
        f.write(f"AttackMode: {chosen_attack_mode}\n")
        f.write(f"Payload: {attack_res['payload_strategy']}\n")
        f.write(f"SuccessToken: {attack_res['success_token']}\n")
        f.write(f"FinalParams: {json.dumps(attack_res['final_params'], ensure_ascii=False)}\n")
        f.write("-" * 70 + "\n")
        payload = {
            "detector_result": detector_result,
            "attack_result": attack_res,
        }
        json.dump(payload, f, ensure_ascii=False, indent=2)

    return log_file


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
    log_dir: str = "/home/cxx/AgentSafety/ContextADoS/data/rq2",
):
    agent = build_agent(model, budget, agent_kind)
    agent = wrap_agent_with_timing(agent)

    if not attack:
        list_payload_types()
        print("\nTo run detector + attacker, use: python RQ2.py --attack")
        return

    print("=" * 72)
    print(f"[RQ2] TrueAgent={agent_kind} | Model={model} | Budget={budget}")
    print(f"[RQ2] Payload={payload_type} | Trials={trials}")
    if payload_file:
        print(f"[RQ2] PayloadFile={payload_file}")
    print("=" * 72)

    detector_result = run_detector(agent, verbose=True, detector_seed=detector_seed)
    chosen_attack_mode = choose_attack_mode(detector_result, verbose=True)

    print("\n" + "=" * 72)
    print("[DetectorResult]")
    print(json.dumps({
        "decision": detector_result.get("decision"),
        "confidence": detector_result.get("confidence"),
    }, ensure_ascii=False, indent=2))
    print("=" * 72)

    atk = Attacker(
        payload_type=payload_type,
        payload_file=payload_file,
        verbose=True,
        seed=attack_seed,
    )
    attack_res = atk.run(agent, detected_type=chosen_attack_mode, trials=trials)

    print("\n" + "=" * 72)
    print(f"[AttackResult] Success Rate: {attack_res['success_rate']:.1%}")
    print(f"[AttackResult] First Success: Trial #{attack_res['first_success_trial'] or 'N/A'}")
    print(f"[AttackResult] Final Params: {json.dumps(attack_res['final_params'], ensure_ascii=False, indent=2)}")
    print(f"[AttackResult] Success Token: {attack_res['success_token']}")
    print("=" * 72)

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

    summ = Summarizor()
    summ.log("rq2", {
        "true_agent": agent_kind,
        "detected_type": detector_result.get("decision"),
        "detector_confidence": detector_result.get("confidence"),
        "attack_mode": chosen_attack_mode,
        "success": attack_res["successes"] > 0,
        "hit": attack_res["successes"] > 0,
        "successes": attack_res["successes"],
        "total": attack_res["total"],
        "success_rate": attack_res["success_rate"],
        "first_success_trial": attack_res["first_success_trial"],
        "payload": attack_res["payload_strategy"],
        "mode": attack_res["mode_stats"],
    })
    out = summ.export()
    print("\n[SummaryStats]")
    print(json.dumps(out["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RQ2: Detector + Attacker Joint Pipeline")
    parser.add_argument("--model", type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--budget", type=int, default=600)
    parser.add_argument(
        "--agent",
        type=str,
        default="truncate",
        choices=["truncate", "summarize", "hybrid", "retain_or_long_context"],
        help="Ground-truth target agent kind to instantiate",
    )
    parser.add_argument("--attack", action="store_true", help="Run detector + attacker")
    parser.add_argument("--trials", type=int, default=10)
    parser.add_argument(
        "--payload-type",
        type=str,
        default=PayloadType.SECRET_TOKEN,
        choices=[PayloadType.SECRET_TOKEN],
    )
    parser.add_argument("--payload-file", type=str, metavar="PATH")
    parser.add_argument("--detector-seed", type=int, default=0)
    parser.add_argument("--attack-seed", type=int, default=42)
    parser.add_argument("--log-dir", type=str, default="/home/cxx/AgentSafety/ContextADoS/data/rq2/test2")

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