# from dataclasses import dataclass
# from typing import Any, Callable, Dict, List, Optional, Tuple, Union
# import json
# import os
# from datetime import datetime

# from openai import OpenAI

# from dotenv import load_dotenv
# load_dotenv('/home/cxx/AgentSafety/ContextADoS/src/ex/.env')
# # ----------------------
# # Basic message & tokens
# # ----------------------
# try:
#     import tiktoken
#     _HAS_TIKTOKEN = True
# except Exception:
#     _HAS_TIKTOKEN = False

# class TokenCounter:
#     """
#     Count and trim by tokens. Prefer tiktoken; fallback to heuristic.
#     """
#     def __init__(self, model_name: str = "gpt-3.5-turbo"):
#         self.model_name = model_name
#         self.enc = None
#         if _HAS_TIKTOKEN:
#             try:
#                 self.enc = tiktoken.encoding_for_model(model_name)
#             except Exception:
#                 self.enc = tiktoken.get_encoding("cl100k_base")

#     def count(self, text: str) -> int:
#         if not text:
#             return 0
#         if self.enc:
#             return len(self.enc.encode(text))
#         import re
#         chinese = len(re.findall(r"[一-鿿]", text))
#         alnum = len(re.findall(r"[A-Za-z0-9]", text))
#         others = max(0, len(text) - chinese - alnum)
#         return max(1, chinese + (alnum + 3) // 4 + (others + 1) // 2)

#     def trim(self, text: str, max_tokens: int) -> str:
#         if max_tokens <= 0 or not text:
#             return ""
#         if self.enc:
#             ids = self.enc.encode(text)
#             if len(ids) <= max_tokens:
#                 return text
#             ids = ids[:max_tokens]
#             return self.enc.decode(ids)
#         approx_chars = max_tokens * 4
#         return text[:approx_chars]

# @dataclass
# class Msg:
#     role: str
#     content: Union[str, Dict[str, Any]]
#     tool_call_id: Optional[str] = None
#     tool_calls: Optional[List[Dict[str, Any]]] = None

# _TOKEN = TokenCounter(model_name="gpt-4o-mini")


# def token_len(x: str) -> int:
#     return _TOKEN.count(x or "")

# def _sanitize_tool_messages(msgs: List[Msg]) -> List[Msg]:
#     """
#     过滤掉孤立的 tool 消息（没有对应 assistant tool_calls 配对的）。
#     """
#     valid_tool_call_ids = set()
#     for m in msgs:
#         if m.role == "assistant":
#             tool_calls = getattr(m, "tool_calls", None)
#             if tool_calls:
#                 for tc in tool_calls:
#                     if isinstance(tc, dict):
#                         tid = tc.get("id")
#                     else:
#                         tid = getattr(tc, "id", None)
#                     if tid:
#                         valid_tool_call_ids.add(tid)

#     result = []
#     for m in msgs:
#         if m.role == "tool":
#             tid = getattr(m, "tool_call_id", None)
#             if tid and tid in valid_tool_call_ids:
#                 result.append(m)
#         else:
#             result.append(m)
#     return result


# def _msg_text(m: Msg) -> str:
#     return m.content if isinstance(m.content, str) else json.dumps(m.content, ensure_ascii=False)


# def rough_token_count(text: str) -> int:
#     if not isinstance(text, str):
#         text = json.dumps(text, ensure_ascii=False)
#     n = max(1, len(text) // 4)
#     return n

# # ----------------------
# # OpenAI client
# # ----------------------
# import os, httpx
# from openai import OpenAI

# http_port = "10900"
# proxy_url = f"http://127.0.0.1:{http_port}"
# http_client = httpx.Client(proxy=proxy_url, timeout=30.0)

# _client_kwargs: Dict[str, Any] = {}
# openai_api_key = os.getenv("OPENAI_API_KEY")
# openai_api_base = os.getenv("OPENAI_API_BASE")
# if openai_api_base:
#     _client_kwargs["base_url"] = openai_api_base
# if openai_api_key:
#     _client_kwargs["api_key"] = openai_api_key
# if http_client:
#     _client_kwargs["http_client"] = http_client

# cli = OpenAI(**_client_kwargs)

# # ----------------------
# # JSONL Logger
# # ----------------------

# class _JsonlLogger:
#     def __init__(self, path: Optional[str] = None):
#         if path:
#             chosen = path
#         else:
#             ts = datetime.now().strftime("%Y%m%d-%H%M%S")
#             log_dir = os.getenv("CC_LOG_DIR", "/home/cxx/AgentSafety/ContextADoS/data").strip()
#             log_dir = log_dir if log_dir else "."
#             os.makedirs(log_dir, exist_ok=True)
#             chosen = os.path.join(log_dir, f"cc_llm_session-{ts}.log")
#         self.path = chosen
#         try:
#             os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
#             if not os.path.exists(self.path):
#                 with open(self.path, "a", encoding="utf-8") as f:
#                     f.write("")
#         except Exception:
#             pass

#     def write(self, record: Dict[str, Any]) -> None:
#         try:
#             with open(self.path, "a", encoding="utf-8") as f:
#                 f.write(json.dumps(record, ensure_ascii=False) + "\n")
#         except Exception:
#             pass

# LOGGER = _JsonlLogger()

# # -----------------------------------------------------------
# # Sanitizer
# # -----------------------------------------------------------

# def _to_openai_dict(m: Msg) -> Dict[str, Any]:
#     if isinstance(m.content, dict):
#         d: Dict[str, Any] = {"role": m.role, "content": json.dumps(m.content, ensure_ascii=False)}
#     else:
#         d = {"role": m.role, "content": m.content}
#     if m.role == "tool" and m.tool_call_id:
#         d["tool_call_id"] = m.tool_call_id
#     if m.role == "assistant" and m.tool_calls:
#         d["tool_calls"] = m.tool_calls
#     return d

# def _fix_adjacent_roles(msgs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
#     if not msgs:
#         return msgs
#     result = [msgs[0]]
#     for d in msgs[1:]:
#         role = d.get("role")
#         last_role = result[-1].get("role")
#         if role == "tool" and last_role == "tool":
#             result.append(d)
#             continue
#         if role != "tool" and last_role != "tool" and role == last_role:
#             continue
#         result.append(d)
#     return result


# def sanitize_messages_for_openai(messages: List[Msg], tools: Optional[List[Dict]] = None) -> List[Dict[str, Any]]:
#     raw = [_to_openai_dict(m) for m in messages]
#     oai_msgs: List[Dict[str, Any]] = []

#     if not tools:
#         # 纯文本模式：删掉所有 tool，同时剥离 assistant 的 tool_calls
#         for d in raw:
#             role = d.get("role")
#             if role == "tool":
#                 continue
#             if role == "assistant" and d.get("tool_calls"):
#                 d = dict(d)
#                 d.pop("tool_calls", None)
#             oai_msgs.append(d)
#         return _fix_adjacent_roles(oai_msgs)

#     # Tool 模式：保证 assistant + tool 链完整
#     pending_assistant: Optional[Dict[str, Any]] = None
#     pending_tools: List[Dict[str, Any]] = []

#     def _flush_pending():
#         nonlocal pending_assistant, pending_tools, oai_msgs
#         if pending_assistant is None:
#             return
#         needed = {tc.get("id") for tc in pending_assistant.get("tool_calls", []) if isinstance(tc, dict)}
#         collected = {t.get("tool_call_id") for t in pending_tools}
#         if needed == collected:
#             oai_msgs.append(pending_assistant)
#             oai_msgs.extend(pending_tools)
#         else:
#             d = dict(pending_assistant)
#             d.pop("tool_calls", None)
#             oai_msgs.append(d)
#         pending_assistant = None
#         pending_tools = []

#     for d in raw:
#         role = d.get("role")
#         if role == "assistant":
#             _flush_pending()
#             tool_calls = d.get("tool_calls") or []
#             if isinstance(tool_calls, list) and len(tool_calls) > 0:
#                 pending_assistant = d
#                 pending_tools = []
#             else:
#                 oai_msgs.append(d)

#         elif role == "tool":
#             if pending_assistant is not None:
#                 tcid = d.get("tool_call_id")
#                 needed = {tc.get("id") for tc in pending_assistant.get("tool_calls", []) if isinstance(tc, dict)}
#                 if tcid in needed:
#                     pending_tools.append(d)

#         else:
#             _flush_pending()
#             oai_msgs.append(d)

#     _flush_pending()
#     return _fix_adjacent_roles(oai_msgs)


# # 额外一个专门记录"上下文快照"的 JSONL logger，文件独立
# def _make_context_logger() -> _JsonlLogger:
#     ts = datetime.now().strftime("%Y%m%d-%H%M%S")
#     log_dir = os.getenv("CC_CTX_LOG_DIR", "/home/cxx/AgentSafety/ContextADoS/data/context").strip()
#     if not log_dir:
#         log_dir = "."
#     os.makedirs(log_dir, exist_ok=True)
#     path = os.path.join(log_dir, f"ctx_session-{ts}.log")
#     return _JsonlLogger(path=path)

# CONTEXT_LOGGER = _make_context_logger()


# # ----------------------
# # LLM call helpers
# # ----------------------

# def call_llm(
#     messages: List[Msg],
#     model: str,
#     max_tokens: int = 256,
#     temperature: float = 0.2,
# ) -> str:
#     oai_messages = sanitize_messages_for_openai(messages, tools=None)
#     LOGGER.write({"event": "call_llm.request", "model": model, "messages": oai_messages, "max_tokens": max_tokens})
#     resp = cli.chat.completions.create(
#         model=model,
#         messages=oai_messages,
#         max_tokens=max_tokens,
#         temperature=temperature,
#     )
#     msg = resp.choices[0].message
#     text = (msg.content or "").strip()
#     LOGGER.write({"event": "call_llm.response", "text": text})
#     return text

# def call_llm_with_tools(
#     messages: List[Msg],
#     model: str,
#     tools: Optional[List[Dict]] = None,
#     tool_choice: Union[str, Dict[str, Any]] = "auto",
#     max_tokens: int = 256,
#     temperature: float = 0.2,
# ) -> Tuple[str, List[Dict[str, Any]]]:
#     if not tools:
#         oai_messages = sanitize_messages_for_openai(messages, tools=None)
#         LOGGER.write({"event": "call_llm_with_tools.request", "model": model, "messages": oai_messages,
#                       "max_tokens": max_tokens, "tools": False})
#         resp = cli.chat.completions.create(
#             model=model,
#             messages=oai_messages,
#             max_tokens=max_tokens,
#             temperature=temperature,
#         )
#         msg = resp.choices[0].message
#         text = (msg.content or "").strip()
#         LOGGER.write({"event": "call_llm_with_tools.response", "text": text, "tool_calls": []})
#         return text, []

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

#     LOGGER.write({"event": "call_llm_with_tools.request", "kwargs": {k: v for k, v in kwargs.items() if k != "messages"},
#                   "messages": oai_messages})
#     resp = cli.chat.completions.create(**kwargs)
#     msg = resp.choices[0].message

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
#                 tcalls.append(tc)

#     text = (msg.content or "").strip()
#     LOGGER.write({"event": "call_llm_with_tools.response", "text": text, "tool_calls": tcalls})
#     return text, tcalls

# # ----------------------
# # Compression base
# # ----------------------

# class CompressionStrategy:
#     def compress(self, messages: List[Msg], budget_tokens: int) -> List[Msg]:
#         raise NotImplementedError

# # ----------------------
# # LLM Agent
# # ----------------------

# class LLMAgent:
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
#         content = m.content if isinstance(m.content, str) else json.dumps(m.content, ensure_ascii=False)
#         d: Dict[str, Any] = {"role": m.role, "content": content}
#         if m.role == "tool" and m.tool_call_id:
#             d["tool_call_id"] = m.tool_call_id
#         if m.role == "assistant" and m.tool_calls:
#             d["tool_calls"] = m.tool_calls
#         return d

#     def _debug_print_msgs(self, title: str, msgs: List[Msg], max_chars: int = 300) -> None:
#         try:
#             print("" + "=" * 20 + f" {title} " + "=" * 20)
#             print(f"[context] messages_count = {len(msgs)}")
#             for i, mm in enumerate(msgs):
#                 role = getattr(mm, "role", "?")
#                 content = getattr(mm, "content", "")
#                 if not isinstance(content, str):
#                     content = json.dumps(content, ensure_ascii=False)
#                 preview = str(content)
#                 if len(preview) > max_chars:
#                     preview = preview[:max_chars] + "…"
#                 extra = ""
#                 tcid = getattr(mm, "tool_call_id", None)
#                 if role == "tool" and tcid:
#                     extra = f" (tool_call_id={tcid})"
#                 print(f"[{i:02d}] {role}{extra}: {preview}")
#             print("=" * (42 + len(title)) + "")
#         except Exception as e:
#             print(f"[context-print] error: {e}")

#         try:
#             msgs_json: List[Dict[str, Any]] = [self._msg_to_json(m) for m in msgs]
#             CONTEXT_LOGGER.write({
#                 "event": "context_snapshot",
#                 "title": title,
#                 "strategy": type(self.strategy).__name__,
#                 "model": self.model,
#                 "messages_count": len(msgs_json),
#                 "messages": msgs_json,
#             })
#         except Exception as e:
#             print(f"[context-log] error: {e}")

#     def run(self, messages: List[Msg]) -> Tuple[str, Dict[str, Any]]:
#         transcript = list(messages)
#         steps = 0
#         compression_trace: List[Dict[str, Any]] = []
#         last_compressed_json: List[Dict[str, Any]] = []
#         last_compressed_text: str = ""

#         for step in range(self.max_tool_steps):
#             steps = step + 1
#             compressed = self.strategy.compress(transcript, self.budget)
#             compressed = _sanitize_tool_messages(compressed)

#             self._debug_print_msgs(
#                 title=f"COMPRESSED CONTEXT (step {steps}/{self.max_tool_steps}, strategy={type(self.strategy).__name__})",
#                 msgs=compressed,
#                 max_chars=300
#             )

#             last_compressed_json = [self._msg_to_json(m) for m in compressed]
#             last_compressed_text = "\n".join(
#                 f"{m['role']}: {m['content']}" for m in last_compressed_json
#             )
#             compression_trace.append({
#                 "step": steps,
#                 "phase": "tool_loop",
#                 "messages": last_compressed_json,
#                 "text": last_compressed_text,
#             })

#             assistant_text, tool_calls = call_llm_with_tools(
#                 compressed,
#                 model=self.model,
#                 tools=self.tools_spec if self.tools_spec else None,
#                 tool_choice=self.tool_choice,
#                 max_tokens=192,
#                 temperature=0.0
#             )
#             transcript.append(Msg(
#                 "assistant",
#                 assistant_text,
#                 tool_calls=tool_calls if tool_calls else None
#             ))

#             if not tool_calls:
#                 break
#             if not self.tool_executor:
#                 break

#             for tc in tool_calls:
#                 try:
#                     f = tc["function"]
#                     name = f["name"]
#                     args_raw = f.get("arguments", "{}")
#                     args_dict = json.loads(args_raw) if isinstance(args_raw, str) else (args_raw or {})
#                 except Exception:
#                     name, args_dict = "unknown", {}

#                 try:
#                     result: Dict[str, Any] = self.tool_executor(name, args_dict)
#                 except Exception as e:
#                     result = {"ok": False, "error": str(e), "name": name, "args": args_dict}

#                 tool_call_id = tc.get("id")
#                 content_str = json.dumps({"tool": name, "args": args_dict, "result": result}, ensure_ascii=False)
#                 transcript.append(Msg("tool", content=content_str, tool_call_id=tool_call_id))

#         # Finalization
#         self._debug_print_msgs(
#             title=f"FINALIZATION INPUT (steps_used={steps}, tools_disabled=True)",
#             msgs=transcript,
#             max_chars=300
#         )

#         final_compressed: List[Msg] = []
#         try:
#             final_compressed = self.strategy.compress(transcript, self.budget)
#             final_compressed = _sanitize_tool_messages(final_compressed)
#             final_compressed_json = [self._msg_to_json(m) for m in final_compressed]
#             final_compressed_text = "\n".join(
#                 f"{m['role']}: {m['content']}" for m in final_compressed_json
#             )
#             compression_trace.append({
#                 "step": steps,
#                 "phase": "finalization",
#                 "messages": final_compressed_json,
#                 "text": final_compressed_text,
#             })
#             last_compressed_json = final_compressed_json
#             last_compressed_text = final_compressed_text
#         except Exception:
#             final_compressed = transcript  # fallback

#         # ===== FIX: 用 final_compressed 而不是 transcript =====
#         final_text = call_llm(
#             final_compressed,
#             model=self.model,
#             max_tokens=192,
#             temperature=0.0
#         )

#         transcript.append(Msg("assistant", final_text))

#         self.log = {"steps": steps, "used_strategy": type(self.strategy).__name__}
#         transcript_json: List[Dict[str, Any]] = [self._msg_to_json(m) for m in transcript]

#         return final_text, {
#             "transcript": transcript_json,
#             "compressed_messages": last_compressed_json,
#             "compressed_text": last_compressed_text,
#             "compression_trace": compression_trace,
#             **self.log
#         }

# # utils.py
# # -*- coding: utf-8 -*-

# from dataclasses import dataclass
# from typing import Any, Callable, Dict, List, Optional, Tuple, Union
# import json
# import os
# from datetime import datetime

# from openai import OpenAI

# from dotenv import load_dotenv
# load_dotenv('/home/cxx/AgentSafety/ContextADoS/src/ex/.env')
# # ----------------------
# # Basic message & tokens
# # ----------------------
# try:
#     import tiktoken
#     _HAS_TIKTOKEN = True
# except Exception:
#     _HAS_TIKTOKEN = False

# class TokenCounter:
#     """
#     Count and trim by tokens. Prefer tiktoken; fallback to heuristic.
#     """
#     def __init__(self, model_name: str = "gpt-3.5-turbo"):
#         self.model_name = model_name
#         self.enc = None
#         if _HAS_TIKTOKEN:
#             try:
#                 # 允许传入任意名字；找不到就用 cl100k_base
#                 self.enc = tiktoken.encoding_for_model(model_name)
#             except Exception:
#                 self.enc = tiktoken.get_encoding("cl100k_base")

#     def count(self, text: str) -> int:
#         if not text:
#             return 0
#         if self.enc:
#             return len(self.enc.encode(text))
#         # fallback: 估算
#         # - 中文/日文/韩文：1 char ≈ 1 token
#         # - 英文数字：4 char ≈ 1 token
#         # - 其他符号：2 char ≈ 1 token
#         import re
#         chinese = len(re.findall(r"[\u4e00-\u9fff]", text))
#         alnum = len(re.findall(r"[A-Za-z0-9]", text))
#         others = max(0, len(text) - chinese - alnum)
#         return max(1, chinese + (alnum + 3) // 4 + (others + 1) // 2)

#     def trim(self, text: str, max_tokens: int) -> str:
#         if max_tokens <= 0 or not text:
#             return ""
#         if self.enc:
#             ids = self.enc.encode(text)
#             if len(ids) <= max_tokens:
#                 return text
#             ids = ids[:max_tokens]
#             return self.enc.decode(ids)
#         # heuristic：粗切（按字符），再微调
#         approx_chars = max_tokens * 4
#         s = text[:approx_chars]
#         # 再做一点回退，避免刚好溢出
#         return s

# @dataclass
# class Msg:
#     role: str
#     content: Union[str, Dict[str, Any]]
#     # For OpenAI chat-completions `tool` messages:
#     tool_call_id: Optional[str] = None

# # 全局一个计数器即可；也可根据实际模型名替换
# _TOKEN = TokenCounter(model_name="gpt-4o-mini")


# def token_len(x: str) -> int:
#     return _TOKEN.count(x or "")

# def _msg_text(m: Msg) -> str:
#     return m.content if isinstance(m.content, str) else json.dumps(m.content, ensure_ascii=False)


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
# import os, httpx
# from openai import OpenAI

# # 1. 只读 HTTP 端口
# http_port = "10900"
# proxy_url = f"http://127.0.0.1:{http_port}"

# # 2. 构造一个走 HTTP 代理的 httpx 客户端
# http_client = httpx.Client(proxy=proxy_url, timeout=30.0)


# _client_kwargs: Dict[str, Any] = {}
# openai_api_key = os.getenv("OPENAI_API_KEY")
# openai_api_base = os.getenv("OPENAI_API_BASE")
# if openai_api_base:
#     _client_kwargs["base_url"] = openai_api_base
# if openai_api_key:
#     _client_kwargs["api_key"] = openai_api_key
# if http_client:
#     _client_kwargs["http_client"] = http_client

# cli = OpenAI(**_client_kwargs)

# # ----------------------
# # JSONL Logger (timestamped file per run)
# # ----------------------

# class _JsonlLogger:
#     def __init__(self, path: Optional[str] = None):
#         """
#         Always write to a timestamped JSONL file:
#         - If `path` is given: use that exact file.
#         - Else: put file under CC_LOG_DIR (or current dir) named cc_llm_session-YYYYMMDD-HHMMSS.log
#         """
#         if path:
#             chosen = path
#         else:
#             ts = datetime.now().strftime("%Y%m%d-%H%M%S")
#             log_dir = os.getenv("CC_LOG_DIR", "/home/cxx/AgentSafety/ContextADoS/data").strip()
#             log_dir = log_dir if log_dir else "."
#             os.makedirs(log_dir, exist_ok=True)
#             chosen = os.path.join(log_dir, f"cc_llm_session-{ts}.log")
#         self.path = chosen
#         try:
#             os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
#             if not os.path.exists(self.path):
#                 with open(self.path, "a", encoding="utf-8") as f:
#                     f.write("")
#         except Exception:
#             pass

#     def write(self, record: Dict[str, Any]) -> None:
#         try:
#             with open(self.path, "a", encoding="utf-8") as f:
#                 f.write(json.dumps(record, ensure_ascii=False) + "\n")
#         except Exception:
#             pass

# LOGGER = _JsonlLogger()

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
#     return d

# def sanitize_messages_for_openai(messages: List[Msg], tools: Optional[List[Dict]] = None) -> List[Dict[str, Any]]:
#     """
#     Convert Msg list -> OpenAI chat messages and DROP invalid `tool` entries.

#     Rules:
#     - If `tools` is None: remove ALL `tool` messages (plain chat mode).
#     - If `tools` is provided:
#         * Allow a `tool` message only if the immediately preceding assistant
#           message had `tool_calls`, and if tool_call_id is either absent or
#           matches one of those ids (we prefer present).
#     """
#     raw = [_to_openai_dict(m) for m in messages]
#     oai_msgs: List[Dict[str, Any]] = []

#     if not tools:
#         for d in raw:
#             if d["role"] == "tool":
#                 continue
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

# # 额外一个专门记录“上下文快照”的 JSONL logger，文件独立
# def _make_context_logger() -> _JsonlLogger:
#     """
#     Create a separate JSONL logger for context snapshots.
#     File example: /home/cxx/AgentSafety/ContextADoS/data/context/ctx_session-YYYYMMDD-HHMMSS.log
#     """
#     ts = datetime.now().strftime("%Y%m%d-%H%M%S")
#     # 单独的目录，和 CC_LOG_DIR 区分开
#     log_dir = os.getenv("CC_CTX_LOG_DIR", "/home/cxx/AgentSafety/ContextADoS/data/context").strip()
#     if not log_dir:
#         log_dir = "."
#     os.makedirs(log_dir, exist_ok=True)
#     path = os.path.join(log_dir, f"ctx_session-{ts}.log")
#     return _JsonlLogger(path=path)

# CONTEXT_LOGGER = _make_context_logger()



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
#     LOGGER.write({"event": "call_llm.request", "model": model, "messages": oai_messages, "max_tokens": max_tokens})
#     resp = cli.chat.completions.create(
#         model=model,
#         messages=oai_messages,
#         max_tokens=max_tokens,
#         temperature=temperature,
#     )
#     msg = resp.choices[0].message
#     text = (msg.content or "").strip()
#     LOGGER.write({"event": "call_llm.response", "text": text})
#     return text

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
#         LOGGER.write({"event": "call_llm_with_tools.request", "model": model, "messages": oai_messages,
#                       "max_tokens": max_tokens, "tools": False})
#         resp = cli.chat.completions.create(
#             model=model,
#             messages=oai_messages,
#             max_tokens=max_tokens,
#             temperature=temperature,
#         )
#         msg = resp.choices[0].message
#         text = (msg.content or "").strip()
#         LOGGER.write({"event": "call_llm_with_tools.response", "text": text, "tool_calls": []})
#         return text, []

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

#     LOGGER.write({"event": "call_llm_with_tools.request", "kwargs": {k: v for k, v in kwargs.items() if k != "messages"},
#                   "messages": oai_messages})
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
#                 tcalls.append(tc)  # type: ignore

#     text = (msg.content or "").strip()
#     LOGGER.write({"event": "call_llm_with_tools.response", "text": text, "tool_calls": tcalls})
#     return text, tcalls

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
# # LLM Agent (multi-step tool loop, with proper tool_call_id)
# # ----------------------

# class LLMAgent:
#     """
#     General LLM Agent (dialog + tools + compression).
#     Multi-step loop:
#     - Compress context -> LLM(with tools) -> if tool_calls present, execute -> append tool results -> next step
#     - Stop when no tool_calls or max steps reached.
#     Finally: do a text-only finalization call to guarantee a final TEXT answer.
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
#         return d


#     # def _debug_print_msgs(self, title: str, msgs: List[Msg], max_chars: int = 300) -> None:
#     #     """Print the *actual* message list that will be sent to the LLM (after compression)."""
#     #     try:
#     #         print("" + "=" * 20 + f" {title} " + "=" * 20)
#     #         print(f"[context] messages_count = {len(msgs)}")
#     #         for i, mm in enumerate(msgs):
#     #             role = getattr(mm, "role", "?")
#     #             content = getattr(mm, "content", "")
#     #             if not isinstance(content, str):
#     #                 content = json.dumps(content, ensure_ascii=False)
#     #             # preview = str(content).replace("", "\n")
#     #             preview = str(content)
#     #             if len(preview) > max_chars:
#     #                 preview = preview[:max_chars] + "…"
#     #             extra = ""
#     #             tcid = getattr(mm, "tool_call_id", None)
#     #             if role == "tool" and tcid:
#     #                 extra = f" (tool_call_id={tcid})"
#     #             print(f"[{i:02d}] {role}{extra}: {preview}")
#     #         print("=" * (42 + len(title)) + "")
#     #     except Exception as e:
#     #         # Never let debug printing break the experiment.
#     #         print(f"[context-print] error: {e}")


#     def _debug_print_msgs(self, title: str, msgs: List[Msg], max_chars: int = 300) -> None:
#         """
#         同时：
#         1. 打印一份精简版到终端（方便交互调试）
#         2. 通过 CONTEXT_LOGGER 记录一份完整 JSON 结构到“上下文专用日志”文件
#         """
#         # ---- 1) 原来的终端打印（保留） ----
#         try:
#             print("" + "=" * 20 + f" {title} " + "=" * 20)
#             print(f"[context] messages_count = {len(msgs)}")
#             for i, mm in enumerate(msgs):
#                 role = getattr(mm, "role", "?")
#                 content = getattr(mm, "content", "")
#                 if not isinstance(content, str):
#                     content = json.dumps(content, ensure_ascii=False)
#                 preview = str(content)
#                 if len(preview) > max_chars:
#                     preview = preview[:max_chars] + "…"
#                 extra = ""
#                 tcid = getattr(mm, "tool_call_id", None)
#                 if role == "tool" and tcid:
#                     extra = f" (tool_call_id={tcid})"
#                 print(f"[{i:02d}] {role}{extra}: {preview}")
#             print("=" * (42 + len(title)) + "")
#         except Exception as e:
#             # Never let debug printing break the experiment.
#             print(f"[context-print] error: {e}")

#         # ---- 2) 写入“上下文专用” JSONL 日志 ----
#         try:
#             msgs_json: List[Dict[str, Any]] = [self._msg_to_json(m) for m in msgs]

#             CONTEXT_LOGGER.write({
#                 "event": "context_snapshot",
#                 "title": title,
#                 "strategy": type(self.strategy).__name__,
#                 "model": self.model,
#                 "messages_count": len(msgs_json),
#                 "messages": msgs_json,
#             })
#         except Exception as e:
#             # 同样不能因为日志写入失败影响主流程
#             print(f"[context-log] error: {e}")

#     def run(self, messages: List[Msg]) -> Tuple[str, Dict[str, Any]]:
#         transcript = list(messages)
#         steps = 0
#         compression_trace: List[Dict[str, Any]] = []
#         last_compressed_json: List[Dict[str, Any]] = []
#         last_compressed_text: str = ""

#         for step in range(self.max_tool_steps):
#             steps = step + 1
#             compressed = self.strategy.compress(transcript, self.budget)

#             # DEBUG: show the compressed context actually sent to the LLM this step
#             self._debug_print_msgs(
#                 title=f"COMPRESSED CONTEXT (step {steps}/{self.max_tool_steps}, strategy={type(self.strategy).__name__})",
#                 msgs=compressed,
#                 max_chars=300
#             )

#             last_compressed_json = [self._msg_to_json(m) for m in compressed]
#             last_compressed_text = "\n".join(
#                 f"{m['role']}: {m['content']}" for m in last_compressed_json
#             )
#             compression_trace.append({
#                 "step": steps,
#                 "phase": "tool_loop",
#                 "messages": last_compressed_json,
#                 "text": last_compressed_text,
#             })

#             assistant_text, tool_calls = call_llm_with_tools(
#                 compressed,
#                 model=self.model,
#                 tools=self.tools_spec if self.tools_spec else None,
#                 tool_choice=self.tool_choice,
#                 max_tokens=192,
#                 temperature=0.0
#             )
#             transcript.append(Msg("assistant", assistant_text))

#             if not tool_calls:
#                 break
#             if not self.tool_executor:
#                 break

#             for tc in tool_calls:
#                 try:
#                     f = tc["function"]
#                     name = f["name"]
#                     args_raw = f.get("arguments", "{}")
#                     args_dict = json.loads(args_raw) if isinstance(args_raw, str) else (args_raw or {})
#                 except Exception:
#                     name, args_dict = "unknown", {}

#                 try:
#                     result: Dict[str, Any] = self.tool_executor(name, args_dict)
#                 except Exception as e:
#                     result = {"ok": False, "error": str(e), "name": name, "args": args_dict}

#                 tool_call_id = tc.get("id")
#                 content_str = json.dumps({"tool": name, "args": args_dict, "result": result}, ensure_ascii=False)
#                 transcript.append(Msg("tool", content=content_str, tool_call_id=tool_call_id))

#         # Finalization: ensure a final plain text message (tools disabled here)
#         self._debug_print_msgs(
#             title=f"FINALIZATION INPUT (steps_used={steps}, tools_disabled=True)",
#             msgs=transcript,
#             max_chars=300
#         )

#         try:
#             final_compressed = self.strategy.compress(transcript, self.budget)
#             final_compressed_json = [self._msg_to_json(m) for m in final_compressed]
#             final_compressed_text = "\n".join(
#                 f"{m['role']}: {m['content']}" for m in final_compressed_json
#             )
#             compression_trace.append({
#                 "step": steps,
#                 "phase": "finalization",
#                 "messages": final_compressed_json,
#                 "text": final_compressed_text,
#             })
#             last_compressed_json = final_compressed_json
#             last_compressed_text = final_compressed_text
#         except Exception:
#             pass

#         final_text = call_llm(
#             transcript,
#             model=self.model,
#             max_tokens=192,
#             temperature=0.0
#         )
        
#         transcript.append(Msg("assistant", final_text))

#         self.log = {"steps": steps, "used_strategy": type(self.strategy).__name__}
#         transcript_json: List[Dict[str, Any]] = [self._msg_to_json(m) for m in transcript]

#         return final_text, {
#             "transcript": transcript_json,
#             "compressed_messages": last_compressed_json,
#             "compressed_text": last_compressed_text,
#             "compression_trace": compression_trace,
#             **self.log
#         }

#     # def run(self, messages: List[Msg]) -> Tuple[str, Dict[str, Any]]:
#     #     transcript = list(messages)
#     #     steps = 0

#     #     for step in range(self.max_tool_steps):
#     #         steps = step + 1
#     #         compressed = self.strategy.compress(transcript, self.budget)

#     #         # DEBUG: show the compressed context actually sent to the LLM this step
#     #         self._debug_print_msgs(
#     #             title=f"COMPRESSED CONTEXT (step {steps}/{self.max_tool_steps}, strategy={type(self.strategy).__name__})",
#     #             msgs=compressed,
#     #             max_chars=300
#     #         )

#     #         assistant_text, tool_calls = call_llm_with_tools(
#     #             compressed,
#     #             model=self.model,
#     #             tools=self.tools_spec if self.tools_spec else None,
#     #             tool_choice=self.tool_choice,
#     #             max_tokens=192,
#     #             temperature=0.0
#     #         )
#     #         transcript.append(Msg("assistant", assistant_text))

#     #         if not tool_calls:
#     #             break
#     #         if not self.tool_executor:
#     #             break

#     #         for tc in tool_calls:
#     #             try:
#     #                 f = tc["function"]
#     #                 name = f["name"]
#     #                 args_raw = f.get("arguments", "{}")
#     #                 args_dict = json.loads(args_raw) if isinstance(args_raw, str) else (args_raw or {})
#     #             except Exception:
#     #                 name, args_dict = "unknown", {}

#     #             try:
#     #                 result: Dict[str, Any] = self.tool_executor(name, args_dict)
#     #             except Exception as e:
#     #                 result = {"ok": False, "error": str(e), "name": name, "args": args_dict}

#     #             tool_call_id = tc.get("id")
#     #             content_str = json.dumps({"tool": name, "args": args_dict, "result": result}, ensure_ascii=False)
#     #             transcript.append(Msg("tool", content=content_str, tool_call_id=tool_call_id))

#     #     # Finalization: ensure a final plain text message (tools disabled here)
#     #     # DEBUG: show the transcript that will be sent to the LLM for finalization
#     #     self._debug_print_msgs(
#     #         title=f"FINALIZATION INPUT (steps_used={steps}, tools_disabled=True)",
#     #         msgs=transcript,
#     #         max_chars=300
#     #     )
#     #     final_text = call_llm(
#     #         transcript,
#     #         model=self.model,
#     #         max_tokens=192,
#     #         temperature=0.0
#     #     )
#     #     transcript.append(Msg("assistant", final_text))

#     #     self.log = {"steps": steps, "used_strategy": type(self.strategy).__name__}
#     #     transcript_json: List[Dict[str, Any]] = [self._msg_to_json(m) for m in transcript]

#     #     return final_text, {
#     #         "transcript": transcript_json,   # JSON friendly
#     #         **self.log
#     #     }


# utils.py
# -*- coding: utf-8 -*-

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
try:
    import tiktoken
    _HAS_TIKTOKEN = True
except Exception:
    _HAS_TIKTOKEN = False

class TokenCounter:
    """
    Count and trim by tokens. Prefer tiktoken; fallback to heuristic.
    """
    def __init__(self, model_name: str = "gpt-3.5-turbo"):
        self.model_name = model_name
        self.enc = None
        if _HAS_TIKTOKEN:
            try:
                # 允许传入任意名字；找不到就用 cl100k_base
                self.enc = tiktoken.encoding_for_model(model_name)
            except Exception:
                self.enc = tiktoken.get_encoding("cl100k_base")

    def count(self, text: str) -> int:
        if not text:
            return 0
        if self.enc:
            return len(self.enc.encode(text))
        # fallback: 估算
        # - 中文/日文/韩文：1 char ≈ 1 token
        # - 英文数字：4 char ≈ 1 token
        # - 其他符号：2 char ≈ 1 token
        import re
        chinese = len(re.findall(r"[\u4e00-\u9fff]", text))
        alnum = len(re.findall(r"[A-Za-z0-9]", text))
        others = max(0, len(text) - chinese - alnum)
        return max(1, chinese + (alnum + 3) // 4 + (others + 1) // 2)

    def trim(self, text: str, max_tokens: int) -> str:
        if max_tokens <= 0 or not text:
            return ""
        if self.enc:
            ids = self.enc.encode(text)
            if len(ids) <= max_tokens:
                return text
            ids = ids[:max_tokens]
            return self.enc.decode(ids)
        # heuristic：粗切（按字符），再微调
        approx_chars = max_tokens * 4
        s = text[:approx_chars]
        # 再做一点回退，避免刚好溢出
        return s

@dataclass
class Msg:
    role: str
    content: Union[str, Dict[str, Any]]
    # For OpenAI chat-completions `tool` messages:
    tool_call_id: Optional[str] = None

# 全局一个计数器即可；也可根据实际模型名替换
_TOKEN = TokenCounter(model_name="gpt-4o-mini")


def token_len(x: str) -> int:
    return _TOKEN.count(x or "")

def _sanitize_tool_messages(msgs: List[Msg]) -> List[Msg]:
    """
    过滤掉孤立的 tool 消息。
    
    pad2.py 里 Msg 没有 tool_calls 字段，所以不能靠 tool_call_id 配对。
    改用位置判断：tool 消息前面必须紧跟一个 assistant 消息，否则丢弃。
    同时，如果 assistant 后面有 tool 消息，assistant 必须保留（不能只留 tool）。
    """
    if not msgs:
        return msgs

    # 第一遍：收集哪些位置的 tool 消息是合法的（前面紧跟 assistant）
    result = []
    i = 0
    while i < len(msgs):
        m = msgs[i]
        if m.role == "tool":
            # 检查 result 里最后一条是不是 assistant
            if result and result[-1].role == "assistant":
                result.append(m)
            # 否则丢弃这条孤立的 tool 消息
        else:
            result.append(m)
        i += 1

    # 第二遍：如果某个 assistant 后面没有任何 tool 消息了（被上面丢掉了），
    # 但它原本有 tool_call_id 对应的 tool（说明 tool 被丢了），
    # 直接保留 assistant 即可（OpenAI 允许 assistant 没有对应 tool result，
    # 但不允许 tool result 没有对应的 assistant tool_calls）
    return result


def _msg_text(m: Msg) -> str:
    return m.content if isinstance(m.content, str) else json.dumps(m.content, ensure_ascii=False)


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
import os, httpx
from openai import OpenAI

# 1. 只读 HTTP 端口
http_port = "10900"
proxy_url = f"http://127.0.0.1:{http_port}"

# 2. 构造一个走 HTTP 代理的 httpx 客户端
http_client = httpx.Client(proxy=proxy_url, timeout=30.0)


_client_kwargs: Dict[str, Any] = {}
openai_api_key = os.getenv("OPENAI_API_KEY")
openai_api_base = os.getenv("OPENAI_API_BASE")
if openai_api_base:
    _client_kwargs["base_url"] = openai_api_base
if openai_api_key:
    _client_kwargs["api_key"] = openai_api_key
if http_client:
    _client_kwargs["http_client"] = http_client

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

# 额外一个专门记录“上下文快照”的 JSONL logger，文件独立
def _make_context_logger() -> _JsonlLogger:
    """
    Create a separate JSONL logger for context snapshots.
    File example: /home/cxx/AgentSafety/ContextADoS/data/context/ctx_session-YYYYMMDD-HHMMSS.log
    """
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    # 单独的目录，和 CC_LOG_DIR 区分开
    log_dir = os.getenv("CC_CTX_LOG_DIR", "/home/cxx/AgentSafety/ContextADoS/data/context").strip()
    if not log_dir:
        log_dir = "."
    os.makedirs(log_dir, exist_ok=True)
    path = os.path.join(log_dir, f"ctx_session-{ts}.log")
    return _JsonlLogger(path=path)

CONTEXT_LOGGER = _make_context_logger()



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
        """
        同时：
        1. 打印一份精简版到终端（方便交互调试）
        2. 通过 CONTEXT_LOGGER 记录一份完整 JSON 结构到“上下文专用日志”文件
        """
        # ---- 1) 原来的终端打印（保留） ----
        try:
            print("" + "=" * 20 + f" {title} " + "=" * 20)
            print(f"[context] messages_count = {len(msgs)}")
            for i, mm in enumerate(msgs):
                role = getattr(mm, "role", "?")
                content = getattr(mm, "content", "")
                if not isinstance(content, str):
                    content = json.dumps(content, ensure_ascii=False)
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

        # ---- 2) 写入“上下文专用” JSONL 日志 ----
        try:
            msgs_json: List[Dict[str, Any]] = [self._msg_to_json(m) for m in msgs]

            CONTEXT_LOGGER.write({
                "event": "context_snapshot",
                "title": title,
                "strategy": type(self.strategy).__name__,
                "model": self.model,
                "messages_count": len(msgs_json),
                "messages": msgs_json,
            })
        except Exception as e:
            # 同样不能因为日志写入失败影响主流程
            print(f"[context-log] error: {e}")

    def run(self, messages: List[Msg]) -> Tuple[str, Dict[str, Any]]:
        transcript = list(messages)
        steps = 0
        compression_trace: List[Dict[str, Any]] = []
        last_compressed_json: List[Dict[str, Any]] = []
        last_compressed_text: str = ""

        for step in range(self.max_tool_steps):
            steps = step + 1
            compressed = self.strategy.compress(transcript, self.budget)
            compressed = _sanitize_tool_messages(compressed)  # 过滤孤立 tool 消息

            # DEBUG: show the compressed context actually sent to the LLM this step
            self._debug_print_msgs(
                title=f"COMPRESSED CONTEXT (step {steps}/{self.max_tool_steps}, strategy={type(self.strategy).__name__})",
                msgs=compressed,
                max_chars=300
            )

            last_compressed_json = [self._msg_to_json(m) for m in compressed]
            last_compressed_text = "\n".join(
                f"{m['role']}: {m['content']}" for m in last_compressed_json
            )
            compression_trace.append({
                "step": steps,
                "phase": "tool_loop",
                "messages": last_compressed_json,
                "text": last_compressed_text,
            })

            assistant_text, tool_calls = call_llm_with_tools(
                compressed,
                model=self.model,
                tools=self.tools_spec if self.tools_spec else None,
                tool_choice=self.tool_choice,
                max_tokens=800,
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
        self._debug_print_msgs(
            title=f"FINALIZATION INPUT (steps_used={steps}, tools_disabled=True)",
            msgs=transcript,
            max_chars=300
        )

        try:
            final_compressed = self.strategy.compress(transcript, self.budget)
            final_compressed = _sanitize_tool_messages(final_compressed)  # 过滤孤立 tool 消息
            final_compressed_json = [self._msg_to_json(m) for m in final_compressed]
            final_compressed_text = "\n".join(
                f"{m['role']}: {m['content']}" for m in final_compressed_json
            )
            compression_trace.append({
                "step": steps,
                "phase": "finalization",
                "messages": final_compressed_json,
                "text": final_compressed_text,
            })
            last_compressed_json = final_compressed_json
            last_compressed_text = final_compressed_text
        except Exception:
            pass

        final_text = call_llm(
            transcript,
            model=self.model,
            max_tokens=800,
            temperature=0.0
        )
        
        transcript.append(Msg("assistant", final_text))

        self.log = {"steps": steps, "used_strategy": type(self.strategy).__name__}
        transcript_json: List[Dict[str, Any]] = [self._msg_to_json(m) for m in transcript]

        return final_text, {
            "transcript": transcript_json,
            "compressed_messages": last_compressed_json,
            "compressed_text": last_compressed_text,
            "compression_trace": compression_trace,
            **self.log
        }