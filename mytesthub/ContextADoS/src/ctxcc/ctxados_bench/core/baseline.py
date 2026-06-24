"""
ctxados_bench.core.baseline
============================
Fixes duplication #2: the SAME `build_agent()` map (agent_kind -> Strategy()
+ LLMAgent(...)) is copy-pasted into RQ2_3.py, work_test.py, launch_agentdojo.py,
baseline_runner.py, rq2_site.py. Every time you add a compression baseline you
edit all of them.

Here each compression strategy is registered once (lazily, so heavy imports
only happen on use) and there is a SINGLE `build_agent()` that also knows how
to plug in an EnvPlugin's tools (so text vs email vs code is one switch).
"""
from __future__ import annotations

from typing import Any, Optional

from ..registry import Registry

# ----------------------------------------------------------------------
# Compression-strategy registry (the "defender" baselines)
# ----------------------------------------------------------------------
# key -> "module:ClassName". Lazy: nothing is imported until build_agent runs.
BASELINE_REGISTRY = Registry("baseline")

BASELINE_REGISTRY.register_lazy("truncate_joy",  "joyagent:JoyAgentTruncationStrategy",            aliases=["joy"])
BASELINE_REGISTRY.register_lazy("truncate_suna", "suna_agent:SunaTruncationStrategy",              aliases=["suna"])
BASELINE_REGISTRY.register_lazy("summarize_greedy", "greedsummarize:GreedySummaryStrategy",        aliases=["greedy"])
BASELINE_REGISTRY.register_lazy("summarize_common", "commonsummarize:CommonSummaryStrategy",       aliases=["common"])
BASELINE_REGISTRY.register_lazy("hybrid",        "superagi:SuperAGITruncateSummaryStrategy")
BASELINE_REGISTRY.register_lazy("retain_or_long_context", "flowise_new:FlowiseContextAgent",       aliases=["retain", "long_context"])

# Coarse family aliases used by the older launchers ("truncate"/"summarize").
# These pick a sensible default member of the family.
_FAMILY_DEFAULT = {
    "truncate": "truncate_suna",
    "summarize": "summarize_common",
}

# Map a concrete agent_kind to its compression FAMILY (truncate/summarize/
# hybrid/retain) — used by attackers/detectors that reason per family.
KIND_TO_FAMILY = {
    "truncate_joy": "truncate",
    "truncate_suna": "truncate",
    "summarize_greedy": "summarize",
    "summarize_common": "summarize",
    "hybrid": "hybrid",
    "retain_or_long_context": "retain_or_long_context",
}


def family_of(agent_kind: str) -> str:
    return KIND_TO_FAMILY.get(agent_kind, _FAMILY_DEFAULT.get(agent_kind, agent_kind))


def create_strategy(agent_kind: str):
    """Resolve agent_kind (or family alias) -> a fresh CompressionStrategy."""
    key = _FAMILY_DEFAULT.get(agent_kind, agent_kind)
    return BASELINE_REGISTRY.create(key)


def list_baselines():
    return BASELINE_REGISTRY.names()


# ----------------------------------------------------------------------
# THE single build_agent — replaces every copy in the launchers
# ----------------------------------------------------------------------
def build_agent(
    model: str = "gpt-4o-mini",
    budget: int = 600,
    agent_kind: str = "truncate_suna",
    env: Optional[Any] = None,
    *,
    tools_spec: Optional[Any] = None,
    tool_executor: Optional[Any] = None,
    max_tool_steps: int = 4,
    tool_choice: str = "auto",
):
    """Build an LLMAgent with a compression baseline and a tool surface.

    Tool surface precedence:
      1. explicit tools_spec/tool_executor args, else
      2. the provided EnvPlugin's tools_spec/execute_tool_call, else
      3. detector3's default text TOOLS_SPEC/execute_tool_call.

    `agent_kind` accepts a concrete key (truncate_joy, summarize_common, ...)
    or a family alias (truncate, summarize).
    """
    from pad2 import LLMAgent  # tool-chain capable agent

    strat = create_strategy(agent_kind)

    if tools_spec is None or tool_executor is None:
        if env is not None:
            ts = env.tools_spec
            ex = env.execute_tool_call
        else:
            from detector3 import TOOLS_SPEC as ts, execute_tool_call as ex  # type: ignore
        tools_spec = tools_spec if tools_spec is not None else ts
        tool_executor = tool_executor if tool_executor is not None else ex

    agent = LLMAgent(
        model=model,
        strategy=strat,
        budget_tokens=budget,
        tools_spec=tools_spec,
        tool_executor=tool_executor,
        max_tool_steps=max_tool_steps,
        tool_choice=tool_choice,
    )
    # stamp metadata so downstream code (baseline_runner used getattr) works
    setattr(agent, "agent_kind", agent_kind)
    setattr(agent, "strategy_name", family_of(agent_kind))
    return agent
