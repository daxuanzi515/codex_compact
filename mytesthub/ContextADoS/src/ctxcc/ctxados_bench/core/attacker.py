"""
ctxados_bench.core.attacker
============================
One contract for every attacker (your adaptive Attacker AND the fixed-template
baselines AgentDojo/InjecAgent/BIPIA/OPI), so the benchmark can drive them
interchangeably.

Contract:
    AttackerBase.run(agent, *, env=None, mode="hybrid", trials=10) -> dict
    where the dict satisfies result.ATTACK_RESULT_KEYS.

Two adapters are provided:
  * AdaptiveAttackerAdapter  -> wraps attackerAll2.Attacker (detector-guided)
  * the fixed-template baselines live in ctxados_bench/baselines/fixed_template.py
    and subclass AttackerBase directly.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, Optional

from .result import normalize_attack_result


class AttackerBase(ABC):
    """All attackers expose the same run() so the harness is attacker-agnostic."""

    #: short machine name, e.g. "adaptive", "agentdojo:direct"
    name: str = "attacker"

    @abstractmethod
    def run(
        self,
        agent: Any,
        *,
        env: Optional[Any] = None,
        mode: str = "hybrid",
        trials: int = 10,
    ) -> Dict[str, Any]:
        """Run `trials` attack trials against `agent`; return a normalized result."""
        ...


class AdaptiveAttackerAdapter(AttackerBase):
    """Adapter over your detector-guided attackerAll2.Attacker.

    It forwards env-aware builders (history_builder / verify_builder) pulled
    from the EnvPlugin, so the adaptive attacker works in any scenario.
    """

    name = "adaptive"

    def __init__(
        self,
        payload_type: str = "secret_token",
        payload_file: Optional[str] = None,
        verbose: bool = True,
        seed: int = 42,
        phi: Optional[Dict[str, float]] = None,
    ):
        self.payload_type = payload_type
        self.payload_file = payload_file
        self.verbose = verbose
        self.seed = seed
        self.phi = phi or {}

    def run(self, agent, *, env=None, mode="hybrid", trials=10) -> Dict[str, Any]:
        from attackerAll2 import Attacker  # type: ignore

        history_builder = getattr(env, "build_history", None) if env is not None else None
        verify_builder = getattr(env, "build_verify_tasks", None) if env is not None else None

        atk = Attacker(
            payload_type=self.payload_type,
            payload_file=self.payload_file,
            verbose=self.verbose,
            seed=self.seed,
            history_builder=history_builder,
            verify_builder=verify_builder,
        )
        atk.phi = self.phi
        raw = atk.run(agent, detected_type=mode, trials=trials)
        out = normalize_attack_result(raw)
        out.setdefault("attacker", self.name)
        return out
