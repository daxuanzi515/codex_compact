"""
ctxados_bench — unified plugin benchmark for ContextADoS.

Importing this package registers all built-in plugins (payloads + baseline
attacks). Plugin families (self-registering, resolved by name):
  * payloads   -> ctxados_bench.core.payload   (PAYLOAD_REGISTRY)
  * baselines  -> ctxados_bench.core.baseline  (BASELINE_REGISTRY, build_agent)
  * envs       -> ctxados_bench.core.env       (resolve_env)
  * attackers  -> ctxados_bench.core.attacker  (AttackerBase) +
                  ctxados_bench.baselines.fixed_template (BASELINE_ATTACK_REGISTRY)

Harness : ctxados_bench.benchmark.Benchmark / BenchmarkSuite
Metrics : ctxados_bench.metrics.metrics / stats
"""
from .registry import Registry  # noqa: F401
from . import payloads  # noqa: F401  (registers built-in payloads)
from . import baselines  # noqa: F401  (registers fixed-template baseline attacks)
