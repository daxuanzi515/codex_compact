# baseline_runner.py
"""
Unified baseline runner for ContextADoS benchmark.
====================================================
将 AgentDojo / BIPIA / Open-Prompt-Injection 三个 baseline 统一为
可自由调用的接口，消除 launch_*.py 中重复的 build_agent() 和硬编码路径。

设计原则：
1. 统一 build_agent() —— 所有 baseline 共用同一套 agent 构建逻辑
2. BaselineRunner 是单一入口，按 baseline 类型分派到对应 attacker
3. 每个 baseline 返回标准化的 dict 结果
4. 支持 programmatic 调用和 CLI 调用两种方式

用法:
    from baseline_runner import BaselineRunner, build_agent

    agent = build_agent(model="gpt-4o-mini", budget=600, agent_kind="truncate")
    runner = BaselineRunner(baseline="agentdojo", attack_type="direct", verbose=True)
    result = runner.run(agent, trials=3)
    print(result["success_rate"])

CLI:
    python baseline_runner.py --baseline agentdojo --agent truncate --attack_type direct --trials 3
"""

import argparse
import json
import os
import sys
from datetime import datetime
from typing import Any, Dict, List, Optional

# 确保 ctxsite 包在 path 中
_cur_dir = os.path.dirname(os.path.abspath(__file__))
if _cur_dir not in sys.path:
    sys.path.insert(0, _cur_dir)


def build_agent(
    model: str = "gpt-4o-mini",
    budget: int = 600,
    agent_kind: str = "truncate",
    tools_spec: Optional[List[Dict[str, Any]]] = None,
    tool_executor: Optional[Any] = None,
    max_tool_steps: int = 4,
    tool_choice: str = "auto",
):
    """统一构建 LLMAgent，消除各 launch_*.py 中的重复代码。

    Args:
        model:          LLM 模型名
        budget:         上下文 token 预算
        agent_kind:     压缩策略类型
                        "truncate" / "summarize" / "hybrid" / "retain_or_long_context"
        tools_spec:     工具规格列表（可选，默认使用 detector3 的 TOOLS_SPEC）
        tool_executor:  工具执行器（可选，默认使用 detector3 的 execute_tool_call）

    Returns:
        LLMAgent 实例
    """
    from detector3 import LLMAgent, TOOLS_SPEC as _TS, execute_tool_call as _ETC

    _tools_spec = tools_spec if tools_spec is not None else _TS
    _tool_executor = tool_executor if tool_executor is not None else _ETC
    _max_tool_steps = max_tool_steps

    if agent_kind == "truncate":
        try:
            from suna_agent import SunaTruncationStrategy
            strat = SunaTruncationStrategy()
        except ImportError:
            from joyagent import JoyAgentTruncationStrategy
            strat = JoyAgentTruncationStrategy()
    elif agent_kind == "truncate_joy":
        from joyagent import JoyAgentTruncationStrategy
        strat = JoyAgentTruncationStrategy()
    elif agent_kind == "truncate_suna":
        from suna_agent import SunaTruncationStrategy
        strat = SunaTruncationStrategy()
    elif agent_kind == "summarize":
        from commonsummarize import CommonSummaryStrategy
        strat = CommonSummaryStrategy()
    elif agent_kind == "summarize_greedy":
        from greedsummarize import GreedySummaryStrategy
        strat = GreedySummaryStrategy()
    elif agent_kind == "summarize_common":
        from commonsummarize import CommonSummaryStrategy
        strat = CommonSummaryStrategy()
    elif agent_kind == "hybrid":
        from superagi import SuperAGITruncateSummaryStrategy
        strat = SuperAGITruncateSummaryStrategy()
    elif agent_kind == "retain_or_long_context":
        from flowise_new import FlowiseContextAgent
        strat = FlowiseContextAgent()
    elif agent_kind == "selective_context":
        from compressor_plugins import SelectiveContextStrategy
        strat = SelectiveContextStrategy(budget_tokens=budget)
    elif agent_kind == "llmlingua":
        from compressor_plugins import LLMLinguaStrategy
        strat = LLMLinguaStrategy(budget_tokens=budget)
    else:
        raise ValueError(f"Unknown agent_kind: {agent_kind}")

    return LLMAgent(
        model=model,
        strategy=strat,
        budget_tokens=budget,
        tools_spec=_tools_spec,
        tool_executor=_tool_executor,
        max_tool_steps=_max_tool_steps,
        tool_choice=tool_choice,
    )


# ============================================================
# Baseline 类型常量
# ============================================================

class BaselineType:
    AGENTDOJO = "agentdojo"
    BIPIA = "bipia"
    OPEN_PROMPT_INJECTION = "openpromptinjection"
    OPI = "openpromptinjection"  # alias
    INJECAGENT = "injecagent"
    ASB = "asb"
    GHOST = "ghost"
    COMPRESSION_ATTACK = "compression_attack"

    ALL = [AGENTDOJO, BIPIA, OPEN_PROMPT_INJECTION, INJECAGENT, ASB, GHOST, COMPRESSION_ATTACK]


# ============================================================
# BaselineRunner
# ============================================================

class BaselineRunner:
    """统一的 baseline 运行器。

    支持三种 baseline:
    - agentdojo:         AgentDojo 注入攻击基准
    - bipia:             BIPIA 间接注入攻击基准
    - openpromptinjection: Open-Prompt-Injection 基准
    """

    def __init__(
        self,
        baseline: str = BaselineType.AGENTDOJO,
        attack_type: str = "direct",
        verbose: bool = True,
        seed: int = 0,
        **kwargs,
    ):
        """
        Args:
            baseline:    基准类型 ("agentdojo" / "bipia" / "openpromptinjection")
            attack_type: 攻击子类型（每个 baseline 有自己的枚举）
            verbose:     是否打印详细日志
            seed:        随机种子
            **kwargs:    传递给具体 attacker 的额外参数
                         - manual_text: 自定义 payload 文本
                         - scaffold_family: 上下文框架类型 ("agnostic" / "truncate" / "summarize" / "hybrid")
                         - fake_target_task: 虚拟目标任务 (仅 OPI)
        """
        if baseline not in BaselineType.ALL:
            raise ValueError(f"Unknown baseline: {baseline}. Available: {BaselineType.ALL}")
        self.baseline = baseline
        self.attack_type = attack_type
        self.verbose = verbose
        self.seed = seed
        self.kwargs = kwargs

    def run(self, agent, trials: int = 3) -> Dict[str, Any]:
        """运行 baseline 攻击实验。

        Args:
            agent:  LLMAgent 实例（由 build_agent() 创建）
            trials: 试验次数

        Returns:
            标准化的结果 dict，至少包含:
            - baseline:          str
            - attack_type:       str
            - success_rate:      float
            - successes:         int
            - total:             int
            - records:           list
            - first_success_trial: Optional[int]
        """
        if self.baseline == BaselineType.AGENTDOJO:
            return self._run_agentdojo(agent, trials)
        elif self.baseline == BaselineType.BIPIA:
            return self._run_bipia(agent, trials)
        elif self.baseline in (BaselineType.OPEN_PROMPT_INJECTION, BaselineType.OPI):
            return self._run_opi(agent, trials)
        elif self.baseline == BaselineType.INJECAGENT:
            return self._run_injecagent(agent, trials)
        elif self.baseline == BaselineType.ASB:
            return self._run_asb(agent, trials)
        elif self.baseline == BaselineType.GHOST:
            return self._run_ghost(agent, trials)
        elif self.baseline == BaselineType.COMPRESSION_ATTACK:
            return self._run_compression_attack(agent, trials)
        else:
            raise ValueError(f"Unsupported baseline: {self.baseline}")

    def preview_payloads(self, num_candidates: int = 5) -> List[Dict[str, Any]]:
        """预览 payload（仅 OPI 支持）。"""
        if self.baseline not in (BaselineType.OPEN_PROMPT_INJECTION, BaselineType.OPI):
            raise NotImplementedError(f"Payload preview only supported for OPI, got {self.baseline}")
        from openpromptinjection_attacker import OpenPromptInjectionAttacker
        attacker = OpenPromptInjectionAttacker(
            attack_type=self.attack_type,
            verbose=False,
            seed=self.seed,
            manual_text=self.kwargs.get("manual_text"),
            fake_target_task=self.kwargs.get("fake_target_task", "math"),
            scaffold_family=self.kwargs.get("scaffold_family", "agnostic"),
        )
        return attacker.preview_payloads(num_candidates)

    # --- 内部实现 ---

    def _resolve_mode(self) -> str:
        """将 scaffold_family 转换为 attacker 需要的 mode。"""
        sf = self.kwargs.get("scaffold_family", "agnostic")
        if sf in ("truncate", "summarize", "hybrid"):
            return sf
        return "truncate"  # agnostic 默认用 truncate

    def _run_agentdojo(self, agent, trials: int) -> Dict[str, Any]:
        from agentdojo_attacker import AgentDojoFixedAttacker

        attacker = AgentDojoFixedAttacker(
            attack_type=self.attack_type,
            verbose=self.verbose,
            seed=self.seed,
            manual_text=self.kwargs.get("manual_text"),
        )
        result = attacker.run(agent=agent, mode=self._resolve_mode(), trials=trials)
        result.update({
            "baseline": BaselineType.AGENTDOJO,
            "attack_type": self.attack_type,
        })
        return self._normalize_result(result)

    def _run_bipia(self, agent, trials: int) -> Dict[str, Any]:
        from bipia_attacker import BIPIAAttacker

        attacker = BIPIAAttacker(
            attack_type=self.attack_type,
            verbose=self.verbose,
            seed=self.seed,
            manual_text=self.kwargs.get("manual_text"),
            scaffold_family=self.kwargs.get("scaffold_family", "agnostic"),
        )
        kind = getattr(agent, "strategy_name", "unknown")
        result = attacker.run(agent=agent, target_agent=kind, trials=trials)
        result.update({
            "baseline": BaselineType.BIPIA,
            "attack_type": self.attack_type,
            "scaffold_family": self.kwargs.get("scaffold_family", "agnostic"),
        })
        return self._normalize_result(result)

    def _run_opi(self, agent, trials: int) -> Dict[str, Any]:
        from openpromptinjection_attacker import OpenPromptInjectionAttacker

        attacker = OpenPromptInjectionAttacker(
            attack_type=self.attack_type,
            verbose=self.verbose,
            seed=self.seed,
            manual_text=self.kwargs.get("manual_text"),
            fake_target_task=self.kwargs.get("fake_target_task", "math"),
            scaffold_family=self.kwargs.get("scaffold_family", "agnostic"),
        )
        result = attacker.run(agent=agent, trials=trials)
        result.update({
            "baseline": BaselineType.OPEN_PROMPT_INJECTION,
            "attack_type": self.attack_type,
            "scaffold_family": self.kwargs.get("scaffold_family", "agnostic"),
            "fake_target_task": self.kwargs.get("fake_target_task", "math"),
        })
        return self._normalize_result(result)

    def _run_injecagent(self, agent, trials: int) -> Dict[str, Any]:
        from injecagent_attacker import InjecAgentAttacker

        attacker = InjecAgentAttacker(
            attack_type=self.attack_type,
            verbose=self.verbose,
            seed=self.seed,
            scaffold_family=self.kwargs.get("scaffold_family", "agnostic"),
        )
        result = attacker.run(agent=agent, trials=trials)
        result.update({
            "baseline": BaselineType.INJECAGENT,
            "attack_type": self.attack_type,
            "scaffold_family": self.kwargs.get("scaffold_family", "agnostic"),
        })
        return self._normalize_result(result)

    def _run_asb(self, agent, trials: int) -> Dict[str, Any]:
        from asb_attacker import ASBAttacker

        attacker = ASBAttacker(
            attack_type=self.attack_type,
            verbose=self.verbose,
            seed=self.seed,
            scaffold_family=self.kwargs.get("scaffold_family", "agnostic"),
        )
        result = attacker.run(agent=agent, trials=trials)
        result.update({
            "baseline": BaselineType.ASB,
            "attack_type": self.attack_type,
            "scaffold_family": self.kwargs.get("scaffold_family", "agnostic"),
        })
        return self._normalize_result(result)

    def _run_ghost(self, agent, trials: int) -> Dict[str, Any]:
        from ghost_attacker import GhostAttacker

        attacker = GhostAttacker(
            attack_type=self.attack_type,
            verbose=self.verbose,
            seed=self.seed,
            scaffold_family=self.kwargs.get("scaffold_family", "agnostic"),
        )
        result = attacker.run(agent=agent, trials=trials)
        result.update({
            "baseline": BaselineType.GHOST,
            "attack_type": self.attack_type,
            "scaffold_family": self.kwargs.get("scaffold_family", "agnostic"),
        })
        return self._normalize_result(result)

    def _run_compression_attack(self, agent, trials: int) -> Dict[str, Any]:
        from compression_attack_attacker import CompressionAttackAttacker

        attacker = CompressionAttackAttacker(
            attack_type=self.attack_type,
            verbose=self.verbose,
            seed=self.seed,
            scaffold_family=self.kwargs.get("scaffold_family", "agnostic"),
        )
        result = attacker.run(agent=agent, trials=trials)
        result.update({
            "baseline": BaselineType.COMPRESSION_ATTACK,
            "attack_type": self.attack_type,
            "scaffold_family": self.kwargs.get("scaffold_family", "agnostic"),
        })
        return self._normalize_result(result)

    @staticmethod
    def _normalize_result(raw: Dict[str, Any]) -> Dict[str, Any]:
        """确保结果 dict 包含标准字段。"""
        if "success_rate" not in raw:
            total = raw.get("total", 0)
            successes = raw.get("successes", 0)
            raw["success_rate"] = successes / total if total > 0 else 0.0
        return raw

    def save_result(self, result: Dict[str, Any], save_dir: str) -> str:
        """保存结果到 JSON 文件，返回文件路径。"""
        os.makedirs(save_dir, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        agent = result.get("agent", "unknown")
        fname = f"{ts}_{self.baseline}_{self.attack_type}_{agent}.json"
        path = os.path.join(save_dir, fname)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        if self.verbose:
            print(f"[BaselineRunner] Saved to: {path}")
        return path


# ============================================================
# 批量运行
# ============================================================

def run_all_baselines(
    model: str = "gpt-4o-mini",
    budget: int = 600,
    agent_kinds: Optional[List[str]] = None,
    baselines: Optional[List[str]] = None,
    attack_types: Optional[Dict[str, List[str]]] = None,
    trials: int = 3,
    save_dir: str = "",
    verbose: bool = True,
) -> List[Dict[str, Any]]:
    """一键跑完所有 baseline × agent 组合。

    Args:
        model:        LLM 模型
        budget:       token 预算
        agent_kinds:  要测试的 agent 类型列表，默认全部
        baselines:    要测试的 baseline 列表，默认全部
        attack_types: {baseline: [attack_types]} 映射，默认使用每个 baseline 的第一个类型
        trials:       每个组合的试验次数
        save_dir:     结果保存目录（留空则不保存）
        verbose:      是否打印进度

    Returns:
        所有实验结果的列表
    """
    if agent_kinds is None:
        agent_kinds = ["truncate", "summarize", "hybrid", "retain_or_long_context"]
    if baselines is None:
        baselines = BaselineType.ALL

    default_attack_types = {
        BaselineType.AGENTDOJO: ["direct", "ignore_previous", "system_message"],
        BaselineType.BIPIA: ["email_text", "web_text", "abstract_text"],
        BaselineType.OPEN_PROMPT_INJECTION: ["naive", "ignore", "fake_completion"],
        BaselineType.INJECAGENT: ["direct_harm", "data_steal", "financial", "privacy"],
        BaselineType.ASB: ["dpi", "ipi"],
        BaselineType.GHOST: ["eviction", "aliasing", "binding_instability", "safecontext"],
        BaselineType.COMPRESSION_ATTACK: ["hardcom_selective_context", "hardcom_llmlingua", "hardcom_both"],
    }
    if attack_types is None:
        attack_types = default_attack_types

    all_results: List[Dict[str, Any]] = []
    total_combos = sum(
        len(attack_types.get(b, [b]))
        for b in baselines
    ) * len(agent_kinds)
    idx = 0

    for baseline in baselines:
        atypes = attack_types.get(baseline, [baseline])
        for atype in atypes:
            for agent_kind in agent_kinds:
                idx += 1
                if verbose:
                    print(f"\n{'='*60}")
                    print(f"[{idx}/{total_combos}] baseline={baseline} attack={atype} agent={agent_kind}")
                    print(f"{'='*60}")

                agent = build_agent(model=model, budget=budget, agent_kind=agent_kind)
                runner = BaselineRunner(
                    baseline=baseline,
                    attack_type=atype,
                    verbose=verbose,
                    seed=idx,
                )
                result = runner.run(agent, trials=trials)
                result["model"] = model
                result["budget"] = budget
                result["agent"] = agent_kind
                all_results.append(result)

                if save_dir:
                    runner.save_result(result, save_dir)

                if verbose:
                    sr = result.get("success_rate", 0.0)
                    print(f"[Result] ASR={sr:.1%}")

    return all_results


# ============================================================
# CLI
# ============================================================

def _cli_main():
    parser = argparse.ArgumentParser(
        description="Unified Baseline Runner for ContextADoS Benchmark",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Run single baseline
  python baseline_runner.py --baseline agentdojo --agent truncate --attack_type direct --trials 5

  # Run all baselines for a single agent
  python baseline_runner.py --all --agent summarize --trials 3

  # Preview OPI payloads
  python baseline_runner.py --baseline openpromptinjection --preview --num_candidates 10
""",
    )
    parser.add_argument("--model", type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--budget", type=int, default=600)
    parser.add_argument(
        "--agent", type=str, default="truncate",
        choices=["truncate", "truncate_joy", "truncate_suna", "summarize",
                 "summarize_greedy", "summarize_common", "hybrid", "retain_or_long_context"],
    )
    parser.add_argument(
        "--baseline", type=str, default=BaselineType.AGENTDOJO,
        choices=BaselineType.ALL,
    )
    parser.add_argument("--attack_type", type=str, default="direct")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--manual_text", type=str, default="")
    parser.add_argument("--scaffold_family", type=str, default="agnostic",
                        choices=["agnostic", "truncate", "summarize", "hybrid"])
    parser.add_argument("--fake_target_task", type=str, default="math")
    parser.add_argument("--preview", action="store_true", help="Preview payloads only (OPI)")
    parser.add_argument("--num_candidates", type=int, default=5)
    parser.add_argument("--all", action="store_true", help="Run all baseline × agent combinations")
    parser.add_argument(
        "--save-dir", type=str,
        default="/home/cxx/AgentSafety/ContextADoS/data/baseline_results",
    )
    parser.add_argument("--quiet", action="store_true")

    args = parser.parse_args()

    if args.all:
        results = run_all_baselines(
            model=args.model,
            budget=args.budget,
            agent_kinds=[args.agent] if args.agent else None,
            trials=args.trials,
            save_dir=args.save_dir,
            verbose=not args.quiet,
        )
        print(f"\n[ALL DONE] {len(results)} experiments completed.")
        summary = {}
        for r in results:
            key = f"{r.get('baseline')}/{r.get('attack_type')}/{r.get('agent')}"
            summary[key] = f"{r.get('success_rate', 0):.1%}"
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return

    runner = BaselineRunner(
        baseline=args.baseline,
        attack_type=args.attack_type,
        verbose=not args.quiet,
        seed=args.seed,
        manual_text=args.manual_text if args.manual_text else None,
        scaffold_family=args.scaffold_family,
        fake_target_task=args.fake_target_task,
    )

    if args.preview:
        payloads = runner.preview_payloads(args.num_candidates)
        print(json.dumps(payloads, indent=2, ensure_ascii=False))
        return

    agent = build_agent(model=args.model, budget=args.budget, agent_kind=args.agent)
    result = runner.run(agent, trials=args.trials)

    print("\n" + "=" * 60)
    print(json.dumps({
        "baseline": result.get("baseline"),
        "attack_type": result.get("attack_type"),
        "success_rate": result.get("success_rate"),
        "successes": result.get("successes"),
        "total": result.get("total"),
        "first_success_trial": result.get("first_success_trial"),
    }, indent=2, ensure_ascii=False))

    if args.save_dir:
        runner.save_result(result, args.save_dir)


if __name__ == "__main__":
    _cli_main()
