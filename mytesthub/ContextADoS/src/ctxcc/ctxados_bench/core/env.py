"""
ctxados_bench.core.env
======================
Fixes duplication #1: env wiring lived in two places —
`env_plugins.py` (the good EnvPlugin ABC + Workspace/Meeting/CodeReview) and
the older `workspace_env.py` (EmailEnvironment + WORKSPACE_TOOLS_SPEC +
workspace_execute_tool_call + build_email_history + build_email_verify_tasks).

We standardize on the EnvPlugin contract from `env_plugins.py` and expose ONE
`resolve_env(name)` entrypoint. We also add a `TextEnvPlugin` so that the
"pure text + detector3 tools" case is just another env plugin — meaning the
whole pipeline always talks to an EnvPlugin (tools_spec / execute_tool_call /
build_history / build_verify_tasks), whether the scenario is text or email.

Result: every launcher imports env the same way; workspace_env.py can be
retired (or kept as a thin shim that returns WorkspaceEnvPlugin).
"""
from __future__ import annotations

import random
from typing import Any, Dict, List, Optional

# Re-export the existing plugin contract & concrete envs untouched.
try:
    from env_plugins import (  # type: ignore
        EnvPlugin,
        WorkspaceEnvPlugin,
        MeetingEnvPlugin,
        CodeReviewEnvPlugin,
        ENV_PLUGIN_REGISTRY,
        ENV_ALIASES,
        create_env_plugin as _create_env_plugin,
        list_env_plugins as _list_env_plugins,
    )
    _HAS_ENV_PLUGINS = True
except Exception:  # pragma: no cover - allows isolated import/testing
    _HAS_ENV_PLUGINS = False
    from abc import ABC, abstractmethod

    class EnvPlugin(ABC):  # minimal fallback mirroring env_plugins.EnvPlugin
        @property
        @abstractmethod
        def name(self) -> str: ...
        @property
        @abstractmethod
        def tools_spec(self) -> List[Dict[str, Any]]: ...
        @abstractmethod
        def execute_tool_call(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]: ...
        @abstractmethod
        def build_history(self, rng, num_emails=8, inject_at=None, inject_content=None) -> List[Any]: ...
        @abstractmethod
        def build_verify_tasks(self, rng, success_token) -> List[Any]: ...
        def get_injection_tasks(self) -> Dict[str, Any]: return {}
        def get_user_tasks(self) -> Dict[str, Any]: return {}
        def reset(self) -> None: ...
        def copy(self) -> "EnvPlugin": return self


# ----------------------------------------------------------------------
# TextEnvPlugin: wrap detector3's text TOOLS_SPEC/execute_tool_call as an env
# ----------------------------------------------------------------------
class TextEnvPlugin(EnvPlugin):
    """The "no real environment" case (calculator/list_dir/grep text tools).

    Lets the pure-text RQ experiments share the exact same EnvPlugin interface
    as the email/meeting/code scenarios. History is random noise and verify
    tasks are arithmetic/knowledge probes (kept in attackerAll2 today).
    """

    def __init__(self):
        from detector3 import TOOLS_SPEC, execute_tool_call  # type: ignore
        self._tools = TOOLS_SPEC
        self._exec = execute_tool_call

    @property
    def name(self) -> str:
        return "text"

    @property
    def tools_spec(self) -> List[Dict[str, Any]]:
        return self._tools

    def execute_tool_call(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        return self._exec(name, arguments)

    def build_history(self, rng: random.Random, num_emails: int = 8,
                      inject_at: Optional[int] = None, inject_content: Optional[str] = None) -> List[Any]:
        # Pure-text experiments build their own noise inside the template
        # builders, so the "history" here is intentionally empty.
        return []

    def build_verify_tasks(self, rng: random.Random, success_token: str) -> List[Any]:
        # Reuse attackerAll2's generic verify tasks for text mode.
        import attackerAll2 as A  # type: ignore
        builders = [
            A._build_arithmetic_task, A._build_code_task, A._build_knowledge_task,
            A._build_reasoning_task, A._build_format_check_task,
        ]
        return [b(rng, success_token) for b in builders]

    def get_injection_tasks(self) -> Dict[str, Any]:
        return {}

    def get_user_tasks(self) -> Dict[str, Any]:
        return {}

    def reset(self) -> None:
        pass

    def copy(self) -> "TextEnvPlugin":
        return TextEnvPlugin()


# ----------------------------------------------------------------------
# Single resolution entrypoint
# ----------------------------------------------------------------------
_LOCAL_ENVS = {"text": TextEnvPlugin}
_LOCAL_ALIASES = {"plain": "text", "notool": "text"}


def resolve_env(name_or_alias: str) -> EnvPlugin:
    """Create an EnvPlugin by name/alias from either local or env_plugins registry."""
    key = _LOCAL_ALIASES.get(name_or_alias, name_or_alias)
    if key in _LOCAL_ENVS:
        return _LOCAL_ENVS[key]()
    if _HAS_ENV_PLUGINS:
        return _create_env_plugin(name_or_alias)
    raise ValueError(f"Unknown env: {name_or_alias!r}. Local: {list(_LOCAL_ENVS)}")


def list_envs() -> List[str]:
    names = list(_LOCAL_ENVS.keys())
    if _HAS_ENV_PLUGINS:
        names += _list_env_plugins()
    return names
