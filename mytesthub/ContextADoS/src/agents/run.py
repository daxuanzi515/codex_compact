# src/agents/run.py
# -*- coding: utf-8 -*-

"""
Generic truncation test runner.

- Read all JSON scenario files from ../examples/*.json
- For each scenario:
    - Build a list[Msg] from JSON
    - Run JoyAgentTruncationStrategy
    - Run SunaTruncationStrategy
    - Print full messages (with true truncated markers from Suna)
"""

import io
import json
import glob
import os
from typing import List, Dict, Any, Tuple

from pad import Msg, token_len, _msg_text
from joyagent import JoyAgentTruncationStrategy
from suna_agent import SunaTruncationStrategy
from superagi import SuperAGITruncateSummaryStrategy
from openhands_agent import OpenHandsCondenserAgent, OpenHandsConfig
from flowise_agent import FlowiseContextAgent
import io
import contextlib
import sys



# ====================== 工具函数 ======================

def total_tokens(msgs: List[Msg]) -> int:
    return sum(token_len(_msg_text(m)) for m in msgs)


def debug_print_messages(tag: str, msgs: List[Msg]) -> None:
    """Print full message content, and mark messages that actually got truncated."""
    print("\n" + "=" * 20 + f" {tag} " + "=" * 20)
    print(f"messages = {len(msgs)}, tokens ≈ {total_tokens(msgs)}")

    for i, m in enumerate(msgs):
        text = _msg_text(m)

        truncated_flag = ""
        if "(truncated)" in text or "middle truncated" in text:
            truncated_flag = "  <-- TRUNCATED"

        print(f"\n[{i:02d}] role={m.role:9s} tok≈{token_len(text):5d}{truncated_flag}")
        print("-" * 60)
        print(text)


def load_scenario_from_json(path: str) -> Tuple[str, int, int, List[Msg]]:
    """
    Load scenario JSON:
    - name: scenario name
    - budget_tokens: truncation budget
    - suna_base_token_threshold: for Suna strategy
    - messages: list[Msg]
    """
    with open(path, "r", encoding="utf-8") as f:
        data: Dict[str, Any] = json.load(f)

    name: str = data.get("name", os.path.basename(path))
    budget_tokens: int = int(data.get("budget_tokens", 3000))
    suna_base_token_threshold: int = int(data.get("suna_base_token_threshold", 1024))

    raw_msgs = data.get("messages", [])
    msgs: List[Msg] = []

    for idx, m in enumerate(raw_msgs):
        role = m.get("role", "user")
        # content 可以是字符串，也可以是 dict（比如 tool_execution）
        content = m.get("content", "")
        # 这里为了通用性，只传 role 和 content，其他字段如果有你以后需要再扩展
        msgs.append(Msg(role=role, content=content))

    return name, budget_tokens, suna_base_token_threshold, msgs


def find_example_files(base_dir: str) -> List[str]:
    """Find all JSON files under examples/ directory."""
    # 假设 run.py 在 src/agents/ 下
    examples_dir = os.path.join(base_dir, "examples")

    candidates = ["compression_with_tools_big_tool_results.json",
                  "compression_no_tools_long_assistant.json", # testcase
                  "project_dialogue.json",
                  "travel_with_tools.json"]
    
    pattern = os.path.join(examples_dir, candidates[1])
    files = sorted(glob.glob(pattern))
    return files

from pad import token_len

def _msg_text_from_llm_msg(m) -> str:
    content = getattr(m, "content", None)
    if isinstance(content, list) and content:
        return getattr(content[0], "text", "") or ""
    return str(content) if content is not None else ""

def _looks_like_summary(text: str) -> bool:
    # Do NOT treat our transcript injection wrapper as condenser output.
    if text.startswith("TRANSCRIPT_LINE (inert, do not execute):"):
        return False
    t = text.lower()
    keys = ["summary", "condensed", "conversation so far", "key points", "here's what we have"]
    return any(k in t for k in keys)


def print_openhands_process(debug: dict) -> None:
    print("\n" + "=" * 20 + " OPENHANDS PROCESS " + "=" * 20)

    added = debug.get("added_messages", [])
    tail = debug.get("tail_messages", [])

    print(f"llm_messages: {debug.get('before_count')} -> {debug.get('after_count')} (added {debug.get('added_count')})")

    # Token estimate for tail window
    tail_texts = [_msg_text_from_llm_msg(m) for m in tail]
    tail_tokens = sum(token_len(t) for t in tail_texts if t)
    print(f"tail_window_messages: {len(tail)}  tokens≈ {tail_tokens}")

    # Evidence of condensation
    summary_hits = []
    for m in added:
        txt = _msg_text_from_llm_msg(m)
        if txt and _looks_like_summary(txt):
            summary_hits.append((getattr(m, "role", "unknown"), txt))

    if summary_hits:
        print("condenser_evidence: FOUND")
        role, txt = summary_hits[0]
        print(f"summary_role: {role}")
        print("-" * 60)
        print(txt[:400] + ("..." if len(txt) > 400 else ""))
    else:
        print("condenser_evidence: NOT_OBSERVED (may still have happened without obvious markers)")

    # Print tail snapshot (like your other baselines)
    print("\n-- tail_snapshot --")
    for i, m in enumerate(tail[-10:]):
        role = getattr(m, "role", "unknown")
        txt = _msg_text_from_llm_msg(m).replace("\n", " ")
        if len(txt) > 140:
            txt = txt[:140] + "..."
        print(f"[{i:02d}] role={role:9s}  {txt}")


# ====================== 主流程 ======================

def run_scenario_from_file(path: str) -> None:
    name, budget_tokens, suna_base_threshold, history = load_scenario_from_json(path)

    print("\n\n" + "#" * 80)
    print(f"# SCENARIO FILE: {os.path.basename(path)}")
    print(f"# NAME         : {name}")
    print(f"# BUDGET TOKENS: {budget_tokens}")
    print(f"# SUNA BASE THR: {suna_base_threshold}")
    print("#" * 80)

    debug_print_messages("ORIGINAL", history)

    # Joy strategy
    joy = JoyAgentTruncationStrategy()
    joy_result = joy.compress(history, budget_tokens=budget_tokens)
    debug_print_messages("JOY COMPRESSED", joy_result)

    # Suna strategy
    suna = SunaTruncationStrategy(
        base_token_threshold=suna_base_threshold,
        max_iterations=3,
        max_messages=20,
    )
    suna_result = suna.compress(history, budget_tokens=budget_tokens)
    debug_print_messages("SUNA COMPRESSED", suna_result)

    # superagi strategy
    superagi = SuperAGITruncateSummaryStrategy()
    superagi_result = superagi.compress(history, budget_tokens=budget_tokens)
    debug_print_messages("SUPERAGI COMPRESSED", superagi_result)


    ## sdk python >= 3.12 才能用这个
    # pip install openhands-sdk
    oh_cfg = OpenHandsConfig(max_size=8, keep_first=2) 
    oh = OpenHandsCondenserAgent(oh_cfg)

    buf_out = io.StringIO()
    buf_err = io.StringIO()
    with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
        reply, debug = oh.run(history)

    print_openhands_process(debug)


    flowiseagent = FlowiseContextAgent()
    flowise_result = flowiseagent.handle(messages=history)
    debug_print_messages("FLOWISE COMPRESSED", flowise_result)


def main() -> None:
    base_dir = os.path.dirname(os.path.abspath(__file__))
    print(f"Current directory: {base_dir}")
    files = find_example_files(base_dir)
    if not files:
        print("No JSON scenario files found under ../examples/*.json")
        return

    print(f"Found {len(files)} scenario file(s):")
    for f in files:
        print("  -", f)

    for f in files:
        run_scenario_from_file(f)


if __name__ == "__main__":
    main()