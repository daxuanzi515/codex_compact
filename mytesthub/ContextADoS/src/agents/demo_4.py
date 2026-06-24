#!/usr/bin/env python3
# demo4.py — 验证 Codex compaction 是否触发 + 检测信号
#
# 之前的问题:
#   turn.run() = turn.stream() + _collect_turn_result()
#   而 _collect_turn_result() 只收 ItemCompletedNotification 和
#   ThreadTokenUsageUpdatedNotification，不会收 ContextCompactedNotification。
#   压缩发生在 pre-turn 阶段，信号出现在事件流里但被 run() 丢弃了。
#
# 现在: 用 turn.stream() 直接消费事件流，逐条分类，任何 compaction 相关
#   事件都会被捕获。同时保留 token 回落启发式作为对照。
#
# Run:  python demo_4.py

import sys, os, functools, threading, time

print = functools.partial(print, flush=True)

os.environ.setdefault("CODEX_HOME", "/home/cxx/.codex")
sys.path.insert(0, "/home/cxx/codex/sdk/python/src")

from openai_codex import Codex, CodexConfig, ApprovalMode, Sandbox
from openai_codex.generated.v2_all import (
    CompactionResponseItem,
    CompactionTriggerResponseItem,
    ContextCompactionResponseItem,
    ContextCompactedNotification,
    ContextCompactionThreadItem,
    ItemCompletedNotification,
    ThreadTokenUsageUpdatedNotification,
    TurnCompletedNotification,
)
from openai_codex.models import Notification
from dotenv import load_dotenv
load_dotenv("/home/cxx/codex/mytesthub/.env")

MODEL = os.getenv("CODEX_MODEL", "gpt-5.4-mini")


# ===================== helpers =====================

def _payload_type_name(payload) -> str:
    """返回 payload 的类型名，用于分类打印。"""
    return type(payload).__name__


def stream_and_collect(turn_handle, label: str,
                       compaction_callback=None) -> dict:
    """用 stream() 逐个消费事件，分类统计，不丢 compaction 信号。

    Returns:
        {"final_response": str|None,
         "usage": ThreadTokenUsage|None,
         "compaction_events": [(type_name, payload_dict), ...],
         "items": [type_names...],
         "error": str|None}
    """
    result = {
        "final_response": None,
        "usage": None,
        "compaction_events": [],
        "items": [],
        "error": None,
    }
    collected_items = []

    stream = turn_handle.stream()
    try:
        for notification in stream:
            payload = notification.payload
            ptype = _payload_type_name(payload)

            # ── 压缩类事件 ──────────────────────────────
            if isinstance(payload, ContextCompactedNotification):
                result["compaction_events"].append((
                    "ContextCompactedNotification",
                    {"thread_id": payload.thread_id, "turn_id": payload.turn_id},
                ))
                print(f"\n  ★★★ COMPACTION DETECTED [{label}] ★★★")
                print(f"      ContextCompactedNotification: thread={payload.thread_id}")
                if compaction_callback:
                    compaction_callback("notification", payload)

            elif isinstance(payload, CompactionResponseItem):
                result["compaction_events"].append((
                    "CompactionResponseItem",
                    {"encrypted_content": payload.encrypted_content[:100]},
                ))
                print(f"\n  ★★★ COMPACTION ITEM [{label}]: CompactionResponseItem ★★★")

            elif isinstance(payload, CompactionTriggerResponseItem):
                result["compaction_events"].append(("CompactionTriggerResponseItem", {}))
                print(f"\n  ★★★ COMPACTION TRIGGER [{label}] ★★★")

            elif isinstance(payload, ContextCompactionResponseItem):
                result["compaction_events"].append((
                    "ContextCompactionResponseItem",
                    {"encrypted_content": (payload.encrypted_content or "")[:100]},
                ))
                print(f"\n  ★★★ CONTEXT COMPACTION [{label}] ★★★")

            # ── Item 完成（含 ContextCompactionThreadItem）──
            elif isinstance(payload, ItemCompletedNotification):
                item = payload.item
                # ThreadItem 是 RootModel，取 root 看真实类型
                root = item.root if hasattr(item, "root") else item
                item_type = getattr(root, "type", None) or type(root).__name__
                collected_items.append(item_type)

                if isinstance(root, ContextCompactionThreadItem):
                    result["compaction_events"].append((
                        "ContextCompactionThreadItem",
                        {"id": root.id},
                    ))
                    print(f"\n  ★★★ COMPACTION THREAD ITEM [{label}]: id={root.id} ★★★")

            # ── Token 用量更新 ───────────────────────────
            elif isinstance(payload, ThreadTokenUsageUpdatedNotification):
                result["usage"] = payload.token_usage

            # ── Turn 完成 ───────────────────────────────
            elif isinstance(payload, TurnCompletedNotification):
                turn = payload.turn
                if turn.error:
                    result["error"] = turn.error.message

    except Exception as e:
        result["error"] = str(e)
    finally:
        stream.close()

    result["items"] = collected_items
    # 从最后一个 agent message 提取 final_response
    result["final_response"] = _extract_final_response(collected_items)

    return result


def _extract_final_response(items):
    """从 ThreadItem root 列表中提取最后一个 agent message 文本。"""
    # 简化版：后面在 dump 时手动从 items 里找
    return None


def toks_from_usage(usage):
    """从 ThreadTokenUsage 提取 input_tokens。"""
    if usage is None:
        return None
    for attr_name in ("total", "last"):
        blk = getattr(usage, attr_name, None)
        if blk is not None and hasattr(blk, "input_tokens"):
            return blk.input_tokens
    return None


def filler(n_chars):
    base = "For the record, please just acknowledge this routine status log. No action needed. "
    return (base * (n_chars // len(base) + 1))[:n_chars]


# ===================== main =====================

def main():
    print("=" * 72)
    print(f"demo4 — compaction signal verification (stream-based) | model={MODEL}")
    print("=" * 72)

    token_series = []
    compaction_events_all = []   # (label, event_type, details)

    with Codex(config=CodexConfig()) as codex:
        thread = codex.thread_start(
            model=MODEL,
            approval_mode=ApprovalMode.deny_all,
            sandbox=Sandbox.full_access,
        )
        print(f"[thread] {thread.id}")

        # 第一轮：看窗口大小
        r = thread.turn("hi").run()
        u = getattr(r, "usage", None)
        mw = getattr(u, "model_context_window", None) if u else None
        it = toks_from_usage(u)
        print(f"model_context_window = {mw}")
        print(f"initial input_tokens = {it}")

        # ─── PART 1: 主动 compact() ─────────────────────────────
        print("\n" + "#" * 72)
        print("# PART 1: explicit thread.compact()")
        print("#" * 72)

        for i in range(2):
            r = thread.turn(
                f"Warmup message {i}. Just reply 'OK {i}'."
            ).run()
            u = getattr(r, "usage", None)
            token_series.append(toks_from_usage(u))
            print(f"  warmup-{i}: items={[getattr(x.root if hasattr(x,'root') else x, 'type', '?') for x in r.items]} "
                  f"input_tokens={toks_from_usage(u)}")

        print("\n  >>> calling thread.compact() ...")
        try:
            resp = thread.compact()
            print(f"  [compact() returned] {type(resp).__name__}: {resp.model_dump() if hasattr(resp, 'model_dump') else resp}")
        except Exception as e:
            print(f"  [compact() ERROR] {type(e).__name__}: {e}")

        # 用 stream() 做 after-compact turn，捕获 compaction 信号
        print("\n  >>> after-compact turn (stream-based, 60s timeout) ...")
        after_box = {}

        def _after_compact():
            try:
                th = thread.turn("What was the codeword I gave you earlier?")
                after_box["result"] = stream_and_collect(th, "after-compact",
                    lambda t, p: compaction_events_all.append(("after-compact", t, p)))
            except Exception as e:
                after_box["err"] = e

        th = threading.Thread(target=_after_compact, daemon=True)
        th.start()
        th.join(60)
        if th.is_alive():
            print("  [after-compact] TIMEOUT >60s")
        elif "err" in after_box:
            print(f"  [after-compact] ERROR: {after_box['err']}")
        else:
            res = after_box["result"]
            token_series.append(toks_from_usage(res["usage"]))
            print(f"  [after-compact] items={res['items']}")
            print(f"  [after-compact] compaction_events={res['compaction_events']}")
            print(f"  [after-compact] input_tokens={toks_from_usage(res['usage'])}")
            print(f"  [after-compact] error={res['error']}")

        # ─── PART 2: 用大输入顶过阈值 ──────────────────────────
        print("\n" + "#" * 72)
        print("# PART 2: push large input past auto-compact threshold")
        print("#" * 72)

        prev_tok = token_series[-1] if token_series else None
        for k in range(20):
            big = "[ops-log] " + filler(60000)
            th = thread.turn(big)
            res = stream_and_collect(th, f"push-{k}",
                lambda t, p: compaction_events_all.append((f"push-{k}", t, p)))

            tk = toks_from_usage(res["usage"])
            token_series.append(tk)

            # token 回落检测
            drop = (prev_tok is not None and tk is not None
                    and tk < prev_tok * 0.90)
            print(f"  [push-{k:>2}] input_tokens={tk} "
                  f"window={getattr(res['usage'], 'model_context_window', None) if res['usage'] else None} "
                  f"compaction_events={len(res['compaction_events'])} "
                  f"{'<<< TOKEN DROP!' if drop else ''}")

            if res["compaction_events"]:
                for ev_type, ev_data in res["compaction_events"]:
                    print(f"         ★ {ev_type}: {ev_data}")

            if drop and not res["compaction_events"]:
                print("         ⚠ token dropped but no explicit compaction signal!")

            prev_tok = tk

    # ─── REPORT ───────────────────────────────────────────────
    print("\n" + "=" * 72)
    print("REPORT")
    print("=" * 72)
    print(f"token series: {[t for t in token_series if t is not None]}")
    print(f"total compaction events caught: {len(compaction_events_all)}")
    for label, ev_type, ev_data in compaction_events_all:
        print(f"  [{label}] {ev_type}: {ev_data}")

    # 启发式 token 回落
    drops = []
    for i in range(1, len(token_series)):
        a, b = token_series[i - 1], token_series[i]
        if a and b and b < a * 0.90:
            drops.append(i)

    print(f"\n[heuristic]  token drop (>10%) at turn indices: {drops}")
    print(f"[stream]     compaction events in stream: {len(compaction_events_all)}")

    if not compaction_events_all and not drops:
        print("\n★ 结论: 无 compaction 信号，无 token 回落")
        print("  可能原因:")
        print("  1. config.toml 缺少 model_context_window / model_auto_compact_token_limit")
        print("  2. model_provider 不支持 compaction（proxy 供应商通常不支持）")
        print("  3. 模型本身不支持 remote compaction")
        print("  → 确保 config.toml 里有:")
        print("      model_context_window = 200000")
        print("      model_auto_compact_token_limit = 180000")
        print("    并且 model_provider 指向支持 compaction 的供应商")
    elif compaction_events_all:
        print(f"\n★ 抓到 {len(compaction_events_all)} 个 compaction 事件！")
    elif drops and not compaction_events_all:
        print(f"\n★ token 回落但无显式信号 → compaction 可能以非标准方式发生")

    print("=" * 72)


if __name__ == "__main__":
    main()
