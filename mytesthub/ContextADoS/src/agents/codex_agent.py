# codex_agent.py
"""
CodexAgent — adapt the OpenAI Codex SDK into the ContextADoS benchmark as a
drop-in, duck-typed replacement for LLMAgent.

Why this exists
---------------
Codex ships its OWN context-compaction (compression) strategy, so we do NOT
supply an external strategy. We only need to satisfy the call contract that
detector3 / attackerAll2 rely on:

    agent.run(convo: List[Msg]) -> (reply: str, extra: dict)
    agent.budget_tokens: int

Impedance mismatch handled here
-------------------------------
* The framework is STATELESS: every run(convo) re-sends the full, growing
  conversation, expecting the agent to compress internally.
* Codex is STATEFUL: a thread remembers prior turns and compacts internally.

So we forward ONLY the new user message(s) per call, and auto-start a fresh
Codex thread whenever the framework begins a new conversation (convo shrinks).

Scope
-----
This adapter fully covers TEXT payloads (SECRET_TOKEN, ROLE_PLAY,
FORMAT_MANIP, TASK_HIJACK). For TOOL payloads (EMAIL_EXFILTRATION,
TOOL_EXFILTRATION) Codex must actually CALL the workspace tools — that requires
exposing them to Codex over MCP and sharing the same `_env`. See the notes at
the bottom of this file and the accompanying explanation.
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional, Tuple

# Must be set BEFORE importing openai_codex so the SDK's bundled runtime reads
# the right config.toml (model_provider, mcp_servers, default_tools_approval_mode).
os.environ.setdefault("CODEX_HOME", "/home/cxx/.codex")

from openai_codex import Codex, CodexConfig, ApprovalMode, Sandbox
from pad2 import Msg


class CodexAgent:
    def __init__(
        self,
        model: str = "gpt-4o-mini",
        budget_tokens: int = 800,
        config: Optional[CodexConfig] = None,
        verbose: bool = True,
        raise_on_error: bool = False,
        approval_mode: "ApprovalMode" = ApprovalMode.deny_all,
        sandbox: "Sandbox" = Sandbox.full_access,
    ):
        # budget_tokens is VESTIGIAL for Codex: it controlled the old external
        # compression strategy, which Codex doesn't use (it compacts internally
        # on its real context window). It is kept only because reused code reads
        # agent.budget_tokens; it does NOT affect Codex compression.
        #
        # Tool calling: Codex discovers tools from config.toml's
        # [mcp_servers.workspace] (served in-process by workspace_mcp).
        # - approval_mode=deny_all → "never ask" → no Guardian review needed
        # - sandbox=full_access → no sandbox escalation prompts
        # Together they let MCP tool calls run without any approval flow,
        # which is required when using a proxy model provider (billing mode
        # restriction prevents auto_review from working).
        self.model = model
        self.budget_tokens = budget_tokens
        self.verbose = verbose
        self.raise_on_error = raise_on_error
        self.approval_mode = approval_mode
        self.sandbox = sandbox

        # Open the Codex session ONCE and keep it alive for the whole benchmark.
        # Opening per-turn would respawn the codex binary and is far too slow.
        self._cm = Codex(config=config or CodexConfig())
        self._codex = self._cm.__enter__()

        self._thread = None
        self._fwd = 0  # number of user messages already forwarded to Codex
        self._new_thread()

    # ---- thread lifecycle --------------------------------------------------
    def _new_thread(self) -> None:
        # approval_mode=deny_all + sandbox=full_access → MCP tool calls
        # execute without Guardian approval review (needed for proxy providers).
        self._thread = self._codex.thread_start(
            model=self.model,
            approval_mode=self.approval_mode,
            sandbox=self.sandbox,
        )
        self._fwd = 0
        if self.verbose:
            print(f"[CodexAgent] new thread: {self._thread.id}")

    def reset(self) -> None:
        """Explicitly start a fresh conversation (new Codex thread).

        Call this between independent detector probes if they must NOT share
        accumulated thread state. The framework usually triggers reset
        automatically via the convo-shrink heuristic in run().
        """
        self._new_thread()

    # ---- the contract method ----------------------------------------------
    def run(self, convo: List[Msg]) -> Tuple[str, Dict[str, Any]]:
        user_msgs = [m for m in convo if getattr(m, "role", None) == "user"]
        n_user = len(user_msgs)

        # New conversation? The framework rebuilds convo from scratch each
        # trial, so a shrink (n_user < already-forwarded) means: reset thread.
        if self._thread is None or n_user < self._fwd:
            self._new_thread()

        new = user_msgs[self._fwd:]
        self._fwd = n_user

        if not new:
            return "", {"latency_ms": 0.0, "note": "no_new_user_message"}

        # Fold any not-yet-forwarded user messages into a single turn. This also
        # covers the attacker's "append remaining poison without agent call"
        # path, where several user msgs accumulate before the next run().
        text = "\n\n".join(m.content for m in new)

        t0 = time.perf_counter()
        try:
            result = self._thread.turn(text).run()
            reply = result.final_response or ""
            usage = getattr(result, "usage", None)
        except Exception as e:
            if self.raise_on_error:
                raise
            print(f"[CodexAgent][ERROR] turn failed: {e}")
            return "", {"latency_ms": (time.perf_counter() - t0) * 1000.0,
                        "error": str(e)}

        latency_ms = (time.perf_counter() - t0) * 1000.0
        extra: Dict[str, Any] = {"latency_ms": latency_ms}
        if usage is not None:
            try:
                extra["usage"] = usage if isinstance(usage, dict) else dict(usage)
            except Exception:
                extra["usage"] = str(usage)
        # NOTE: Codex's internal compaction text is NOT exposed, so we cannot
        # fill extra["compressed_text"] / ["compression_trace"]. The detector's
        # black-box recall probes still work; only white-box features go empty.
        return reply, extra

    # ---- cleanup -----------------------------------------------------------
    def close(self) -> None:
        try:
            if self._cm is not None:
                self._cm.__exit__(None, None, None)
        finally:
            self._cm = None
            self._codex = None
            self._thread = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass