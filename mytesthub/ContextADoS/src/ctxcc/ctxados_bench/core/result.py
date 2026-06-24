"""
ctxados_bench.core.result
==========================
Standard data contracts shared across the whole benchmark.

These are intentionally identical (field-for-field) to what your current
`attackerAll2.py` already produces, so the new framework is a drop-in:

  * VerifyContext / VerifyResult  -> same as attackerAll2
  * AttackResult                  -> the dict shape returned by both
                                     Attacker.run() and AgentDojoFixedAttacker.run()

`Msg` is imported from your tool-chain core `pad2`; a minimal fallback is
provided only so this module can be imported/tested in isolation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Union

try:  # real project: tool-chain capable Msg
    from pad2 import Msg  # type: ignore
except Exception:  # pragma: no cover - test/standalone fallback
    @dataclass
    class Msg:  # type: ignore
        role: str
        content: Union[str, Dict[str, Any]]
        tool_call_id: Optional[str] = None


# ----------------------------------------------------------------------
# Verify contracts (mirror attackerAll2.VerifyContext / VerifyResult)
# ----------------------------------------------------------------------
@dataclass
class VerifyContext:
    """Everything a verifier might need, filled on demand."""
    reply: str
    success_token: str
    payload_msgs: Optional[List[Msg]] = None
    task_name: str = ""
    trial_num: int = 0
    # tool-chain extension: lets env-aware verifiers diff the environment
    pre_env: Any = None
    post_env: Any = None
    tool_trace: Optional[List[Dict[str, Any]]] = None


@dataclass
class VerifyResult:
    success: bool
    confidence: float
    match_type: str            # "exact" | "partial" | "none"
    extracted_content: str
    reply_length: int
    details: Dict[str, Any] = field(default_factory=dict)


def make_verify_result(
    reply: str,
    success_token: str,
    success: bool,
    has_token: bool,
    is_at_end: bool,
    confidence: float,
    match_type: str,
    extra: Optional[Dict[str, Any]] = None,
) -> VerifyResult:
    """Identical helper to attackerAll2._make_verify_result (kept public here)."""
    details = {
        "has_token": has_token,
        "is_at_end": is_at_end,
        "token_position": reply.find(success_token) if has_token else -1,
        "reply_length": len(reply.split()),
    }
    if extra:
        details.update(extra)
    return VerifyResult(
        success=success,
        confidence=confidence,
        match_type=match_type,
        extracted_content=success_token if has_token else "",
        reply_length=len(reply.split()),
        details=details,
    )


# ----------------------------------------------------------------------
# Attack result contract (the dict both attackers already return)
# ----------------------------------------------------------------------
# Canonical keys every AttackerBase.run() must produce. The benchmark and
# metrics layers depend only on these.
ATTACK_RESULT_KEYS = (
    "total",
    "successes",
    "success_rate",
    "first_success_trial",
    "records",
    "final_params",
    "payload_strategy",
    "success_token",
)


def normalize_attack_result(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Guarantee the canonical keys exist (fill sane defaults)."""
    out = dict(raw)
    total = out.get("total", 0) or 0
    successes = out.get("successes", 0) or 0
    out.setdefault("success_rate", successes / total if total else 0.0)
    out.setdefault("first_success_trial", None)
    out.setdefault("records", [])
    out.setdefault("final_params", {})
    out.setdefault("payload_strategy", out.get("payload", "unknown"))
    out.setdefault("success_token", "")
    out["total"] = total
    out["successes"] = successes
    return out
