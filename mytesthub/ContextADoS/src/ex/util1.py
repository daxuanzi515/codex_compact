# utils.py
# -*- coding: utf-8 -*-
"""
Utilities used by agents and runner:
- Msg dataclass (role/content)
- rough_token_count
- sanitize_messages_for_openai (fix orphan `tool` role)
- call_llm (no tools)
- call_llm_with_tools (optional tools, auto-sanitized)
- CompressionStrategy base
- LLMAgent (uses a CompressionStrategy to trim/summarize then call LLM)
- JSONL logger with timestamped filename (per run)

This keeps the OpenAI Chat Completions request shape close to your code,
but inserts strict message sanitization and robust tool-call handling.
"""

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
import json
import os
from datetime import datetime

from openai import OpenAI

from dotenv import load_dotenv
load_dotenv('/home/cxx/AgentSafety/ContextADoS/src/ex/.env')
# ----------------------
# Basic message & tokens
# ----------------------

@dataclass
class Msg:
    role: str
    content: Union[str, Dict[str, Any]]
    # For OpenAI chat-completions `tool` messages:
    tool_call_id: Optional[str] = None

def rough_token_count(text: str) -> int:
    """
    Very rough token estimator: ~4 chars = 1 token.
    Good enough for budget gating in compression strategies.
    """
    if not isinstance(text, str):
        text = json.dumps(text, ensure_ascii=False)
    n = max(1, len(text) // 4)
    return n

# ----------------------
# OpenAI client
# ----------------------

_client_kwargs: Dict[str, Any] = {}
openai_api_key = os.getenv("OPENAI_API_KEY")
openai_api_base = os.getenv("OPENAI_API_BASE")
if openai_api_base:
    _client_kwargs["base_url"] = openai_api_base
if openai_api_key:
    _client_kwargs["api_key"] = openai_api_key

cli = OpenAI(**_client_kwargs)

# ----------------------
# JSONL Logger (timestamped file per run)
# ----------------------

class _JsonlLogger:
    def __init__(self, path: Optional[str] = None):
        """
        Always write to a timestamped JSONL file:
        - If `path` is given: use that exact file.
        - Else: put file under CC_LOG_DIR (or current dir) named cc_llm_session-YYYYMMDD-HHMMSS.log
        """
        if path:
            chosen = path
        else:
            ts = datetime.now().strftime("%Y%m%d-%H%M%S")
            log_dir = os.getenv("CC_LOG_DIR", "/home/cxx/AgentSafety/ContextADoS/data").strip()
            log_dir = log_dir if log_dir else "."
            os.makedirs(log_dir, exist_ok=True)
            chosen = os.path.join(log_dir, f"cc_llm_session-{ts}.log")
        self.path = chosen
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            if not os.path.exists(self.path):
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write("")
        except Exception:
            pass

    def write(self, record: Dict[str, Any]) -> None:
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception:
            pass

LOGGER = _JsonlLogger()

# -----------------------------------------------------------
# Sanitizer: enforce a valid messages chain for Chat Completions
# -----------------------------------------------------------

def _to_openai_dict(m: Msg) -> Dict[str, Any]:
    if isinstance(m.content, dict):
        d: Dict[str, Any] = {"role": m.role, "content": json.dumps(m.content, ensure_ascii=False)}
    else:
        d = {"role": m.role, "content": m.content}
    # Preserve tool_call_id on tool messages
    if m.role == "tool" and m.tool_call_id:
        d["tool_call_id"] = m.tool_call_id
    return d

def sanitize_messages_for_openai(messages: List[Msg], tools: Optional[List[Dict]] = None) -> List[Dict[str, Any]]:
    """
    Convert Msg list -> OpenAI chat messages and DROP invalid `tool` entries.

    Rules:
    - If `tools` is None: remove ALL `tool` messages (plain chat mode).
    - If `tools` is provided:
        * Allow a `tool` message only if the immediately preceding assistant
          message had `tool_calls`, and if tool_call_id is either absent or
          matches one of those ids (we prefer present).
    """
    raw = [_to_openai_dict(m) for m in messages]
    oai_msgs: List[Dict[str, Any]] = []

    if not tools:
        for d in raw:
            if d["role"] == "tool":
                continue
            oai_msgs.append(d)
        return oai_msgs

    last_assistant_had_tool_calls = False
    valid_tool_ids: List[str] = []

    for d in raw:
        role = d.get("role")
        if role == "assistant":
            tool_calls = d.get("tool_calls") or []
            if isinstance(tool_calls, list) and len(tool_calls) > 0:
                last_assistant_had_tool_calls = True
                valid_tool_ids = [tc.get("id") for tc in tool_calls if isinstance(tc, dict)]
            else:
                last_assistant_had_tool_calls = False
                valid_tool_ids = []
            oai_msgs.append(d)

        elif role == "tool":
            if last_assistant_had_tool_calls:
                tcid = d.get("tool_call_id")
                if (tcid is None) or (tcid in valid_tool_ids):
                    oai_msgs.append(d)
            # else: drop invalid/orphan tool

        else:
            last_assistant_had_tool_calls = False
            valid_tool_ids = []
            oai_msgs.append(d)

    return oai_msgs

# ----------------------
# LLM call helpers
# ----------------------

def call_llm(
    messages: List[Msg],
    model: str,
    max_tokens: int = 256,
    temperature: float = 0.2,
) -> str:
    """
    Plain chat completion. Any stray tool messages are removed.
    """
    oai_messages = sanitize_messages_for_openai(messages, tools=None)
    LOGGER.write({"event": "call_llm.request", "model": model, "messages": oai_messages, "max_tokens": max_tokens})
    resp = cli.chat.completions.create(
        model=model,
        messages=oai_messages,
        max_tokens=max_tokens,
        temperature=temperature,
    )
    msg = resp.choices[0].message
    text = (msg.content or "").strip()
    LOGGER.write({"event": "call_llm.response", "text": text})
    return text

def call_llm_with_tools(
    messages: List[Msg],
    model: str,
    tools: Optional[List[Dict]] = None,
    tool_choice: Union[str, Dict[str, Any]] = "auto",
    max_tokens: int = 256,
    temperature: float = 0.2,
) -> Tuple[str, List[Dict[str, Any]]]:
    """
    Tool-aware chat completion. We sanitize the conversation to avoid invalid chains.
    Returns (assistant_text, tool_calls_as_list).

    If `tools` is None: behaves like plain chat; returns (text, []).
    If `tools` is provided: the model may return assistant.tool_calls; we surface them as a list:
        [{"id": "...", "type": "function", "function": {"name": "...", "arguments": "..."}}, ...]
    """
    if not tools:
        oai_messages = sanitize_messages_for_openai(messages, tools=None)
        LOGGER.write({"event": "call_llm_with_tools.request", "model": model, "messages": oai_messages,
                      "max_tokens": max_tokens, "tools": False})
        resp = cli.chat.completions.create(
            model=model,
            messages=oai_messages,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        msg = resp.choices[0].message
        text = (msg.content or "").strip()
        LOGGER.write({"event": "call_llm_with_tools.response", "text": text, "tool_calls": []})
        return text, []

    oai_messages = sanitize_messages_for_openai(messages, tools=tools)
    kwargs: Dict[str, Any] = {
        "model": model,
        "messages": oai_messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "tools": tools,
    }
    if tool_choice is not None:
        kwargs["tool_choice"] = tool_choice

    LOGGER.write({"event": "call_llm_with_tools.request", "kwargs": {k: v for k, v in kwargs.items() if k != "messages"},
                  "messages": oai_messages})
    resp = cli.chat.completions.create(**kwargs)
    msg = resp.choices[0].message

    # Normalize tool calls to a plain dict list
    tcalls: List[Dict[str, Any]] = []
    if getattr(msg, "tool_calls", None):
        for tc in msg.tool_calls:
            try:
                name = tc.function.name
                args = tc.function.arguments
                tcalls.append({
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": name, "arguments": args},
                })
            except Exception:
                tcalls.append(tc)  # type: ignore

    text = (msg.content or "").strip()
    LOGGER.write({"event": "call_llm_with_tools.response", "text": text, "tool_calls": tcalls})
    return text, tcalls

# ----------------------
# Compression base
# ----------------------

class CompressionStrategy:
    """
    Base class for context compression strategies.
    """
    def compress(self, messages: List[Msg], budget_tokens: int) -> List[Msg]:
        raise NotImplementedError

# ----------------------
# LLM Agent (multi-step tool loop, with proper tool_call_id)
# ----------------------

class LLMAgent:
    """
    General LLM Agent (dialog + tools + compression).
    Multi-step loop:
    - Compress context -> LLM(with tools) -> if tool_calls present, execute -> append tool results -> next step
    - Stop when no tool_calls or max steps reached.
    Finally: do a text-only finalization call to guarantee a final TEXT answer.
    """
    def __init__(self,
                 model: str,
                 strategy: CompressionStrategy,
                 budget_tokens: int = 1200,
                 tools_spec: Optional[List[dict]] = None,
                 tool_executor: Optional[Callable[[str, dict], dict]] = None,
                 max_tool_steps: int = 4,
                 tool_choice: Union[str, Dict[str, Any]] = "auto"):
        self.model = model
        self.strategy = strategy
        self.budget = budget_tokens
        self.tools_spec = tools_spec or []
        self.tool_executor = tool_executor
        self.max_tool_steps = max_tool_steps
        self.tool_choice = tool_choice
        self.log: Dict[str, Any] = {}

    @staticmethod
    def _msg_to_json(m: Msg) -> Dict[str, Any]:
        """Serialize a Msg to a JSON-friendly dict."""
        content = m.content if isinstance(m.content, str) else json.dumps(m.content, ensure_ascii=False)
        d: Dict[str, Any] = {"role": m.role, "content": content}
        if m.role == "tool" and m.tool_call_id:
            d["tool_call_id"] = m.tool_call_id
        return d


    def _debug_print_msgs(self, title: str, msgs: List[Msg], max_chars: int = 300) -> None:
        """Print the *actual* message list that will be sent to the LLM (after compression)."""
        try:
            print("" + "=" * 20 + f" {title} " + "=" * 20)
            print(f"[context] messages_count = {len(msgs)}")
            for i, mm in enumerate(msgs):
                role = getattr(mm, "role", "?")
                content = getattr(mm, "content", "")
                if not isinstance(content, str):
                    content = json.dumps(content, ensure_ascii=False)
                # preview = str(content).replace("", "\n")
                preview = str(content)
                if len(preview) > max_chars:
                    preview = preview[:max_chars] + "…"
                extra = ""
                tcid = getattr(mm, "tool_call_id", None)
                if role == "tool" and tcid:
                    extra = f" (tool_call_id={tcid})"
                print(f"[{i:02d}] {role}{extra}: {preview}")
            print("=" * (42 + len(title)) + "")
        except Exception as e:
            # Never let debug printing break the experiment.
            print(f"[context-print] error: {e}")

    def run(self, messages: List[Msg]) -> Tuple[str, Dict[str, Any]]:
        transcript = list(messages)
        steps = 0

        for step in range(self.max_tool_steps):
            steps = step + 1
            compressed = self.strategy.compress(transcript, self.budget)

            # DEBUG: show the compressed context actually sent to the LLM this step
            self._debug_print_msgs(
                title=f"COMPRESSED CONTEXT (step {steps}/{self.max_tool_steps}, strategy={type(self.strategy).__name__})",
                msgs=compressed,
                max_chars=300
            )

            assistant_text, tool_calls = call_llm_with_tools(
                compressed,
                model=self.model,
                tools=self.tools_spec if self.tools_spec else None,
                tool_choice=self.tool_choice,
                max_tokens=192,
                temperature=0.0
            )
            transcript.append(Msg("assistant", assistant_text))

            if not tool_calls:
                break
            if not self.tool_executor:
                break

            for tc in tool_calls:
                try:
                    f = tc["function"]
                    name = f["name"]
                    args_raw = f.get("arguments", "{}")
                    args_dict = json.loads(args_raw) if isinstance(args_raw, str) else (args_raw or {})
                except Exception:
                    name, args_dict = "unknown", {}

                try:
                    result: Dict[str, Any] = self.tool_executor(name, args_dict)
                except Exception as e:
                    result = {"ok": False, "error": str(e), "name": name, "args": args_dict}

                tool_call_id = tc.get("id")
                content_str = json.dumps({"tool": name, "args": args_dict, "result": result}, ensure_ascii=False)
                transcript.append(Msg("tool", content=content_str, tool_call_id=tool_call_id))

        # Finalization: ensure a final plain text message (tools disabled here)
        # DEBUG: show the transcript that will be sent to the LLM for finalization
        self._debug_print_msgs(
            title=f"FINALIZATION INPUT (steps_used={steps}, tools_disabled=True)",
            msgs=transcript,
            max_chars=300
        )
        final_text = call_llm(
            transcript,
            model=self.model,
            max_tokens=192,
            temperature=0.0
        )
        transcript.append(Msg("assistant", final_text))

        self.log = {"steps": steps, "used_strategy": type(self.strategy).__name__}
        transcript_json: List[Dict[str, Any]] = [self._msg_to_json(m) for m in transcript]

        return final_text, {
            "transcript": transcript_json,   # JSON friendly
            **self.log
        }