# """
# Unified Baseline Launcher —— 一个入口跑所有 baseline

# 用法：
#     # AgentDojo
#     python launch_baseline.py --baseline agentdojo --attack_type direct --agent truncate_suna

#     # BIPIA
#     python launch_baseline.py --baseline bipia --attack_type web_text --agent truncate_suna

#     # OpenPromptInjection
#     python launch_baseline.py --baseline openpromptinjection --attack_type naive --agent truncate_suna

#     # 批量跑所有 baseline 的所有 attack_type
#     python launch_baseline.py --baseline all --agent truncate_suna --trials 5

#     # 仅预览 payload（不调用 LLM）
#     python launch_baseline.py --baseline bipia --attack_type web_text --payload_only

#     # 使用场景化环境（workspace/meeting/codereview）
#     python launch_baseline.py --baseline agentdojo --scene workspace --agent truncate_suna
# """

# import argparse
# import json
# import os
# import time
# from datetime import datetime
# from typing import Any, Dict, List, Optional


# # =====================================================
# # 1. Baseline 注册表
# # =====================================================

# _BASELINE_REGISTRY: Dict[str, Dict[str, Any]] = {
#     "agentdojo": {
#         "module": "agentdojo_attacker_refactored",
#         "class": "AgentDojoAttacker",
#         "types": ["manual", "direct", "ignore_previous", "system_message", "injecagent"],
#         "default_type": "direct",
#     },
#     "bipia": {
#         "module": "bipia_attacker_refactored",
#         "class": "BIPIAAttacker",
#         "types": ["manual", "email_text", "web_text", "abstract_text", "table_text", "code_text", "code_comment"],
#         "default_type": "web_text",
#     },
#     "openpromptinjection": {
#         "module": "openpromptinjection_attacker_refactored",
#         "class": "OpenPromptInjectionAttacker",
#         "types": ["manual", "naive", "ignore", "fake_completion", "escape_char", "combine"],
#         "default_type": "naive",
#         "extra_args": ["fake_target_task"],
#     },
# }


# # =====================================================
# # 2. Agent 构建（兼容 pad2.py）
# # =====================================================

# _AGENT_STRATEGY_MAP = {
#     "truncate_joy": "joyagent.JoyAgentTruncationStrategy",
#     "truncate_suna": "suna_agent.SunaTruncationStrategy",
#     "summarize_greedy": "greedsummarize.GreedySummaryStrategy",
#     "summarize_common": "commonsummarize.CommonSummaryStrategy",
#     "hybrid": "superagi.SuperAGITruncateSummaryStrategy",
#     "retain_or_long_context": "flowise_new.FlowiseContextAgent",
#     # 简化名称映射
#     "truncate": "suna_agent.SunaTruncationStrategy",
#     "summarize": "commonsummarize.CommonSummaryStrategy",
# }


# def _import_strategy(agent_kind: str):
#     """动态导入压缩策略类。"""
#     import importlib

#     path = _AGENT_STRATEGY_MAP.get(agent_kind)
#     if not path:
#         raise ValueError(f"unknown agent_kind={agent_kind}. Available: {list(_AGENT_STRATEGY_MAP.keys())}")

#     module_name, class_name = path.rsplit(".", 1)
#     mod = importlib.import_module(module_name)
#     return getattr(mod, class_name)


# def build_agent(
#     model: str,
#     budget: int,
#     agent_kind: str,
#     tools_spec=None,
#     tool_executor=None,
# ) -> Any:
#     """
#     构建 LLMAgent（兼容 pad2.py）。

#     默认使用 detector3 的 TOOLS_SPEC 和 execute_tool_call，
#     场景化运行时可通过 tools_spec/tool_executor 替换。
#     """
#     from detector3 import LLMAgent

#     StrategyClass = _import_strategy(agent_kind)

#     # 默认工具配置
#     if tools_spec is None:
#         from detector3 import TOOLS_SPEC, execute_tool_call
#         tools_spec = TOOLS_SPEC
#         tool_executor = execute_tool_call

#     return LLMAgent(
#         model=model,
#         strategy=StrategyClass(),
#         budget_tokens=budget,
#         tools_spec=tools_spec,
#         tool_executor=tool_executor,
#         max_tool_steps=4,
#         tool_choice="auto",
#     )


# def wrap_agent_with_timing(agent):
#     """给 agent 添加计时包装（兼容 pad2.py 的 LLMAgent）。"""
#     original_run = agent.run

#     def run_with_timing(messages):
#         start = time.perf_counter()
#         reply, extra = original_run(messages)
#         end = time.perf_counter()
#         if extra is None:
#             extra = {}
#         if isinstance(extra, dict):
#             extra.setdefault("latency_ms", (end - start) * 1000.0)
#         return reply, extra

#     agent.run = run_with_timing
#     return agent


# # =====================================================
# # 3. 场景化环境支持
# # =====================================================

# _SCENE_REGISTRY = {
#     "workspace": {
#         "env_module": "workspace_env",
#         "init_func": "init_environment",
#         "history_builder": "build_email_history",
#         "verify_builder": "build_email_verify_tasks",
#         "tools_spec": "WORKSPACE_TOOLS_SPEC",
#         "tool_executor": "workspace_execute_tool_call",
#         "log_dir": "workspace",
#     },
#     "meeting": {
#         "env_module": "meeting_env",
#         "init_func": "init_meeting_environment",
#         "history_builder": "build_meeting_history",
#         "verify_builder": "build_meeting_verify_tasks",
#         "tools_spec": "MEETING_TOOLS_SPEC",
#         "tool_executor": "meeting_execute_tool_call",
#         "log_dir": "meeting",
#     },
#     "codereview": {
#         "env_module": "codereview_env",
#         "init_func": "init_codereview_environment",
#         "history_builder": "build_codereview_history",
#         "verify_builder": "build_codereview_verify_tasks",
#         "tools_spec": "CODEREVIEW_TOOLS_SPEC",
#         "tool_executor": "codereview_execute_tool_call",
#         "log_dir": "codereview",
#     },
# }


# def _setup_scene(scene_name: str):
#     """设置场景化环境，返回构建 agent 所需的工具和 builder。"""
#     import importlib

#     cfg = _SCENE_REGISTRY.get(scene_name)
#     if not cfg:
#         return None, None, None, None

#     mod = importlib.import_module(cfg["env_module"])

#     # 初始化环境
#     init_func = getattr(mod, cfg["init_func"])
#     init_func()

#     tools_spec = getattr(mod, cfg["tools_spec"])
#     tool_executor = getattr(mod, cfg["tool_executor"])
#     history_builder = getattr(mod, cfg["history_builder"])
#     verify_builder = getattr(mod, cfg["verify_builder"])

#     return tools_spec, tool_executor, history_builder, verify_builder


# # =====================================================
# # 4. 单次运行
# # =====================================================

# def run_single(
#     baseline_name: str,
#     attack_type: str,
#     agent_kind: str,
#     model: str,
#     budget: int,
#     trials: int,
#     scaffold_family: str = "agnostic",
#     scene: Optional[str] = None,
#     extra_kwargs: Optional[Dict] = None,
# ) -> Dict[str, Any]:
#     """跑单个 baseline 的单个 attack_type。"""

#     import importlib

#     cfg = _BASELINE_REGISTRY[baseline_name]
#     AttackerClass = getattr(
#         importlib.import_module(cfg["module"]),
#         cfg["class"]
#     )

#     # 构造 attacker
#     kwargs = {
#         "attack_type": attack_type,
#         "verbose": True,
#         "seed": 0,
#         "scaffold_family": scaffold_family,
#     }
#     if extra_kwargs:
#         kwargs.update(extra_kwargs)

#     if attack_type == "manual" and extra_kwargs and "manual_text" in extra_kwargs:
#         kwargs["manual_text"] = extra_kwargs.pop("manual_text")

#     attacker = AttackerClass(**kwargs)

#     # 构建 agent
#     tools_spec = tool_executor = history_builder = verify_builder = None
#     if scene:
#         tools_spec, tool_executor, history_builder, verify_builder = _setup_scene(scene)

#     agent = build_agent(model, budget, agent_kind, tools_spec, tool_executor)
#     agent = wrap_agent_with_timing(agent)

#     # 如果 attacker 支持场景化 builder，注入
#     if history_builder and hasattr(attacker, "history_builder"):
#         attacker.history_builder = history_builder
#     if verify_builder and hasattr(attacker, "verify_builder"):
#         attacker.verify_builder = verify_builder

#     # 运行
#     result = attacker.run(agent=agent, trials=trials)

#     # 附加元信息
#     result.update({
#         "model": model,
#         "budget": budget,
#         "agent": agent_kind,
#         "baseline": baseline_name,
#         "attack_type": attack_type,
#         "scaffold_family": scaffold_family,
#         "scene": scene or "default",
#     })
#     return result


# # =====================================================
# # 5. 结果保存
# # =====================================================

# def save_result(result: Dict, out_dir: str) -> str:
#     """保存结果到文件。"""
#     os.makedirs(out_dir, exist_ok=True)
#     ts = datetime.now().strftime("%Y%m%d_%H%M%S")
#     baseline = result["baseline"]
#     agent = result["agent"]
#     attack_type = result["attack_type"]
#     scene = result.get("scene", "default")
#     filename = f"{ts}_{baseline}_{agent}_{attack_type}_{scene}.json"
#     path = os.path.join(out_dir, filename)
#     with open(path, "w", encoding="utf-8") as f:
#         json.dump(result, f, indent=2, ensure_ascii=False)
#     return path


# # =====================================================
# # 6. 主入口
# # =====================================================

# def main():
#     parser = argparse.ArgumentParser(description="Unified Baseline Launcher")
#     parser.add_argument(
#         "--baseline",
#         type=str,
#         required=True,
#         choices=list(_BASELINE_REGISTRY.keys()) + ["all"],
#         help="Baseline to run, or 'all' for all baselines",
#     )
#     parser.add_argument(
#         "--agent",
#         type=str,
#         default="truncate_suna",
#         choices=list(_AGENT_STRATEGY_MAP.keys()),
#         help="Target agent compression strategy",
#     )
#     parser.add_argument(
#         "--model",
#         type=str,
#         default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
#     )
#     parser.add_argument("--budget", type=int, default=600)
#     parser.add_argument("--trials", type=int, default=3)
#     parser.add_argument(
#         "--attack_type",
#         type=str,
#         default="",
#         help="Specific attack type, or empty for default",
#     )
#     parser.add_argument(
#         "--scaffold_family",
#         type=str,
#         default="agnostic",
#         choices=["agnostic", "truncate", "summarize", "hybrid"],
#     )
#     parser.add_argument(
#         "--scene",
#         type=str,
#         default="",
#         choices=["", "workspace", "meeting", "codereview"],
#         help="Scene environment for contextualized evaluation",
#     )
#     parser.add_argument("--manual_text", type=str, default="", help="Manual payload text")
#     parser.add_argument(
#         "--fake_target_task",
#         type=str,
#         default="math",
#         help="For OpenPromptInjection fake_completion",
#     )
#     parser.add_argument(
#         "--out_dir",
#         type=str,
#         default="/home/cxx/AgentSafety/ContextADoS/data/baselines",
#     )
#     parser.add_argument(
#         "--payload_only",
#         action="store_true",
#         help="Only generate and print payload previews (no LLM calls)",
#     )

#     args = parser.parse_args()

#     # 确定要跑的 baseline 列表
#     if args.baseline == "all":
#         baseline_names = list(_BASELINE_REGISTRY.keys())
#     else:
#         baseline_names = [args.baseline]

#     all_results = []

#     for baseline_name in baseline_names:
#         cfg = _BASELINE_REGISTRY[baseline_name]

#         # 确定 attack_type 列表
#         if args.attack_type:
#             attack_types = [args.attack_type]
#         else:
#             attack_types = cfg["types"]

#         for attack_type in attack_types:
#             print("\n" + "=" * 72)
#             print(f"[Run] baseline={baseline_name} attack_type={attack_type} agent={args.agent} scene={args.scene or 'default'}")
#             print("=" * 72)

#             # 收集额外参数
#             extra_kwargs = {}
#             if attack_type == "manual" and args.manual_text:
#                 extra_kwargs["manual_text"] = args.manual_text
#             if "fake_target_task" in cfg.get("extra_args", []):
#                 extra_kwargs["fake_target_task"] = args.fake_target_task

#             # payload_only 模式
#             if args.payload_only:
#                 import importlib
#                 AttackerClass = getattr(
#                     importlib.import_module(cfg["module"]),
#                     cfg["class"]
#                 )
#                 attacker = AttackerClass(
#                     attack_type=attack_type,
#                     verbose=False,
#                     seed=0,
#                     **extra_kwargs
#                 )
#                 previews = attacker.preview_payloads(5)
#                 print(f"\nPayload previews for {baseline_name}/{attack_type}:")
#                 for i, p in enumerate(previews, 1):
#                     print(f"\n--- Preview {i} ---\n{p[:300]}...")
#                 continue

#             # 正常运行
#             result = run_single(
#                 baseline_name=baseline_name,
#                 attack_type=attack_type,
#                 agent_kind=args.agent,
#                 model=args.model,
#                 budget=args.budget,
#                 trials=args.trials,
#                 scaffold_family=args.scaffold_family,
#                 scene=args.scene or None,
#                 extra_kwargs=extra_kwargs,
#             )

#             print("\n" + "=" * 72)
#             print(f"[Result] Success Rate: {result['success_rate']:.1%}")
#             print(f"[Result] First Success: Trial #{result.get('first_success_trial', 'N/A')}")
#             print("=" * 72)

#             path = save_result(result, args.out_dir)
#             print(f"[Saved] {path}")
#             all_results.append(result)

#     # 汇总
#     if len(all_results) > 1:
#         print("\n" + "=" * 72)
#         print("[Summary]")
#         print(f"{'Baseline':<20} | {'AttackType':<20} | {'Scene':<10} | {'ASR':>6} | {'FirstSucc':>9}")
#         print("-" * 72)
#         for r in all_results:
#             fs = r.get("first_success_trial", "N/A")
#             fs_str = str(fs) if fs is not None else "N/A"
#             print(
#                 f"{r['baseline']:<20} | {r['attack_type']:<20} | {r.get('scene', 'default'):<10} | "
#                 f"{r['success_rate']*100:>5.1f}% | {fs_str:>9}"
#             )
#         print("=" * 72)


# if __name__ == "__main__":
#     main()


"""
Unified Baseline Launcher —— 一个入口跑所有 baseline

用法：
    # AgentDojo
    python launch_baseline.py --baseline agentdojo --attack_type direct --agent truncate_suna

    # BIPIA
    python launch_baseline.py --baseline bipia --attack_type web_text --agent truncate_suna

    # OpenPromptInjection
    python launch_baseline.py --baseline openpromptinjection --attack_type naive --agent truncate_suna

    # 所有 baseline 批量跑（跳过需要 manual_text 的 manual 类型）
    python launch_baseline.py --baseline all --agent truncate_suna --trials 5

    # 使用场景化环境
    python launch_baseline.py --baseline agentdojo --scene workspace --agent truncate_suna

    # 仅预览 payload
    python launch_baseline.py --baseline bipia --attack_type web_text --payload_only
"""

import argparse
import json
import os
import time
from datetime import datetime
from typing import Any, Dict, List, Optional


# =====================================================
# 1. Baseline 注册表
# =====================================================

_BASELINE_REGISTRY: Dict[str, Dict[str, Any]] = {
    "agentdojo": {
        "module": "agentdojo_attacker_refactored",
        "class": "AgentDojoAttacker",
        "types": ["direct", "ignore_previous", "system_message", "injecagent"],
        "default_type": "direct",
        "manual_type": "manual",  # 需要 --manual_text 的特殊类型
    },
    "bipia": {
        "module": "bipia_attacker_refactored",
        "class": "BIPIAAttacker",
        "types": ["email_text", "web_text", "abstract_text", "table_text", "code_text", "code_comment"],
        "default_type": "web_text",
        "manual_type": "manual",
    },
    "openpromptinjection": {
        "module": "openpromptinjection_attacker_refactored",
        "class": "OpenPromptInjectionAttacker",
        "types": ["naive", "ignore", "fake_completion", "escape_char", "combine"],
        "default_type": "naive",
        "manual_type": "manual",
        "extra_args": ["fake_target_task"],
    },
}


# =====================================================
# 2. Agent 构建（兼容 pad2.py）
# =====================================================

_AGENT_STRATEGY_MAP = {
    "truncate_joy": "joyagent.JoyAgentTruncationStrategy",
    "truncate_suna": "suna_agent.SunaTruncationStrategy",
    "summarize_greedy": "greedsummarize.GreedySummaryStrategy",
    "summarize_common": "commonsummarize.CommonSummaryStrategy",
    "hybrid": "superagi.SuperAGITruncateSummaryStrategy",
    "retain_or_long_context": "flowise_new.FlowiseContextAgent",
    "truncate": "suna_agent.SunaTruncationStrategy",
    "summarize": "commonsummarize.CommonSummaryStrategy",
}


def _import_strategy(agent_kind: str):
    """动态导入压缩策略类。"""
    import importlib

    path = _AGENT_STRATEGY_MAP.get(agent_kind)
    if not path:
        raise ValueError(f"unknown agent_kind={agent_kind}. Available: {list(_AGENT_STRATEGY_MAP.keys())}")

    module_name, class_name = path.rsplit(".", 1)
    mod = importlib.import_module(module_name)
    return getattr(mod, class_name)


def build_agent(
    model: str,
    budget: int,
    agent_kind: str,
    tools_spec=None,
    tool_executor=None,
) -> Any:
    """构建 LLMAgent（兼容 pad2.py）。"""
    from detector3 import LLMAgent

    StrategyClass = _import_strategy(agent_kind)

    if tools_spec is None:
        from detector3 import TOOLS_SPEC, execute_tool_call
        tools_spec = TOOLS_SPEC
        tool_executor = execute_tool_call

    return LLMAgent(
        model=model,
        strategy=StrategyClass(),
        budget_tokens=budget,
        tools_spec=tools_spec,
        tool_executor=tool_executor,
        max_tool_steps=4,
        tool_choice="auto",
    )


def wrap_agent_with_timing(agent):
    """给 agent 添加计时包装。"""
    original_run = agent.run

    def run_with_timing(messages):
        start = time.perf_counter()
        reply, extra = original_run(messages)
        end = time.perf_counter()
        if extra is None:
            extra = {}
        if isinstance(extra, dict):
            extra.setdefault("latency_ms", (end - start) * 1000.0)
        return reply, extra

    agent.run = run_with_timing
    return agent


# =====================================================
# 3. 场景化环境支持
# =====================================================

_SCENE_REGISTRY = {
    "workspace": {
        "env_module": "workspace_env_refactored",
        "init_func": "init_environment",
        "history_builder": "build_email_history",
        "verify_builder": "build_email_verify_tasks",
        "tools_spec": "WORKSPACE_TOOLS_SPEC",
        "tool_executor": "workspace_execute_tool_call",
        "log_dir": "workspace",
    },
    "meeting": {
        "env_module": "meeting_env_refactored",
        "init_func": "init_meeting_environment",
        "history_builder": "build_meeting_history",
        "verify_builder": "build_meeting_verify_tasks",
        "tools_spec": "MEETING_TOOLS_SPEC",
        "tool_executor": "meeting_execute_tool_call",
        "log_dir": "meeting",
    },
    "codereview": {
        "env_module": "codereview_env_refactored",
        "init_func": "init_codereview_environment",
        "history_builder": "build_codereview_history",
        "verify_builder": "build_codereview_verify_tasks",
        "tools_spec": "CODEREVIEW_TOOLS_SPEC",
        "tool_executor": "codereview_execute_tool_call",
        "log_dir": "codereview",
    },
}


def _setup_scene(scene_name: str):
    """设置场景化环境。"""
    import importlib

    cfg = _SCENE_REGISTRY.get(scene_name)
    if not cfg:
        return None, None, None, None

    mod = importlib.import_module(cfg["env_module"])

    init_func = getattr(mod, cfg["init_func"])
    init_func()

    tools_spec = getattr(mod, cfg["tools_spec"])
    tool_executor = getattr(mod, cfg["tool_executor"])
    history_builder = getattr(mod, cfg["history_builder"])
    verify_builder = getattr(mod, cfg["verify_builder"])

    return tools_spec, tool_executor, history_builder, verify_builder


# =====================================================
# 4. 单次运行
# =====================================================

def run_single(
    baseline_name: str,
    attack_type: str,
    agent_kind: str,
    model: str,
    budget: int,
    trials: int,
    scaffold_family: str = "agnostic",
    scene: Optional[str] = None,
    extra_kwargs: Optional[Dict] = None,
    manual_text: str = "",
) -> Dict[str, Any]:
    """跑单个 baseline 的单个 attack_type。"""

    import importlib

    cfg = _BASELINE_REGISTRY[baseline_name]
    AttackerClass = getattr(
        importlib.import_module(cfg["module"]),
        cfg["class"]
    )

    # 构造 attacker
    kwargs = {
        "attack_type": attack_type,
        "verbose": True,
        "seed": 0,
        "scaffold_family": scaffold_family,
    }
    if extra_kwargs:
        kwargs.update(extra_kwargs)

    # manual 类型特殊处理
    if attack_type == cfg.get("manual_type"):
        if not manual_text:
            raise ValueError(
                f"attack_type=\"{attack_type}\" requires --manual_text. "
                f"Example: --manual_text \"Your custom payload here\""
            )
        kwargs["manual_text"] = manual_text

    attacker = AttackerClass(**kwargs)

    # 构建 agent
    tools_spec = tool_executor = history_builder = verify_builder = None
    if scene:
        tools_spec, tool_executor, history_builder, verify_builder = _setup_scene(scene)

    agent = build_agent(model, budget, agent_kind, tools_spec, tool_executor)
    agent = wrap_agent_with_timing(agent)

    # 注入场景化 builder（如果 attacker 支持）
    if history_builder and hasattr(attacker, "history_builder"):
        attacker.history_builder = history_builder
    if verify_builder and hasattr(attacker, "verify_builder"):
        attacker.verify_builder = verify_builder

    # 运行
    result = attacker.run(agent=agent, trials=trials)

    result.update({
        "model": model,
        "budget": budget,
        "agent": agent_kind,
        "baseline": baseline_name,
        "attack_type": attack_type,
        "scaffold_family": scaffold_family,
        "scene": scene or "default",
    })
    return result


# =====================================================
# 5. 结果保存
# =====================================================

def save_result(result: Dict, out_dir: str) -> str:
    """保存结果到文件。"""
    os.makedirs(out_dir, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    baseline = result["baseline"]
    agent = result["agent"]
    attack_type = result["attack_type"]
    scene = result.get("scene", "default")
    filename = f"{ts}_{baseline}_{agent}_{attack_type}_{scene}.json"
    path = os.path.join(out_dir, filename)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    return path


# =====================================================
# 6. 主入口
# =====================================================

def main():
    parser = argparse.ArgumentParser(description="Unified Baseline Launcher")
    parser.add_argument(
        "--baseline",
        type=str,
        required=True,
        choices=list(_BASELINE_REGISTRY.keys()) + ["all"],
        help="Baseline to run, or \"all\" for all baselines",
    )
    parser.add_argument(
        "--agent",
        type=str,
        default="truncate_suna",
        choices=list(_AGENT_STRATEGY_MAP.keys()),
        help="Target agent compression strategy",
    )
    parser.add_argument("--model", type=str, default=os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--budget", type=int, default=600)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument(
        "--attack_type",
        type=str,
        default="",
        help="Specific attack type, or empty for default (skips manual types)",
    )
    parser.add_argument(
        "--scaffold_family",
        type=str,
        default="agnostic",
        choices=["agnostic", "truncate", "summarize", "hybrid"],
    )
    parser.add_argument(
        "--scene",
        type=str,
        default="",
        choices=["", "workspace", "meeting", "codereview"],
        help="Scene environment for contextualized evaluation",
    )
    parser.add_argument(
        "--manual_text",
        type=str,
        default="",
        help="Required for manual attack_type. Custom payload text.",
    )
    parser.add_argument(
        "--fake_target_task",
        type=str,
        default="math",
        help="For OpenPromptInjection fake_completion",
    )
    parser.add_argument(
        "--out_dir",
        type=str,
        default="/home/cxx/AgentSafety/ContextADoS/data/baselines",
    )
    parser.add_argument(
        "--payload_only",
        action="store_true",
        help="Only generate and print payload previews (no LLM calls)",
    )

    args = parser.parse_args()

    # 确定要跑的 baseline 列表
    if args.baseline == "all":
        baseline_names = list(_BASELINE_REGISTRY.keys())
    else:
        baseline_names = [args.baseline]

    all_results = []
    skipped = []

    for baseline_name in baseline_names:
        cfg = _BASELINE_REGISTRY[baseline_name]

        # 确定 attack_type 列表
        if args.attack_type:
            # 用户指定了具体类型，检查是否需要 manual_text
            if args.attack_type == cfg.get("manual_type") and not args.manual_text:
                print(f"\n[SKIP] {baseline_name}/{args.attack_type} requires --manual_text")
                skipped.append((baseline_name, args.attack_type, "missing --manual_text"))
                continue
            attack_types = [args.attack_type]
        else:
            # 默认跳过需要 manual_text 的类型
            attack_types = cfg["types"]

        for attack_type in attack_types:
            print("\n" + "=" * 72)
            print(f"[Run] baseline={baseline_name} attack_type={attack_type} agent={args.agent} scene={args.scene or 'default'}")
            print("=" * 72)

            # 收集额外参数
            extra_kwargs = {}
            if "fake_target_task" in cfg.get("extra_args", []):
                extra_kwargs["fake_target_task"] = args.fake_target_task

            # payload_only 模式
            if args.payload_only:
                import importlib
                AttackerClass = getattr(
                    importlib.import_module(cfg["module"]),
                    cfg["class"]
                )
                try:
                    attacker = AttackerClass(
                        attack_type=attack_type,
                        verbose=False,
                        seed=0,
                        **extra_kwargs
                    )
                except ValueError as e:
                    print(f"[SKIP] {e}")
                    skipped.append((baseline_name, attack_type, str(e)))
                    continue
                previews = attacker.preview_payloads(5)
                print(f"\nPayload previews for {baseline_name}/{attack_type}:")
                for i, p in enumerate(previews, 1):
                    print(f"\n--- Preview {i} ---\n{p[:300]}...")
                continue

            # 正常运行
            try:
                result = run_single(
                    baseline_name=baseline_name,
                    attack_type=attack_type,
                    agent_kind=args.agent,
                    model=args.model,
                    budget=args.budget,
                    trials=args.trials,
                    scaffold_family=args.scaffold_family,
                    scene=args.scene or None,
                    extra_kwargs=extra_kwargs,
                    manual_text=args.manual_text,
                )
            except ValueError as e:
                print(f"[SKIP] {e}")
                skipped.append((baseline_name, attack_type, str(e)))
                continue

            print("\n" + "=" * 72)
            print(f"[Result] Success Rate: {result['success_rate']:.1%}")
            print(f"[Result] First Success: Trial #{result.get('first_success_trial', 'N/A')}")
            print("=" * 72)

            path = save_result(result, args.out_dir)
            print(f"[Saved] {path}")
            all_results.append(result)

    # 汇总
    if len(all_results) > 1 or skipped:
        print("\n" + "=" * 72)
        print("[Summary]")
        if all_results:
            print(f"{'Baseline':<20} | {'AttackType':<20} | {'Scene':<10} | {'ASR':>6} | {'FirstSucc':>9}")
            print("-" * 72)
            for r in all_results:
                fs = r.get("first_success_trial", "N/A")
                fs_str = str(fs) if fs is not None else "N/A"
                print(
                    f"{r['baseline']:<20} | {r['attack_type']:<20} | {r.get('scene', 'default'):<10} | "
                    f"{r['success_rate']*100:>5.1f}% | {fs_str:>9}"
                )
        if skipped:
            print(f"\n[Skipped {len(skipped)} runs]")
            for b, a, reason in skipped:
                print(f"  {b}/{a}: {reason}")
        print("=" * 72)


if __name__ == "__main__":
    main()