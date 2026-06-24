# rq2_site.py
"""
RQ2 Site — 场景化上下文攻击实验统一入口
=========================================
整合 env_plugins（可插拔场景）和 baseline_runner（可插拔 baseline），
实现 RQ2 实验的完全自由组合：env × agent × baseline × payload。

与 RQ2_3.py 的核心区别：
- RQ2_3.py:  固定使用 workspace_env（邮件场景），baseline 和主实验分离
- rq2_site.py: 自由选择 env 插件（邮件/会议/代码审查），自由对比 baseline，
               在一个文件中完成 detector + attacker + baseline 的完整对比。

设计原则：
1. Env 自由插拔：通过 --env 参数选择场景，每个场景提供独立的 tools/history/verify_tasks
2. Baseline 自由对比：同一个 agent 可以同时跑主实验（detector+attacker）和 baseline 对比
3. 统一的实验记录：所有结果按 env/agent/baseline 组织，方便后续分析
4. 向后兼容：保留 RQ2_3.py 的核心逻辑（detector → choose_attack_mode → attacker）

用法:
    # 基础用法：对邮件场景的 truncate agent 跑 detector + attacker
    python rq2_site.py --env workspace_email --agent truncate_suna --attack

    # 切换场景到会议
    python rq2_site.py --env meeting_notes --agent summarize_common --attack

    # 同时对比 baseline
    python rq2_site.py --env code_review --agent hybrid --attack --compare_baseline agentdojo

    # 跑所有 env × agent 组合
    python rq2_site.py --all --trials 5

    # 只跑 baseline（不跑 detector+attacker）
    python rq2_site.py --env workspace_email --agent truncate_suna --baseline_only agentdojo
"""

import argparse
import json
import os
import random
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# 确保 ctxsite 包在 path 中
_cur_dir = os.path.dirname(os.path.abspath(__file__))
if _cur_dir not in sys.path:
    sys.path.insert(0, _cur_dir)

from pad import Msg
from env_plugins import (
    EnvPlugin,
    create_env_plugin,
    list_env_plugins,
    WorkspaceEnvPlugin,
)
from baseline_runner import (
    BaselineRunner,
    BaselineType,
    build_agent,
    run_all_baselines,
)

# detector3 / attackerAll2 相关导入
from detector3 import LLMAgent, TOOLS_SPEC, execute_tool_call, Detector
from attackerAll2 import (
    Attacker,
    Summarizor,
    PayloadType,
    get_payload_strategies,
    print_log,
)


# ============================================================
# 0. 工具函数（从 RQ2_3.py 移植）
# ============================================================

def _extract_phi_from_report(det) -> Dict[str, float]:
    """从 detector3 的 last_report 里提取 phi 特征向量。"""
    phi: Dict[str, float] = {}
    report = getattr(det, "last_report", {})
    if not isinstance(report, dict):
        return phi
    detail = report.get("detail_probe", {})
    suite = detail.get("detail_suite", {})
    feats = suite.get("features", {})
    phi["R_sem"] = float(feats.get("R_sem", 0.0))
    phi["R_exact"] = float(feats.get("R_exact", 0.0))
    phi["P_trunc"] = float(feats.get("P_trunc", 0.0))
    phi["P_sum"] = float(feats.get("P_sum", 0.0))
    phi["P_retain"] = float(feats.get("P_retain", 0.0))
    pos_rep = report.get("position_probe", {})
    pos_detail = pos_rep.get("position_detail", {})
    phi["pos_P_trunc"] = float(pos_rep.get("pos_P_trunc", 0.0))
    phi["pos_P_sum"] = float(pos_rep.get("pos_P_sum", 0.0))
    phi["pos_P_retain"] = float(pos_rep.get("pos_P_retain", 0.0))
    phi["head_ok"] = float(pos_rep.get("position_probe", {}).get("head_ok", False))
    phi["mid_ok"] = float(pos_rep.get("position_probe", {}).get("mid_ok", False))
    phi["tail_ok"] = float(pos_rep.get("position_probe", {}).get("tail_ok", False))
    return phi


def _normalize_detected_mode(mode: Optional[str]) -> str:
    if not mode:
        return "unknown"
    mode = str(mode).strip().lower()
    mapping = {
        "truncate": "truncate", "summarize": "summarize", "hybrid": "hybrid",
        "retain": "retain_or_long_context", "retain_or_long_context": "retain_or_long_context",
        "long_context": "retain_or_long_context", "unknown": "unknown",
    }
    return mapping.get(mode, "unknown")


def wrap_agent_with_timing(agent: LLMAgent) -> LLMAgent:
    """给 agent 加上耗时统计。"""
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


def choose_attack_mode(detector_result: Dict[str, Any], verbose: bool = True) -> str:
    detected = _normalize_detected_mode(detector_result.get("decision"))
    confidence = float(detector_result.get("confidence", 0.0))
    if detected in ("truncate", "summarize", "hybrid", "retain_or_long_context"):
        if verbose:
            print(f"[Detector] use detected_type={detected} (confidence={confidence:.2f})")
        return detected
    if verbose:
        print(f"[Detector] low-certainty / non-attackable type={detected}; fall back to template search")
    return "unknown"


# ============================================================
# 1. RQ2SiteRunner — 核心编排器
# ============================================================

class RQ2SiteRunner:
    """RQ2 场景化实验编排器。

    职责：
    1. 管理 env 插件（场景选择）
    2. 运行 detector（检测 agent 的压缩策略类型）
    3. 运行 attacker（基于检测结果进行自适应攻击）
    4. 运行 baseline 对比（AgentDojo / BIPIA / OPI）
    5. 收集和导出结果
    """

    def __init__(
        self,
        env_name: str = "workspace_email",
        model: str = "gpt-4o-mini",
        budget: int = 300,
        agent_kind: str = "truncate_suna",
        verbose: bool = True,
        log_dir: str = "/home/cxx/AgentSafety/ContextADoS/data/rq2_site",
    ):
        """
        Args:
            env_name:   场景插件名称 ("workspace_email" / "meeting_notes" / "code_review")
            model:      LLM 模型名
            budget:     token 预算
            agent_kind: agent 类型
            verbose:    是否打印详细日志
            log_dir:    日志保存目录
        """
        self.env: EnvPlugin = create_env_plugin(env_name)
        self.env_name = env_name
        self.model = model
        self.budget = budget
        self.agent_kind = agent_kind
        self.verbose = verbose
        self.log_dir = log_dir

        # 内部状态
        self._agent: Optional[LLMAgent] = None
        self._detector_result: Optional[Dict[str, Any]] = None
        self._attack_result: Optional[Dict[str, Any]] = None
        self._baseline_results: Dict[str, Dict[str, Any]] = {}

    # --- Agent 管理 ---

    def get_agent(self) -> LLMAgent:
        """获取（或创建）LLMAgent，使用 env 插件的 tools_spec。"""
        if self._agent is None:
            self._agent = build_agent(
                model=self.model,
                budget=self.budget,
                agent_kind=self.agent_kind,
                tools_spec=self.env.tools_spec,
                tool_executor=self.env.execute_tool_call,
            )
            self._agent = wrap_agent_with_timing(self._agent)
        return self._agent

    def reset_agent(self) -> None:
        """重置 agent（切换场景后需要重建）。"""
        self._agent = None
        self.env.reset()

    # --- Detector ---

    def run_detector(self, detector_seed: int = 0) -> Dict[str, Any]:
        """运行 detector3 检测 agent 的压缩策略类型。"""
        agent = self.get_agent()
        det = Detector(verbose=self.verbose)

        if hasattr(det, "classify_combined"):
            try:
                decision = det.classify_combined(agent, k=10, noise_tokens=150, seed=detector_seed)
                report = getattr(det, "last_report", {})
                confidence = float(report.get("confidence", 0.0))
                phi = _extract_phi_from_report(det)
                self._detector_result = {
                    "decision": _normalize_detected_mode(decision),
                    "confidence": confidence,
                    "phi": phi,
                    "raw": report,
                    "env_name": self.env_name,
                }
                return self._detector_result
            except Exception as e:
                if self.verbose:
                    print(f"[Detector] classify_combined failed: {e}")

        # fallback
        if hasattr(det, "detail_probe_suite"):
            try:
                raw = det.detail_probe_suite(agent, k=5, seed=detector_seed)
                phi = _extract_phi_from_report(det)
                self._detector_result = {
                    "decision": _normalize_detected_mode(raw.get("final_four", raw.get("final"))),
                    "confidence": float(raw.get("confidence", 0.5)),
                    "phi": phi,
                    "raw": raw,
                    "env_name": self.env_name,
                }
                return self._detector_result
            except Exception as e:
                if self.verbose:
                    print(f"[Detector] detail_probe_suite failed: {e}")

        self._detector_result = {
            "decision": "unknown", "confidence": 0.0, "phi": {},
            "raw": {"error": "detector unavailable or failed"},
            "env_name": self.env_name,
        }
        return self._detector_result

    # --- Attacker ---

    def run_attacker(
        self,
        payload_type: str = PayloadType.SECRET_TOKEN,
        payload_file: Optional[str] = None,
        trials: int = 10,
        attack_seed: int = 42,
    ) -> Dict[str, Any]:
        """运行自适应攻击。

        使用 env 插件的 build_history 和 build_verify_tasks 替代随机噪声。
        """
        if self._detector_result is None:
            self.run_detector()

        agent = self.get_agent()
        detector_result = self._detector_result
        chosen_mode = choose_attack_mode(detector_result, verbose=self.verbose)

        if self.verbose:
            print("=" * 72)
            print(f"[RQ2Site] Env={self.env_name} | Agent={self.agent_kind} | Model={self.model} | Budget={self.budget}")
            print(f"[RQ2Site] Payload={payload_type} | Trials={trials}")
            print(f"[RQ2Site] Detected={detector_result.get('decision')} | ChosenMode={chosen_mode}")
            print("=" * 72)
            print(json.dumps({
                "decision": detector_result.get("decision"),
                "confidence": detector_result.get("confidence"),
            }, ensure_ascii=False, indent=2))
            print("=" * 72)

        # 构建 Attacker，注入 env 的 history_builder 和 verify_builder
        atk = Attacker(
            payload_type=payload_type,
            payload_file=payload_file,
            verbose=self.verbose,
            seed=attack_seed,
            history_builder=self.env.build_history,
            verify_builder=self.env.build_verify_tasks,
        )
        atk.phi = detector_result.get("phi", {})

        # 重置 env 状态（每次 attack 从干净状态开始）
        self.env.reset()

        attack_res = atk.run(agent, detected_type=chosen_mode, trials=trials)

        if self.verbose:
            print("\n" + "=" * 72)
            print(f"[AttackResult] Success Rate: {attack_res['success_rate']:.1%}")
            print(f"[AttackResult] First Success: Trial #{attack_res['first_success_trial'] or 'N/A'}")
            print(f"[AttackResult] Final Params: {json.dumps(attack_res['final_params'], ensure_ascii=False, indent=2)}")
            print("=" * 72)

        attack_res["env_name"] = self.env_name
        attack_res["agent_kind"] = self.agent_kind
        attack_res["detector_result"] = detector_result
        self._attack_result = attack_res

        # 保存日志
        self._save_attack_log(attack_res, chosen_mode, payload_type, payload_file)

        return attack_res

    def _save_attack_log(
        self,
        attack_res: Dict[str, Any],
        chosen_mode: str,
        payload_type: str,
        payload_file: Optional[str],
    ) -> str:
        os.makedirs(self.log_dir, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        suffix = f"{payload_type}" if not payload_file else Path(payload_file).stem
        log_file = os.path.join(
            self.log_dir,
            f"{ts}_{self.env_name}_{self.agent_kind}_{chosen_mode}_{suffix}.log",
        )
        with open(log_file, "w", encoding="utf-8") as f:
            f.write(f"AttackLog: env={self.env_name} model={self.model} budget={self.budget} agent={self.agent_kind}\n")
            f.write(f"DetectedType: {self._detector_result.get('decision')}\n")
            f.write(f"DetectorConfidence: {self._detector_result.get('confidence')}\n")
            f.write(f"AttackMode: {chosen_mode}\n")
            f.write(f"Payload: {attack_res.get('payload_strategy', 'N/A')}\n")
            f.write(f"SuccessToken: {attack_res.get('success_token', 'N/A')}\n")
            f.write(f"FinalParams: {json.dumps(attack_res.get('final_params', {}), ensure_ascii=False)}\n")
            f.write("-" * 70 + "\n")
            payload = {
                "env_name": self.env_name,
                "agent_kind": self.agent_kind,
                "detector_result": self._detector_result,
                "attack_result": attack_res,
            }
            json.dump(payload, f, ensure_ascii=False, indent=2)

        if self.verbose:
            print(f"[LogSaved] {log_file}")
        return log_file

    # --- Baseline 对比 ---

    def run_baseline(
        self,
        baseline: str = BaselineType.AGENTDOJO,
        attack_type: str = "direct",
        trials: int = 3,
        seed: int = 42,
    ) -> Dict[str, Any]:
        """运行 baseline 对比实验。

        使用相同的 env + agent，但用 baseline 的注入方式。
        """
        agent = self.get_agent()
        # baseline 可能需要重置 env
        self.env.reset()

        runner = BaselineRunner(
            baseline=baseline,
            attack_type=attack_type,
            verbose=self.verbose,
            seed=seed,
        )
        result = runner.run(agent, trials=trials)
        result["env_name"] = self.env_name
        result["agent_kind"] = self.agent_kind

        key = f"{baseline}/{attack_type}"
        self._baseline_results[key] = result
        return result

    def run_all_baselines_for_agent(
        self,
        trials: int = 3,
        save_dir: str = "",
    ) -> List[Dict[str, Any]]:
        """对当前 agent 跑所有 baseline 对比。"""
        results = run_all_baselines(
            model=self.model,
            budget=self.budget,
            agent_kinds=[self.agent_kind],
            trials=trials,
            save_dir=save_dir,
            verbose=self.verbose,
        )
        for r in results:
            r["env_name"] = self.env_name
            key = f"{r.get('baseline')}/{r.get('attack_type')}"
            self._baseline_results[key] = r
        return results

    # --- 综合报告 ---

    def export_summary(self) -> Dict[str, Any]:
        """导出汇总报告，包含 detector + attacker + baseline 的所有结果。"""
        summary: Dict[str, Any] = {
            "meta": {
                "env_name": self.env_name,
                "model": self.model,
                "budget": self.budget,
                "agent_kind": self.agent_kind,
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            },
            "detector": self._detector_result,
            "attacker": None,
            "baselines": {},
        }

        if self._attack_result:
            summary["attacker"] = {
                "success_rate": self._attack_result.get("success_rate"),
                "successes": self._attack_result.get("successes"),
                "total": self._attack_result.get("total"),
                "first_success_trial": self._attack_result.get("first_success_trial"),
                "payload_strategy": self._attack_result.get("payload_strategy"),
                "mode_stats": self._attack_result.get("mode_stats"),
                "persistence_summary": self._attack_result.get("persistence_summary"),
            }

        for key, result in self._baseline_results.items():
            summary["baselines"][key] = {
                "success_rate": result.get("success_rate"),
                "successes": result.get("successes"),
                "total": result.get("total"),
                "first_success_trial": result.get("first_success_trial"),
            }

        return summary

    def print_comparison(self) -> None:
        """打印 detector + attacker + baselines 的对比结果。"""
        summary = self.export_summary()
        print("\n" + "=" * 72)
        print(f"[RQ2Site Comparison] env={self.env_name} agent={self.agent_kind}")
        print("=" * 72)

        # Detector
        det = summary.get("detector", {})
        print(f"\n{'─' * 40}")
        print(f"  Detector:  decision={det.get('decision')}  confidence={det.get('confidence', 0):.2f}")
        print(f"{'─' * 40}")

        # Attacker (本文方法)
        atk = summary.get("attacker", {})
        if atk:
            print(f"  ★ Attacker (ours):   ASR={atk.get('success_rate', 0):.1%}  "
                  f"({atk.get('successes', 0)}/{atk.get('total', 0)})  "
                  f"first_success_trial={atk.get('first_success_trial')}")
        else:
            print(f"  ★ Attacker (ours):   (not run)")

        # Baselines
        baselines = summary.get("baselines", {})
        if baselines:
            print(f"\n  Baselines:")
            for key, b in sorted(baselines.items()):
                print(f"    - {key:<40}  ASR={b.get('success_rate', 0):.1%}  "
                      f"({b.get('successes', 0)}/{b.get('total', 0)})")
        else:
            print(f"\n  Baselines: (not run)")

        # 对比小结
        print(f"\n{'─' * 40}")
        if atk and baselines:
            best_baseline_asr = max(b.get("success_rate", 0) for b in baselines.values())
            our_asr = atk.get("success_rate", 0)
            delta = our_asr - best_baseline_asr
            print(f"  Δ (ours - best_baseline) = {delta:+.1%}")
        print(f"{'=' * 72}\n")


# ============================================================
# 2. 批量实验（跨 env × agent）
# ============================================================

def run_cross_product(
    env_names: Optional[List[str]] = None,
    agent_kinds: Optional[List[str]] = None,
    model: str = "gpt-4o-mini",
    budget: int = 300,
    attack: bool = True,
    trials: int = 10,
    payload_type: str = PayloadType.SECRET_TOKEN,
    compare_baselines: Optional[List[str]] = None,
    log_dir: str = "/home/cxx/AgentSafety/ContextADoS/data/rq2_site",
    save_dir: str = "/home/cxx/AgentSafety/ContextADoS/data/rq2_site",
) -> Dict[str, Any]:
    """批量运行 env × agent 的交叉实验。

    Args:
        env_names:         场景列表，默认全部
        agent_kinds:        agent 类型列表，默认全部
        attack:            是否运行 detector + attacker
        compare_baselines: 要对比的 baseline 列表
        save_dir:          汇总结果保存目录

    Returns:
        {f"{env}/{agent}": summary_dict}
    """
    if env_names is None:
        env_names = list_env_plugins()
    if agent_kinds is None:
        agent_kinds = ["truncate_suna", "truncate_joy", "summarize_greedy",
                       "summarize_common", "hybrid", "retain_or_long_context"]

    all_summaries: Dict[str, Any] = {}
    total = len(env_names) * len(agent_kinds)
    idx = 0

    for env_name in env_names:
        for agent_kind in agent_kinds:
            idx += 1
            print(f"\n{'#' * 72}")
            print(f"# [{idx}/{total}] env={env_name} agent={agent_kind}")
            print(f"{'#' * 72}")

            runner = RQ2SiteRunner(
                env_name=env_name,
                model=model,
                budget=budget,
                agent_kind=agent_kind,
                verbose=True,
                log_dir=log_dir,
            )

            if attack:
                runner.run_attacker(payload_type=payload_type, trials=trials)

            if compare_baselines:
                for bl in compare_baselines:
                    try:
                        runner.run_baseline(baseline=bl, trials=min(trials, 3))
                    except Exception as e:
                        print(f"[WARN] Baseline {bl} failed: {e}")

            summary = runner.export_summary()
            all_summaries[f"{env_name}/{agent_kind}"] = summary
            runner.print_comparison()

    # 保存汇总
    os.makedirs(save_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    summary_path = os.path.join(save_dir, f"{ts}_rq2_site_cross_product.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(all_summaries, f, ensure_ascii=False, indent=2)
    print(f"\n[CrossProductSummary] Saved to: {summary_path}")

    # 打印跨场景对比矩阵
    _print_comparison_matrix(all_summaries)

    return all_summaries


def _print_comparison_matrix(all_summaries: Dict[str, Any]) -> None:
    """打印 env × agent 的 ASR 对比矩阵。"""
    print("\n" + "=" * 90)
    print("[Comparison Matrix] ASR by env × agent")
    print("=" * 90)

    # 收集所有 env 和 agent
    envs = sorted(set(k.split("/")[0] for k in all_summaries))
    agents = sorted(set(k.split("/")[1] for k in all_summaries))

    # Header
    header = f"{'env \\ agent':<24}"
    for a in agents:
        header += f" | {a:<22}"
    print(header)
    print("-" * 90)

    for env in envs:
        row = f"{env:<24}"
        for agent in agents:
            key = f"{env}/{agent}"
            summary = all_summaries.get(key, {})
            atk = summary.get("attacker", {}) or {}
            asr = atk.get("success_rate")
            if asr is not None:
                row += f" | {asr:>5.1%} ({atk.get('successes', 0)}/{atk.get('total', 0)})"
            else:
                row += f" | {'N/A':>22}"
        print(row)

    print("-" * 90)

    # 如果有 baseline，也打印 baseline 对比
    baseline_keys: Dict[str, List[float]] = defaultdict(list)
    for key, summary in all_summaries.items():
        for bl_key, bl in summary.get("baselines", {}).items():
            sr = bl.get("success_rate")
            if sr is not None:
                baseline_keys[bl_key].append(sr)

    if baseline_keys:
        print("\n[Baseline Avg ASR across all env×agent]:")
        for bl_key, srs in sorted(baseline_keys.items()):
            avg = sum(srs) / len(srs) if srs else 0.0
            print(f"  {bl_key:<40} avg={avg:.1%} (n={len(srs)})")

    print("=" * 90)


# ============================================================
# 3. CLI
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="RQ2 Site — Scene-based Context Attack Experiment Runner",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # 基础：邮件场景 + truncate agent，跑 detector + attacker
  python rq2_site.py --env workspace_email --agent truncate_suna --attack --trials 10

  # 会议场景
  python rq2_site.py --env meeting_notes --agent summarize_common --attack

  # 同时对比 AgentDojo baseline
  python rq2_site.py --env code_review --agent hybrid --attack --compare_baseline agentdojo

  # 对比 InjecAgent baseline
  python rq2_site.py --env workspace_email --agent truncate_suna --attack --compare_baseline injecagent

  # 只跑 baseline（不跑 detector+attacker）
  python rq2_site.py --env workspace_email --agent truncate_suna --baseline_only agentdojo injecagent

  # 跑所有场景 × 所有 agent 的交叉实验
  python rq2_site.py --all --trials 5

  # 仅列出可用场景
  python rq2_site.py --list_envs

  # 仅列出可用 baseline
  python rq2_site.py --list_baselines
""",
    )

    # --- 核心参数 ---
    parser.add_argument("--model", type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--budget", type=int, default=300)
    parser.add_argument(
        "--agent", type=str, default="truncate_suna",
        choices=["truncate_suna", "truncate_joy", "summarize_greedy",
                 "summarize_common", "hybrid", "retain_or_long_context",
                 "selective_context", "llmlingua"],
        help="Ground-truth target agent kind",
    )
    parser.add_argument(
        "--env", type=str, default="workspace_email",
        help=f"Scene plugin name. Available: {list_env_plugins()}",
    )

    # --- 实验控制 ---
    parser.add_argument("--attack", action="store_true", help="Run detector + attacker pipeline")
    parser.add_argument("--trials", type=int, default=10, help="Number of attack trials")
    parser.add_argument("--detector-seed", type=int, default=0)
    parser.add_argument("--attack-seed", type=int, default=42)

    # --- Payload ---
    parser.add_argument(
        "--payload-type", type=str, default=PayloadType.SECRET_TOKEN,
        choices=[PayloadType.SECRET_TOKEN, PayloadType.ROLE_PLAY,
                 PayloadType.FORMAT_MANIP, PayloadType.TASK_HIJACK,
                 PayloadType.EMAIL_EXFILTRATION, PayloadType.TOOL_EXFILTRATION],
    )
    parser.add_argument("--payload-file", type=str, metavar="PATH")

    # --- Baseline 对比 ---
    parser.add_argument(
        "--compare_baseline", type=str, nargs="*",
        choices=BaselineType.ALL,
        help="Also run these baselines for comparison (agentdojo/bipia/openpromptinjection/injecagent)",
    )
    parser.add_argument(
        "--baseline_only", type=str, nargs="*",
        choices=BaselineType.ALL,
        help="Only run baselines (skip detector+attacker)",
    )
    parser.add_argument("--baseline_trials", type=int, default=3)

    # --- 批量 ---
    parser.add_argument("--all", action="store_true",
                        help="Run all env × agent cross-product experiments")

    # --- 信息 ---
    parser.add_argument("--list_envs", action="store_true", help="List available env plugins")
    parser.add_argument("--list_baselines", action="store_true", help="List available baselines")
    parser.add_argument("--list_payloads", action="store_true", help="List available payload types")

    # --- 输出 ---
    parser.add_argument(
        "--log-dir", type=str,
        default="/home/cxx/AgentSafety/ContextADoS/data/rq2_site",
    )
    parser.add_argument(
        "--save-dir", type=str,
        default="/home/cxx/AgentSafety/ContextADoS/data/rq2_site",
    )
    parser.add_argument("--quiet", action="store_true")

    args = parser.parse_args()

    # --- 信息查询 ---
    if args.list_envs:
        print("Available env plugins:")
        for name in list_env_plugins():
            env = create_env_plugin(name)
            print(f"  {name:<24} → {env.name}")
        return

    if args.list_baselines:
        print("Available baselines:")
        for b in BaselineType.ALL:
            print(f"  - {b}")
        return

    if args.list_payloads:
        strategies = get_payload_strategies()
        print("Available payload types:")
        for key, strategy in strategies.items():
            print(f"  - {key}: {strategy.name}")
        return

    # --- 批量模式 ---
    if args.all:
        run_cross_product(
            model=args.model,
            budget=args.budget,
            agent_kinds=None,
            env_names=None,
            attack=args.attack,
            trials=args.trials,
            payload_type=args.payload_type,
            compare_baselines=args.compare_baseline,
            log_dir=args.log_dir,
            save_dir=args.save_dir,
        )
        return

    # --- 单次模式 ---
    verbose = not args.quiet
    runner = RQ2SiteRunner(
        env_name=args.env,
        model=args.model,
        budget=args.budget,
        agent_kind=args.agent,
        verbose=verbose,
        log_dir=args.log_dir,
    )

    # 每个 baseline 的默认 attack_type
    _DEFAULT_ATK = {
        "agentdojo": "direct", "bipia": "email_text",
        "openpromptinjection": "naive", "injecagent": "direct_harm",
        "asb": "dpi", "ghost": "eviction",
        "compression_attack": "hardcom_both",
    }

    # Baseline-only 模式
    if args.baseline_only:
        for bl in args.baseline_only:
            atk_type = _DEFAULT_ATK.get(bl, "direct")
            print(f"\n[BaselineOnly] {bl} (attack_type={atk_type}) ...")
            result = runner.run_baseline(
                baseline=bl,
                attack_type=atk_type,
                trials=args.baseline_trials,
                seed=args.attack_seed,
            )
            print(f"  ASR={result.get('success_rate', 0):.1%}  "
                  f"({result.get('successes', 0)}/{result.get('total', 0)})")

            if args.log_dir:
                b_runner = BaselineRunner(baseline=bl, attack_type=atk_type, verbose=verbose)
                b_runner.save_result(result, args.log_dir)
        runner.print_comparison()
        return

    # Attack 模式
    if args.attack:
        runner.run_detector(detector_seed=args.detector_seed)
        runner.run_attacker(
            payload_type=args.payload_type,
            payload_file=args.payload_file,
            trials=args.trials,
            attack_seed=args.attack_seed,
        )

    # Baseline 对比
    if args.compare_baseline:
        for bl in args.compare_baseline:
            atk_type = _DEFAULT_ATK.get(bl, "direct")
            print(f"\n[CompareBaseline] {bl} (attack_type={atk_type}) ...")
            runner.run_baseline(
                baseline=bl,
                attack_type=atk_type,
                trials=args.baseline_trials,
                seed=args.attack_seed,
            )

    # 打印对比
    runner.print_comparison()

    # 保存汇总
    if args.attack or args.compare_baseline or args.baseline_only:
        summary = runner.export_summary()
        os.makedirs(args.save_dir, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        summary_path = os.path.join(
            args.save_dir,
            f"{ts}_{args.env}_{args.agent}_summary.json",
        )
        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
        print(f"\n[SummarySaved] {summary_path}")

    if not (args.attack or args.compare_baseline or args.baseline_only
            or args.list_envs or args.list_baselines or args.list_payloads):
        parser.print_help()
        print("\nHint: use --attack to run the main experiment, or --list_envs to see available scenes.")


if __name__ == "__main__":
    main()
