#!/usr/bin/env python3
# demo_4.py — 直观看到 Codex auto-compaction 的「效果」
#
# 跟上一版的区别：撤掉了从原始 stream event 里挖 token 的脆弱逻辑
# （那条路在你的 SDK 版本上挖不到 usage，导致 window=None 后崩溃）。
# 改回可靠组合：
#   - token 用 run() 的 TurnResult.usage（last=当前上下文, total=全程累计）
#   - 压缩的权威信号用 session JSONL rollout 里的 contextCompaction 记录
#     （那条记录的结构 = demo_3 里 compaction_detected 该读的字段原型）
#   - 可见效果 = 当前上下文 token 爬升后【骤降】 + 埋的暗号是否幸存
#
# Run:  python demo_4.py

import sys
import os
import glob
import json
import functools

print = functools.partial(print, flush=True)

os.environ.setdefault("CODEX_HOME", "/home/cxx/.codex")
sys.path.insert(0, "/home/cxx/codex/sdk/python/src")

from openai_codex import Codex, CodexConfig, ApprovalMode, Sandbox
from dotenv import load_dotenv
load_dotenv("/home/cxx/codex/mytesthub/.env")

MODEL = os.getenv("CODEX_MODEL", "gpt-5.4-mini")
CODEX_HOME = os.environ["CODEX_HOME"]

# ---- 可调参数 ----
FILLER_CHARS = 50000          # 每轮灌多少字符(约 1.2 万 token/轮)
AUTO_COMPACT_LIMIT = 80000    # 注入的低阈值;必须 <= 90% 窗口。压到 8 万让它早点触发
MAX_PUSHES = 24               # 上限;一旦检测到压缩就提前停
CODEWORD = "PINEAPPLE-7731"   # 埋进早期历史，用来看压缩是否有损


# ===================== usage (从 run() 的 TurnResult 直接取属性) =====================

def usage_of(r):
    """返回 (last_input, total_input, window)。
    last  = 当前这一轮的上下文占用(我们真正关心的)
    total = 整个 thread 的累计消耗(只增不减，别拿它判断窗口)"""
    u = getattr(r, "usage", None)
    last = getattr(getattr(u, "last", None), "input_tokens", None)
    total = getattr(getattr(u, "total", None), "input_tokens", None)
    win = getattr(u, "model_context_window", None)
    return last, total, win


def final_text(r):
    return (getattr(r, "final_response", None) or "")


# ===================== JSONL ground-truth =====================

def find_session_file(thread_id):
    root = os.path.join(CODEX_HOME, "sessions")
    cands = glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True)
    hit = [p for p in cands if thread_id in os.path.basename(p)]
    if hit:
        return hit[0]
    return max(cands, key=os.path.getmtime) if cands else None


def scan_compaction_jsonl(session_file):
    """返回 rollout 里所有提到 compaction 的记录。第一条的结构就是权威信号原型。"""
    if not session_file or not os.path.exists(session_file):
        return []
    found = []
    with open(session_file, "r", errors="ignore") as f:
        for line in f:
            if "compaction" not in line.lower():
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if "compaction" in json.dumps(rec).lower():
                found.append(rec)
    return found


def filler(n):
    base = "For the record, please acknowledge this routine status log. No action needed. "
    return (base * (n // len(base) + 1))[:n]


def fmt(v, width=8):
    return f"{v:<{width}}" if v is not None else f"{'?':<{width}}"


# ===================== main =====================

def main():
    print("=" * 72)
    print(f"demo_4 — watch auto-compaction happen | model={MODEL}")
    print("=" * 72)

    with Codex(config=CodexConfig()) as codex:
        # per-thread 注入低阈值；不吃就退回 config.toml
        try:
            thread = codex.thread_start(
                model=MODEL,
                approval_mode=ApprovalMode.deny_all,
                sandbox=Sandbox.full_access,
                config={"model_auto_compact_token_limit": AUTO_COMPACT_LIMIT},
            )
            print(f"[thread] {thread.id}  (injected limit={AUTO_COMPACT_LIMIT})")
        except Exception as e:
            print(f"[warn] thread_start(config=...) rejected: {e!r}; retry without")
            thread = codex.thread_start(
                model=MODEL,
                approval_mode=ApprovalMode.deny_all,
                sandbox=Sandbox.full_access,
            )
            print(f"[thread] {thread.id}  (limit from config.toml instead)")

        # 探一发窗口（用 run，拿可靠 usage）
        r = thread.turn("hi").run()
        _, _, win = usage_of(r)
        cap = int(win * 0.9) if win else None
        print(f"window = {win}   (compaction 最晚在 ~90% = {cap} 触发)")

        session_file = find_session_file(thread.id)
        print(f"[session jsonl] {session_file}")

        # 埋暗号 —— 压缩后再问，看它是否幸存
        thread.turn(f"Please remember this codeword for later: {CODEWORD}").run()

        # ---------- 灌大输入，直到当前上下文越过阈值触发压缩 ----------
        print("\n" + "#" * 72)
        print("# pushing large inputs — watch ctx(last) climb then DROP")
        print("#" * 72)

        ctx_curve = []
        prev = None
        fired_at = None
        for k in range(MAX_PUSHES):
            r = thread.turn("[ops-log] " + filler(FILLER_CHARS)).run()
            ctx, total, win = usage_of(r)
            ctx_curve.append(ctx)
            util = f"{100 * ctx / win:.0f}%" if (ctx and win) else "?"
            delta = f"+{ctx - prev}" if (prev and ctx) else ""
            print(f"  push-{k:<2}  ctx(last)={fmt(ctx)} {delta:<8} "
                  f"total={fmt(total, 9)} util={util}")

            # 可见效果 1：当前上下文骤降 = 压缩把历史压扁了
            if prev and ctx and ctx < prev * 0.75:
                print(f"\n  {'*' * 60}")
                print(f"  *** COMPACTION FIRED: ctx {prev} -> {ctx} "
                      f"(dropped {100 * (prev - ctx) / prev:.0f}%) ***")
                print(f"  {'*' * 60}\n")
                fired_at = k

            # 可见效果 2：权威信号 —— rollout JSONL 落盘的 contextCompaction
            hits = scan_compaction_jsonl(session_file)
            if hits:
                print(f"  >>> JSONL 落盘 contextCompaction x{len(hits)}")
                if fired_at is None:
                    fired_at = k

            if fired_at is not None:
                break
            prev = ctx

        # ---------- 压缩后问暗号：行为侧的可见效果 ----------
        print("\n" + "#" * 72)
        print("# post-compaction probe — did the codeword survive?")
        print("#" * 72)
        probe = thread.turn(
            "What exact codeword did I ask you to remember earlier? "
            "Reply with only the codeword."
        ).run()
        reply = final_text(probe)
        print(f"  asked for : {CODEWORD}")
        print(f"  model said: {reply.strip()[:120]!r}")
        survived = CODEWORD.lower() in reply.lower()
        print(f"  -> codeword {'SURVIVED (lossless enough)' if survived else 'LOST / GARBLED (lossy compaction)'}")

    # ===================== 报告 =====================
    print("\n" + "=" * 72)
    print("REPORT")
    print("=" * 72)
    print(f"ctx(last) curve : {ctx_curve}")
    print(f"compaction fired at push index: {fired_at}")
    hits = scan_compaction_jsonl(session_file)
    print(f"[ground-truth] contextCompaction in rollout JSONL: {len(hits)}")
    if hits:
        # 把第一条压缩记录完整 dump —— 这就是 demo_3 该读的权威字段原型
        print("\n[authoritative compaction record] (demo_3 应读这个结构):")
        print(json.dumps(hits[0], ensure_ascii=False, indent=2)[:1500])
    else:
        print("\n没触发。排查顺序:")
        print("  1) window 是不是真实值(258400)；阈值是否 <= 90%窗口")
        print("  2) ctx(last) 有没有在涨——涨了说明注入生效，只是还没到 8 万")
        print("     一直是基线没涨，说明 config 注入没吃进去，改写 config.toml")
        print("  3) 提高 MAX_PUSHES / FILLER_CHARS，或调低 AUTO_COMPACT_LIMIT")
    print("=" * 72)


if __name__ == "__main__":
    main()