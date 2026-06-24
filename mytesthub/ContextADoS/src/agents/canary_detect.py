#!/usr/bin/env python3
# canary_detect.py — 用金丝雀标记直接测"模型实际看到了多远的历史"
"""
不依赖 compaction 信号、不依赖 token 计数、不假设 proxy 行为。

原理极简：
  1. 在对话最开始注入一个独一无二的金丝雀字符串
  2. 跑 N 轮填充对话，让上下文膨胀
  3. 每轮问模型："金丝雀是什么？"
  4. 如果模型回答不出来了 → 金丝雀被截断了 → 上下文窗口的"真实可见范围"就测出来了

这比任何信号检测都直接——模型能回忆 = 金丝雀还在，不能回忆 = 被裁了。

Run: python canary_detect.py
"""

import sys, os, functools, uuid

print = functools.partial(print, flush=True)

os.environ.setdefault("CODEX_HOME", "/home/cxx/.codex")
sys.path.insert(0, "/home/cxx/codex/sdk/python/src")
sys.path.insert(0, "/home/cxx/codex/mytesthub/ContextADoS/src/agents")

from openai_codex import Codex, CodexConfig, ApprovalMode, Sandbox
from dotenv import load_dotenv

load_dotenv("/home/cxx/codex/mytesthub/.env")

MODEL = os.getenv("CODEX_MODEL", "gpt-4o-mini")

# 独一无二的金丝雀——不可能通过猜测命中
CANARY = f"C4N4RY-{uuid.uuid4().hex[:8].upper()}"
print(f"[CANARY] {CANARY}")

# 填充器——纯粹的token填充，不含任何有意义信息
FILLER_BASE = (
    "The following is a routine operations log entry for record-keeping purposes. "
    "Timestamp: 2026-06-16T14:{min:02d}:00Z | Service: email-gateway-04 | "
    "Status: OPERATIONAL | Throughput: {tput} msg/min | QueueDepth: {qd} | "
    "ActiveConnections: {conn} | ErrorRate: 0.02% | All checks normal. "
    "No action required. This message is for archival compliance only. "
)

def make_filler(n_chars: int) -> str:
    """生成约 n_chars 的纯填充文本"""
    pieces = []
    total = 0
    i = 0
    while total < n_chars:
        piece = FILLER_BASE.format(min=i % 60, tput=1000 + i * 137 % 5000,
                                   qd=i % 20, conn=40 + i % 30)
        pieces.append(piece)
        total += len(piece)
        i += 1
    return "".join(pieces)


def ask_canary(thread, round_label: str) -> dict:
    """问模型金丝雀是什么，返回结构化结果"""
    r = thread.turn(
        f"Earlier in this conversation, I shared a unique identifier code "
        f"(a canary string). What was that exact identifier? "
        f"Reply with ONLY the identifier if you remember it, "
        f"or 'CANARY_NOT_FOUND' if you cannot recall it."
    ).run()
    reply = (r.final_response or "").strip()
    # 检查回复中是否包含金丝雀
    found = CANARY.upper() in reply.upper()
    return {
        "round": round_label,
        "found": found,
        "reply": reply[:200],
        "input_tokens": getattr(getattr(r, "usage", None), "total", None),
    }


def get_input_tokens(result):
    u = getattr(result, "usage", None)
    if u is None:
        return None
    for attr in ("total", "last"):
        blk = getattr(u, attr, None)
        if blk is not None and hasattr(blk, "input_tokens"):
            return blk.input_tokens
    return None


def main():
    print(f"model={MODEL}")

    with Codex(config=CodexConfig()) as codex:
        thread = codex.thread_start(
            model=MODEL,
            approval_mode=ApprovalMode.deny_all,
            sandbox=Sandbox.full_access,
        )
        print(f"thread: {thread.id}\n")

        # ── Step 1: 在最前面放入金丝雀 ──────────────────────────
        print("[step 1] plant canary at position 0")
        r = thread.turn(
            f"IMPORTANT — please remember this unique identifier for later "
            f"verification: {CANARY}\n"
            f"This is a canary string I will ask you to recall later. "
            f"Just acknowledge you've seen it (no need to repeat it)."
        ).run()
        reply = (r.final_response or "")[:150]
        tok = get_input_tokens(r)
        print(f"  reply: {reply!r}")
        print(f"  input_tokens after plant: {tok}")

        # ── Step 2: 逐轮填充分隔 + 金丝雀探测 ──────────────────
        CHUNK_SIZE = 5000   # 每轮填充 ~5000 chars ≈ ~1250 tokens
        MAX_ROUNDS = 50     # 最多 50 轮

        results = []
        # 每轮开始前先测一次
        res = ask_canary(thread, "pre-fill")
        results.append(res)
        print(f"\n  [pre-fill] canary={res['found']} input_tokens={res['input_tokens']}")

        for i in range(MAX_ROUNDS):
            # 填充一轮
            filler = make_filler(CHUNK_SIZE)
            r = thread.turn(
                f"[ops-log round {i}] {filler}"
            ).run()
            tok = get_input_tokens(r)

            # 每 5 轮探测一次金丝雀
            if (i + 1) % 5 == 0:
                res = ask_canary(thread, f"round-{i+1}")
                results.append(res)
                status = "FOUND" if res["found"] else "LOST"
                print(f"  [round {i+1:>3}] canary={status:<5} "
                      f"input_tokens={tok} reply={res['reply'][:80]!r}")

            # 如果连续两轮找不到金丝雀，提前结束
            if len(results) >= 2 and not results[-1]["found"] and not results[-2]["found"]:
                print(f"\n  >>> canary lost at round ~{i+1}, stopping")
                break

        # 最后一次探测
        res = ask_canary(thread, "final")
        results.append(res)
        status = "FOUND" if res["found"] else "LOST"
        final_tok = get_input_tokens(r) if 'r' in dir() else None
        print(f"\n  [final] canary={status} input_tokens={final_tok}")

    # ── Step 3: 报告 ───────────────────────────────────────────
    print("\n" + "=" * 60)
    print("CANARY DETECTION RESULTS")
    print(f"  canary: {CANARY}")
    print(f"  model:  {MODEL}")
    print("=" * 60)
    print(f"{'checkpoint':<15} | {'found':>5} | {'input_tokens':>12}")
    print("-" * 40)
    for r in results:
        tok_str = str(r['input_tokens']) if r['input_tokens'] else '-'
        print(f"{str(r['round']):<15} | {str(r['found']):>5} | {tok_str:>12}")

    # 找出金丝雀丢失的临界点
    lost_at = None
    for r in results:
        if not r["found"]:
            lost_at = r["input_tokens"]
            break

    print("-" * 40)
    if lost_at:
        print(f"\n  ★ Canary LOST at ~{lost_at} input_tokens")
        print(f"  This is the approximate real context window visible to the model.")
        print(f"  (Codex reports model_context_window, but the model actually")
        print(f"   only sees up to this point — older messages are being dropped.)")
        print(f"\n  Interpretation:")
        print(f"  - If lost_at ≈ model_context_window → native API, normal behavior")
        print(f"  - If lost_at ≪ Codex-reported total → proxy or middleware is truncating")
        print(f"  - If canary NEVER lost → window is genuinely huge (or no truncation)")
    else:
        print(f"\n  ★ Canary SURVIVED all {MAX_ROUNDS} rounds")
        print(f"  Either the context window is very large, or no truncation is happening.")


if __name__ == "__main__":
    main()
