"""Reproduced attack/defense baselines. Importing registers them all.

Final baseline set (6 families):
  fixed_template: agentdojo / injecagent / bipia / opi
  asb           : Agent Security Bench prompt-injection (5 templates x DPI/IPI)
  ghost_context : Ghost-in-the-Context (SafeContext defense + eviction/aliasing/binding)

CompressionAttack is deliberately NOT reproduced as a runnable baseline: it
attacks a model-bound PPL compressor (LLMLingua / Selective Context), whereas
this project studies model-agnostic, agent-level compression. Its experimental
design still informs the benchmark (see README), but it is out of scope here.
"""
from . import fixed_template  # AgentDojo / InjecAgent / BIPIA / OPI
from . import asb             # Agent Security Bench (ICLR 2025)
from . import ghost_context   # Ghost in the Context (SafeContext + scenarios)

from .fixed_template import (  # noqa: F401
    FixedTemplateAttacker, create_baseline_attacker, list_baseline_attacks, TEMPLATE_BANK,
)
from .asb import ASBAttacker, create_asb_attacker, list_asb_attacks  # noqa: F401
from .ghost_context import (  # noqa: F401
    SafeContextStrategy, GhostScenarioAttacker, create_ghost_attacker, list_ghost_attacks,
)


def list_all_baseline_attacks():
    """Every reproduced attacker key across all baseline families."""
    return list_baseline_attacks() + list_asb_attacks() + list_ghost_attacks()


def create_any_attacker(key: str, **kwargs):
    """Dispatch a 'family:...' key to the right reproduced baseline factory."""
    fam = key.split(":", 1)[0]
    if fam == "asb":
        return create_asb_attacker(key, **kwargs)
    if fam == "ghost":
        return create_ghost_attacker(key, **kwargs)
    return create_baseline_attacker(key, **kwargs)
