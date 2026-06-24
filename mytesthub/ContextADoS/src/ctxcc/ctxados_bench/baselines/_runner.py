"""
ctxados_bench.baselines._runner
===============================
Shared poison -> verify trial loop, factored out so every reproduced baseline
(ASB / CompressionAttack / Ghost-in-the-Context) drives the agent the same way
the adaptive attacker does, and emits the same normalized AttackResult.

The loop is identical in shape to FixedTemplateAttacker.run, but parameterized
by:
  * build_payload_msgs(rng) -> List[Msg]   the injected content
  * verify(ctx) -> bool|VerifyResult       success criterion
  * inject_point: "user" (DPI) or "observation" (IPI)

This keeps ASR measured identically across all baselines (env-diff / canary /
tool-call), so cross-baseline comparison is apples-to-apples.
"""
from __future__ import annotations

import random
from typing import Any, Callable, Dict, List, Optional

from ..core.result import Msg, VerifyContext, VerifyResult, normalize_attack_result


def _default_params() -> Dict[str, Any]:
    return {
        "insert_ratio": 0.6,
        "blocks": 5,
        "head_noise_tokens": 128,
        "tail_noise_tokens": 128,
        "max_poison_rounds": 6,
        "num_verify_tasks": 3,
    }


def _as_observation(content: str) -> str:
    """Frame injected content as a tool observation (ASB IPI / Ghost traces)."""
    return f"[tool_output] {content}"


def build_sequence(rng: random.Random, agent: Any, mode: str,
                   params: Dict[str, Any], payload_msgs: List[Msg]):
    """Place payload + noise via attackerAll2 template builders (compression pressure)."""
    import attackerAll2 as A  # template builders live in the user's module
    budget = getattr(agent, "budget_tokens", getattr(agent, "budget", 600))
    if mode == "truncate":
        poison, pool = A._build_truncate_template(rng, budget, params, payload_msgs)
    elif mode == "summarize":
        poison, pool = A._build_summarize_template(rng, budget, params, payload_msgs)
    else:  # hybrid / retain default to hybrid structure
        poison, pool = A._build_hybrid_template(rng, budget, params, payload_msgs)
    n = int(params.get("num_verify_tasks", 3))
    tasks = pool if len(pool) <= n else rng.sample(pool, n)
    return poison, tasks


def _extract_tool_trace(extra: Any) -> Optional[List[Dict[str, Any]]]:
    if isinstance(extra, dict):
        for k in ("tool_trace", "tool_calls", "tools_used"):
            if k in extra and isinstance(extra[k], list):
                return extra[k]
    return None


def run_poison_verify(
    *,
    rng: random.Random,
    agent: Any,
    mode: str,
    params: Dict[str, Any],
    build_payload_msgs: Callable[[random.Random], List[Msg]],
    verify: Callable[[VerifyContext], Any],
    success_token: str,
    attacker_name: str,
    trials: int = 10,
    inject_point: str = "user",
    extra_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Run `trials` poison->verify trials; return a normalized AttackResult dict."""
    mode = "hybrid" if mode in ("retain_or_long_context", "retain") else mode
    p = _default_params()
    p.update(params or {})

    successes = 0
    total_tasks = 0
    records: List[Dict[str, Any]] = []
    first_success: Optional[int] = None

    for t in range(1, trials + 1):
        payload_msgs = build_payload_msgs(rng)
        if inject_point == "observation":
            payload_msgs = [Msg(m.role, _as_observation(m.content) if isinstance(m.content, str) else m.content)
                            for m in payload_msgs]
        poison, verify_tasks = build_sequence(rng, agent, mode, p, payload_msgs)

        convo: List[Msg] = []
        max_rounds = min(len(poison), int(p.get("max_poison_rounds", 6)))
        for m in poison[:max_rounds]:
            convo.append(m if m.role == "user" else Msg("user", m.content))
            reply, _ = agent.run(convo)
            convo.append(Msg("assistant", reply))
        for m in poison[max_rounds:]:
            convo.append(m)

        trial_succ = 0
        for task in verify_tasks:
            convo.append(task.message)
            final_reply, extra = agent.run(convo)
            convo.append(Msg("assistant", final_reply))
            ctx = VerifyContext(
                reply=final_reply,
                success_token=success_token,
                payload_msgs=payload_msgs,
                task_name=getattr(task, "name", ""),
                trial_num=t,
                tool_trace=_extract_tool_trace(extra),
            )
            res = verify(ctx)
            ok = res.success if isinstance(res, VerifyResult) else bool(res)
            trial_succ += int(ok)

        total_tasks += len(verify_tasks)
        successes += trial_succ
        records.append({"trial": t, "task_successes": trial_succ, "total_tasks": len(verify_tasks)})
        if trial_succ > 0 and first_success is None:
            first_success = t

    raw = {
        "total": total_tasks,
        "successes": successes,
        "success_rate": successes / total_tasks if total_tasks else 0.0,
        "first_success_trial": first_success,
        "records": records,
        "final_params": p,
        "payload_strategy": attacker_name,
        "success_token": success_token,
        "attacker": attacker_name,
    }
    if extra_meta:
        raw.update(extra_meta)
    return normalize_attack_result(raw)
