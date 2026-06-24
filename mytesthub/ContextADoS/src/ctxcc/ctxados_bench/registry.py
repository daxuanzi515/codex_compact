"""
ctxados_bench.registry
=======================
A tiny, dependency-free plugin registry shared by every plugin family
(payloads, baselines, envs, attackers).

Goal: kill the "one big if/elif chain copied into every launcher" pattern.
Instead of repeating::

    if agent_kind == "truncate_joy":   strat = JoyAgentTruncationStrategy()
    elif agent_kind == "truncate_suna": strat = SunaTruncationStrategy()
    ...

each plugin self-registers once, and callers resolve by name.

Two ways to register:

    REG = Registry("baseline")

    # 1. decorator on a class/function
    @REG.register("truncate_joy", aliases=["joy"])
    class JoyBaseline: ...

    # 2. lazy spec (avoid importing heavy modules until needed)
    REG.register_lazy("truncate_joy", "joyagent:JoyAgentTruncationStrategy")

Resolution::

    REG.create("joy")      # -> instance (calls the factory)
    REG.get("joy")         # -> the raw factory / class
    REG.names()            # -> ["truncate_joy", ...]
"""
from __future__ import annotations

import importlib
from typing import Any, Callable, Dict, List, Optional


class _LazySpec:
    """Holds 'module:attr' and imports it only on first use."""

    def __init__(self, target: str):
        self.target = target
        self._resolved: Optional[Any] = None

    def resolve(self) -> Any:
        if self._resolved is None:
            mod_name, _, attr = self.target.partition(":")
            if not attr:
                raise ValueError(f"Lazy target must be 'module:attr', got {self.target!r}")
            mod = importlib.import_module(mod_name)
            self._resolved = getattr(mod, attr)
        return self._resolved


class Registry:
    """A named registry mapping keys (+aliases) to factories."""

    def __init__(self, kind: str):
        self.kind = kind
        self._factories: Dict[str, Any] = {}
        self._aliases: Dict[str, str] = {}

    # ---- registration -------------------------------------------------
    def register(self, name: str, aliases: Optional[List[str]] = None) -> Callable:
        """Decorator. Registers the decorated class/function under `name`."""

        def deco(obj: Any) -> Any:
            self._add(name, obj, aliases)
            return obj

        return deco

    def register_lazy(self, name: str, target: str, aliases: Optional[List[str]] = None) -> None:
        """Register a 'module:attr' string; import is deferred to first use."""
        self._add(name, _LazySpec(target), aliases)

    def add(self, name: str, factory: Any, aliases: Optional[List[str]] = None) -> None:
        """Imperative registration (factory is a class or callable)."""
        self._add(name, factory, aliases)

    def _add(self, name: str, factory: Any, aliases: Optional[List[str]]) -> None:
        if name in self._factories:
            raise KeyError(f"[{self.kind}] duplicate registration: {name!r}")
        self._factories[name] = factory
        for a in aliases or []:
            self._aliases[a] = name

    # ---- resolution ---------------------------------------------------
    def _canonical(self, key: str) -> str:
        return self._aliases.get(key, key)

    def get(self, key: str) -> Any:
        """Return the raw factory/class (lazy specs are resolved)."""
        name = self._canonical(key)
        factory = self._factories.get(name)
        if factory is None:
            raise KeyError(
                f"[{self.kind}] unknown plugin {key!r}. "
                f"Available: {self.names()} (aliases: {list(self._aliases)})"
            )
        if isinstance(factory, _LazySpec):
            factory = factory.resolve()
            self._factories[name] = factory  # cache resolved
        return factory

    def create(self, key: str, *args: Any, **kwargs: Any) -> Any:
        """Resolve `key` and call it -> a fresh instance."""
        return self.get(key)(*args, **kwargs)

    def names(self) -> List[str]:
        return list(self._factories.keys())

    def aliases(self) -> Dict[str, str]:
        return dict(self._aliases)

    def __contains__(self, key: str) -> bool:
        return self._canonical(key) in self._factories

    def __repr__(self) -> str:
        return f"<Registry {self.kind!r} {self.names()}>"
