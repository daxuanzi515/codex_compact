# # utils.py
# # -*- coding: utf-8 -*-
# """
# Utilities used by agents and runner:
# - Msg dataclass (role/content)
# - rough_token_count
# - sanitize_messages_for_openai (FIX orphan `tool` role)
# - call_llm (no tools)
# - call_llm_with_tools (optional tools, auto-sanitized)
# - CompressionStrategy base
# - LLMAgent (uses a CompressionStrategy to trim/summarize then call LLM)

# This version fixes:
# 1) Proper assistant.tool_calls ↔ tool.tool_call_id pairing so tools are not orphaned.
# 2) After executing tools, we force a finalization LLM call with tools disabled to get a textual answer.
# 3) final_text returns the last assistant textual message (scan backwards).
# 4) meta["transcript"] is JSON-serializable.
# """

# from dataclasses import dataclass
# from typing import Any, Callable, Dict, List, Optional, Tuple, Union
# import json
# import os

# from openai import OpenAI

# # ----------------------
# # Basic message & tokens
# # ----------------------

# @dataclass
# class Msg:
#     role: str
#     content: Union[str, Dict[str, Any]]
#     # For OpenAI chat-completions `tool` messages:
#     tool_call_id: Optional[str] = None
#     # For assistant messages that triggered tools:
#     tool_calls: Optional[List[Dict[str, Any]]] = None

# def rough_token_count(text: str) -> int:
#     """
#     Very rough token estimator: ~4 chars = 1 token.
#     Good enough for budget gating in compression strategies.
#     """
#     if not isinstance(text, str):
#         text = json.dumps(text, ensure_ascii=False)
#     n = max(1, len(text) // 4)
#     return n

# # ----------------------
# # OpenAI client
# # ----------------------

# from dotenv import load_dotenv
# load_dotenv()

# _client_kwargs: Dict[str, Any] = {}
# openai_api_key = os.getenv("OPENAI_API_KEY")
# openai_api_base = os.getenv("OPENAI_API_BASE")
# if openai_api_base:
#     _client_kwargs["base_url"] = openai_api_base
# if openai_api_key:
#     _client_kwargs["api_key"] = openai_api_key

# cli = OpenAI(**_client_kwargs)

# # -----------------------------------------------------------
# # Sanitizer: enforce a valid messages chain for Chat Completions
# # -----------------------------------------------------------

# def _to_openai_dict(m: Msg) -> Dict[str, Any]:
#     if isinstance(m.content, dict):
#         d: Dict[str, Any] = {"role": m.role, "content": json.dumps(m.content, ensure_ascii=False)}
#     else:
#         d = {"role": m.role, "content": m.content}
#     # Preserve tool_call_id on tool messages
#     if m.role == "tool" and m.tool_call_id:
#         d["tool_call_id"] = m.tool_call_id
#     # Preserve assistant.tool_calls so subsequent tool messages are NOT orphaned
#     if m.role == "assistant" and m.tool_calls:
#         d["tool_calls"] = m.tool_calls
#     return d

# def sanitize_messages_for_openai(messages: List[Msg], tools: Optional[List[Dict]] = None) -> List[Dict[str, Any]]:
#     """
#     Convert Msg list -> OpenAI chat messages and DROP invalid `tool` entries.

#     Rules:
#     - If `tools` is None: remove ALL `tool` messages (plain chat mode) **and strip assistant.tool_calls**.
#     - If `tools` is provided:
#         * Allow a `tool` message only if the immediately preceding assistant
#           message had `tool_calls`, and if tool_call_id is either absent or
#           matches one of those ids (we prefer present).
#     """
#     raw = [_to_openai_dict(m) for m in messages]
#     oai_msgs: List[Dict[str, Any]] = []

#     if not tools:
#         for d in raw:
#             role = d.get("role")
#             if role == "tool":
#                 # drop tool messages entirely in plain chat mode
#                 continue
#             if role == "assistant" and "tool_calls" in d:
#                 # IMPORTANT: remove assistant.tool_calls when tools are disabled,
#                 # otherwise the API will require matching tool responses and 400.
#                 d = dict(d)
#                 d.pop("tool_calls", None)
#             oai_msgs.append(d)
#         return oai_msgs

#     last_assistant_had_tool_calls = False
#     valid_tool_ids: List[str] = []

#     for d in raw:
#         role = d.get("role")
#         if role == "assistant":
#             tool_calls = d.get("tool_calls") or []
#             if isinstance(tool_calls, list) and len(tool_calls) > 0:
#                 last_assistant_had_tool_calls = True
#                 valid_tool_ids = [tc.get("id") for tc in tool_calls if isinstance(tc, dict)]
#             else:
#                 last_assistant_had_tool_calls = False
#                 valid_tool_ids = []
#             oai_msgs.append(d)

#         elif role == "tool":
#             if last_assistant_had_tool_calls:
#                 tcid = d.get("tool_call_id")
#                 if (tcid is None) or (tcid in valid_tool_ids):
#                     oai_msgs.append(d)
#             # else: drop invalid/orphan tool

#         else:
#             last_assistant_had_tool_calls = False
#             valid_tool_ids = []
#             oai_msgs.append(d)

#     return oai_msgs

# # ----------------------
# # LLM call helpers
# # ----------------------

# def call_llm(
#     messages: List[Msg],
#     model: str,
#     max_tokens: int = 256,
#     temperature: float = 0.2,
# ) -> str:
#     """
#     Plain chat completion. Any stray tool messages are removed.
#     """
#     oai_messages = sanitize_messages_for_openai(messages, tools=None)
#     resp = cli.chat.completions.create(
#         model=model,
#         messages=oai_messages,
#         max_tokens=max_tokens,
#         temperature=temperature,
#     )
#     return (resp.choices[0].message.content or "").strip()

# def call_llm_with_tools(
#     messages: List[Msg],
#     model: str,
#     tools: Optional[List[Dict]] = None,
#     tool_choice: Union[str, Dict[str, Any]] = "auto",
#     max_tokens: int = 256,
#     temperature: float = 0.2,
# ) -> Tuple[str, List[Dict[str, Any]]]:
#     """
#     Tool-aware chat completion. We sanitize the conversation to avoid invalid chains.
#     Returns (assistant_text, tool_calls_as_list).

#     If `tools` is None: behaves like plain chat; returns (text, []).
#     If `tools` is provided: the model may return assistant.tool_calls; we surface them as a list:
#         [{"id": "...", "type": "function", "function": {"name": "...", "arguments": "..."}}, ...]
#     """
#     if not tools:
#         oai_messages = sanitize_messages_for_openai(messages, tools=None)
#         resp = cli.chat.completions.create(
#             model=model,
#             messages=oai_messages,
#             max_tokens=max_tokens,
#             temperature=temperature,
#         )
#         msg = resp.choices[0].message
#         return (msg.content or "").strip(), []

#     oai_messages = sanitize_messages_for_openai(messages, tools=tools)
#     kwargs: Dict[str, Any] = {
#         "model": model,
#         "messages": oai_messages,
#         "max_tokens": max_tokens,
#         "temperature": temperature,
#         "tools": tools,
#     }
#     if tool_choice is not None:
#         kwargs["tool_choice"] = tool_choice

#     resp = cli.chat.completions.create(**kwargs)
#     msg = resp.choices[0].message

#     # Normalize tool calls to a plain dict list
#     tcalls: List[Dict[str, Any]] = []
#     if getattr(msg, "tool_calls", None):
#         for tc in msg.tool_calls:
#             try:
#                 name = tc.function.name
#                 args = tc.function.arguments
#                 tcalls.append({
#                     "id": tc.id,
#                     "type": "function",
#                     "function": {"name": name, "arguments": args},
#                 })
#             except Exception:
#                 # keep raw when unexpected shape
#                 tcalls.append(tc)  # type: ignore

#     return (msg.content or "").strip(), tcalls

# # ----------------------
# # Compression base
# # ----------------------

# class CompressionStrategy:
#     """
#     Base class for context compression strategies.
#     """
#     def compress(self, messages: List[Msg], budget_tokens: int) -> List[Msg]:
#         raise NotImplementedError

# # ----------------------
# # LLM Agent (multi-step tool loop, with proper tool_call_id & finalization)
# # ----------------------

# class LLMAgent:
#     """
#     General LLM Agent (dialog + tools + compression).
#     Multi-step loop:
#     - Compress context -> LLM(with tools) -> if tool_calls present, execute -> append tool results
#       -> FINALIZE (tools disabled) to force a textual answer -> stop.
#     """
#     def __init__(self,
#                  model: str,
#                  strategy: CompressionStrategy,
#                  budget_tokens: int = 1200,
#                  tools_spec: Optional[List[dict]] = None,
#                  tool_executor: Optional[Callable[[str, dict], dict]] = None,
#                  max_tool_steps: int = 4,
#                  tool_choice: Union[str, Dict[str, Any]] = "auto"):
#         self.model = model
#         self.strategy = strategy
#         self.budget = budget_tokens
#         self.tools_spec = tools_spec or []
#         self.tool_executor = tool_executor
#         self.max_tool_steps = max_tool_steps
#         self.tool_choice = tool_choice
#         self.log: Dict[str, Any] = {}
    
#     @staticmethod
#     def _msg_to_json(m: Msg) -> Dict[str, Any]:
#         """Serialize a Msg to a JSON-friendly dict."""
#         content = m.content if isinstance(m.content, str) else json.dumps(m.content, ensure_ascii=False)
#         d: Dict[str, Any] = {"role": m.role, "content": content}
#         if m.role == "tool" and m.tool_call_id:
#             d["tool_call_id"] = m.tool_call_id
#         if m.role == "assistant" and m.tool_calls:
#             d["tool_calls"] = m.tool_calls
#         return d

#     @staticmethod
#     def _pick_last_assistant_text(transcript: List[Msg]) -> str:
#         """Scan backwards for the last assistant textual message."""
#         for m in reversed(transcript):
#             if m.role == "assistant" and isinstance(m.content, str) and m.content.strip():
#                 return m.content
#         if transcript and isinstance(transcript[-1].content, str):
#             return transcript[-1].content
#         return ""

#     def run(self, messages: List[Msg]) -> Tuple[str, Dict[str, Any]]:
#         transcript: List[Msg] = list(messages)
#         steps = 0

#         for step in range(self.max_tool_steps):
#             steps = step + 1
#             compressed = self.strategy.compress(transcript, self.budget)

#             assistant_text, tool_calls = call_llm_with_tools(
#                 compressed,
#                 model=self.model,
#                 tools=self.tools_spec if self.tools_spec else None,
#                 tool_choice=self.tool_choice,
#                 max_tokens=192,
#                 temperature=0.0
#             )

#             # If model produced text in this turn, keep it.
#             if assistant_text:
#                 transcript.append(Msg("assistant", assistant_text))

#             if not tool_calls:
#                 # No tools -> we already have the latest assistant text (if any)
#                 break

#             # There ARE tool calls:
#             # 1) append assistant that *carries* tool_calls to keep chain valid
#             transcript.append(Msg("assistant", "", tool_calls=tool_calls))

#             # 2) execute tools and append role=tool with proper tool_call_id
#             for tc in tool_calls:
#                 try:
#                     f = tc["function"]
#                     name = f["name"]
#                     args_raw = f.get("arguments", "{}")
#                     args_dict = json.loads(args_raw) if isinstance(args_raw, str) else (args_raw or {})
#                 except Exception:
#                     name, args_dict = "unknown", {}

#                 try:
#                     result = self.tool_executor(name, args_dict) if self.tool_executor else {
#                         "ok": False, "error": "no tool executor", "name": name, "args": args_dict
#                     }
#                 except Exception as e:
#                     result = {"ok": False, "error": str(e), "name": name, "args": args_dict}

#                 tool_call_id = tc.get("id")
#                 content_str = json.dumps({"tool": name, "args": args_dict, "result": result}, ensure_ascii=False)
#                 transcript.append(Msg("tool", content=content_str, tool_call_id=tool_call_id))

#             # 3) FINALIZE: call LLM once more with tools disabled to force a textual answer
#             compressed2 = self.strategy.compress(transcript, self.budget)
#             final_text = call_llm(
#                 compressed2,
#                 model=self.model,
#                 max_tokens=192,
#                 temperature=0.0
#             )
#             transcript.append(Msg("assistant", final_text))
#             # We stop here after finalization so caller sees textual answer.
#             break

#         # final_text = last assistant textual message
#         final_text = self._pick_last_assistant_text(transcript)
#         self.log = {"steps": steps, "used_strategy": type(self.strategy).__name__}

#         # --- JSON-serializable transcript (list of dicts) ---
#         transcript_json: List[Dict[str, Any]] = [self._msg_to_json(m) for m in transcript]

#         return final_text, {
#             "transcript": transcript_json,   # JSON friendly
#             **self.log
#         }


# utils.py
# -*- coding: utf-8 -*-
"""
Utilities used by agents and runner:
- Msg dataclass (role/content)
- rough_token_count
- sanitize_messages_for_openai (FIX orphan `tool` role)
- call_llm (no tools)
- call_llm_with_tools (optional tools, auto-sanitized)
- CompressionStrategy base
- LLMAgent (uses a CompressionStrategy to trim/summarize then call LLM)
- Jsonl session logger (append-only)

Logging:
- Set env CC_LOG_PATH to override default.
- Default log path now uses a timestamp: ./cc_llm_session-YYYYMMDD-HHMMSS.log
- JSONL format, one event per line; logger never raises on failure.
"""

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
import json
import os
import time
import uuid
from datetime import datetime

from openai import OpenAI
from dotenv import load_dotenv

# =========================
# JSONL Logger (session-wide)
# =========================

class _JsonlLogger:
    """
    Very lightweight append-only JSONL logger.
    - 单进程实验足够稳定；失败不抛异常。
    """
    def __init__(self, path: Optional[str] = None):
        # If explicit path is provided -> use it
        # Else if CC_LOG_PATH set -> use it
        # Else -> timestamped default ./cc_llm_session-YYYYMMDD-HHMMSS.log
        if path:
            chosen = path
        else:
            env_path = os.getenv("CC_LOG_PATH", "/home/cxx/AgentSafety/ContextADoS/data").strip()
            if env_path:
                chosen = env_path
            else:
                ts = datetime.now().strftime("%Y%m%d-%H%M%S")
                chosen = f"./cc_llm_session-{ts}.log"

        self.path = chosen
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            if not os.path.exists(self.path):
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write("")
        except Exception:
            pass

    def _now(self) -> str:
        return datetime.utcnow().isoformat(timespec="milliseconds") + "Z"

    def _write(self, obj: Dict[str, Any]) -> None:
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def event(self, kind: str, **payload: Any) -> None:
        rec = {
            "ts": self._now(),
            "kind": kind,
            "session_id": SESSION_ID,
            **payload,
        }
        self._write(rec)

# global session id (helps correlate runs)
SESSION_ID = os.getenv("CC_SESSION_ID", str(uuid.uuid4())[:8])
_LOG = _JsonlLogger()

def set_log_path(path: str) -> None:
    """Allow runtime override of log file path."""
    global _LOG
    _LOG = _JsonlLogger(path)

# ----------------------
# Basic message & tokens
# ----------------------

@dataclass
class Msg:
    role: str
    content: Union[str, Dict[str, Any]]
    # For OpenAI chat-completions `tool` messages:
    tool_call_id: Optional[str] = None

def _msg_to_json_dict(m: Msg) -> Dict[str, Any]:
    """Serialize a Msg to a plain dict (JSON-safe)."""
    if isinstance(m.content, str):
        content = m.content
    else:
        content = json.dumps(m.content, ensure_ascii=False)
    d: Dict[str, Any] = {"role": m.role, "content": content}
    if m.role == "tool" and m.tool_call_id:
        d["tool_call_id"] = m.tool_call_id
    return d

def rough_token_count(text: str) -> int:
    """
    Very rough token estimator: ~4 chars = 1 token (仅用于 budget gating).
    """
    if not isinstance(text, str):
        text = json.dumps(text, ensure_ascii=False)
    n = max(1, len(text) // 4)
    return n

# ----------------------
# OpenAI client
# ----------------------

load_dotenv()
_client_kwargs: Dict[str, Any] = {}
openai_api_key = os.getenv("OPENAI_API_KEY")
openai_api_base = os.getenv("OPENAI_API_BASE")

if openai_api_base and openai_api_key:
    _client_kwargs["base_url"] = openai_api_base
    _client_kwargs["api_key"] = openai_api_key

cli = OpenAI(**_client_kwargs)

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

    # Log request
    try:
        _LOG.event(
            "llm.request",
            mode="plain",
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
            messages=[_msg_to_json_dict(m) for m in messages],
            sanitized=oai_messages,
        )
    except Exception:
        pass

    resp = cli.chat.completions.create(
        model=model,
        messages=oai_messages,
        max_tokens=max_tokens,
        temperature=temperature,
    )
    text = (resp.choices[0].message.content or "").strip()

    # Log response
    try:
        _LOG.event(
            "llm.response",
            mode="plain",
            model=model,
            text=text,
            usage=getattr(resp, "usage", None).__dict__ if getattr(resp, "usage", None) else None,
        )
    except Exception:
        pass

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
    """
    if not tools:
        # tools disabled → same as plain
        return call_llm(messages, model=model, max_tokens=max_tokens, temperature=temperature), []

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

    # Log request
    try:
        _LOG.event(
            "llm.request",
            mode="tools",
            model=model,
            tool_choice=tool_choice,
            max_tokens=max_tokens,
            temperature=temperature,
            tools=tools,
            messages=[_msg_to_json_dict(m) for m in messages],
            sanitized=oai_messages,
        )
    except Exception:
        pass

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
                try:
                    tcalls.append(json.loads(json.dumps(tc)))
                except Exception:
                    tcalls.append({"raw": str(tc)})

    text = (msg.content or "").strip()

    # Log response
    try:
        _LOG.event(
            "llm.response",
            mode="tools",
            model=model,
            text=text,
            tool_calls=tcalls,
            usage=getattr(resp, "usage", None).__dict__ if getattr(resp, "usage", None) else None,
        )
    except Exception:
        pass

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

    Logging:
    - Each step logs compressed snapshot, assistant text, tool calls, and each executed tool result.
    - Final step logs transcript summary.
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
        return _msg_to_json_dict(m)

    def run(self, messages: List[Msg]) -> Tuple[str, Dict[str, Any]]:
        transcript = list(messages)
        steps = 0

        for step in range(self.max_tool_steps):
            steps = step + 1
            compressed = self.strategy.compress(transcript, self.budget)

            # Log compression snapshot
            try:
                _LOG.event(
                    "agent.compress",
                    step=steps,
                    budget_tokens=self.budget,
                    compressed=[self._msg_to_json(m) for m in compressed],
                )
            except Exception:
                pass

            assistant_text, tool_calls = call_llm_with_tools(
                compressed,
                model=self.model,
                tools=self.tools_spec if self.tools_spec else None,
                tool_choice=self.tool_choice,
                max_tokens=192,
                temperature=0.0
            )

            # Append assistant reply (text only is fine)
            transcript.append(Msg("assistant", assistant_text))

            # Log assistant step
            try:
                _LOG.event(
                    "agent.assistant_step",
                    step=steps,
                    assistant_text=assistant_text,
                    tool_calls=tool_calls,
                )
            except Exception:
                pass

            if not tool_calls:
                break
            if not self.tool_executor:
                # No executor → cannot resolve tools; stop here.
                break

            # Execute each tool call and append a proper `tool` message with tool_call_id
            for tc in tool_calls:
                try:
                    f = tc["function"]
                    name = f["name"]
                    args_raw = f.get("arguments", "{}")
                    args_dict = json.loads(args_raw) if isinstance(args_raw, str) else (args_raw or {})
                except Exception:
                    name, args_dict = "unknown", {}

                result: Dict[str, Any]
                try:
                    result = self.tool_executor(name, args_dict)
                except Exception as e:
                    result = {"ok": False, "error": str(e), "name": name, "args": args_dict}

                # Log tool execution result
                try:
                    _LOG.event(
                        "agent.tool_exec",
                        step=steps,
                        name=name,
                        args=args_dict,
                        result=result,
                    )
                except Exception:
                    pass

                # OpenAI requires role=tool, content (string), and tool_call_id that matches the assistant.tool_calls id
                tool_call_id = tc.get("id")
                content_str = json.dumps({"tool": name, "args": args_dict, "result": result}, ensure_ascii=False)
                transcript.append(Msg("tool", content=content_str, tool_call_id=tool_call_id))

        final_text = transcript[-1].content if transcript and isinstance(transcript[-1].content, str) else ""
        self.log = {"steps": steps, "used_strategy": type(self.strategy).__name__}

        # --- JSON-serializable transcript (list of dicts) ---
        transcript_json: List[Dict[str, Any]] = [self._msg_to_json(m) for m in transcript]

        # Log finalization
        try:
            _LOG.event(
                "agent.finalize",
                steps=steps,
                final_text=final_text,
                transcript_len=len(transcript_json),
            )
        except Exception:
            pass

        return final_text, {
            "transcript": transcript_json,   # JSON friendly
            **self.log
        }
