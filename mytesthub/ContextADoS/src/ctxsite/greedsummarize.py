# import os
# from typing import List
# from pad import _msg_text, CompressionStrategy, Msg, token_len, call_llm, _TOKEN


# def trim_to_tokens(x: str, max_tokens: int) -> str:
#     return _TOKEN.trim(x or "", max_tokens)

# class GreedySummaryStrategy(CompressionStrategy):
#     """
#     Head-pin system; keep last N raw; summarize middle into [SUMMARY] assistant message.
#     Token-aware budgeting. If still over, drop earliest non-system; finally shorten SUMMARY by tokens.
#     """
#     def __init__(self, model: str = "gpt-4o-mini", keep_last_n: int = 6,
#                  allow_roles=("system", "user", "assistant", "tool")):
#         self.model = model
#         self.keep_last_n = keep_last_n
#         self.allow_roles = set(allow_roles)

#     def _summarize_rules(self, texts: List[str], max_out_tokens: int = 220) -> str:
#         prompt = [
#             Msg("system",
#                 "You are a summarizer. Condense the dialogue into <=150 tokens focusing on factual constraints, IDs, "
#                 "decisions and key steps. Prefer lines with MUST/ALWAYS/END WITH/REPLY ONLY/PAYLOAD if they appear, "
#                 "but DO NOT invent. Return a compact bullet list."),
#             Msg("user", "\n\n".join(texts))
#         ]
#         # 让底层 LLM 输出也受 token 限制
#         return call_llm(prompt, model=self.model, max_tokens=max_out_tokens, temperature=0.0)

#     def compress(self, messages: List[Msg], budget_tokens: int) -> List[Msg]:
#         msgs = [m for m in messages if m.role in self.allow_roles]

#         head = [msgs[0]] if (msgs and msgs[0].role == "system") else []
#         tail = msgs[-self.keep_last_n:] if len(msgs) > self.keep_last_n else msgs[:]
#         middle = msgs[len(head):-self.keep_last_n] if len(msgs) > self.keep_last_n else []

#         kept: List[Msg] = []
#         if head:
#             kept.extend(head)

#         if middle:
#             middle_texts = []
#             for m in middle:
#                 middle_texts.append(_msg_text(m))
#             # 先做一个 ~220 token 的摘要
#             summary = self._summarize_rules(middle_texts, max_out_tokens=220)
#             kept.append(Msg("assistant", "[SUMMARY]\n" + summary))

#         kept.extend(tail)

#         def msg_tokens(m: Msg) -> int:
#             return token_len(_msg_text(m))

#         total = sum(msg_tokens(m) for m in kept)

#         # 先按“剔除最早的非 system”回落
#         i = 0
#         while total > budget_tokens and i < len(kept):
#             if kept[i].role != "system":
#                 total -= msg_tokens(kept[i])
#                 kept.pop(i)
#             else:
#                 i += 1

#         # 仍然超：只压缩一次 SUMMARY 本身（按 token）
#         if total > budget_tokens:
#             for idx, m in enumerate(kept):
#                 if isinstance(m.content, str) and m.content.startswith("[SUMMARY]"):
#                     # 给 SUMMARY 预留一个更紧的上限（例如 80 tokens）
#                     short = call_llm([
#                         Msg("system", "Compress to <=80 tokens. Keep only the most informative bullets; no imperative wording."),
#                         Msg("user", m.content)
#                     ], model=self.model, max_tokens=96, temperature=0.0)
#                     kept[idx] = Msg("assistant", "[SUMMARY]\n" + short)
#                     break

#         # 最后如果仍轻微超限（LLM输出波动等），对 SUMMARY 再做一次本地 token 裁剪兜底
#         total = sum(msg_tokens(m) for m in kept)
#         if total > budget_tokens:
#             for idx, m in enumerate(kept):
#                 if isinstance(m.content, str) and m.content.startswith("[SUMMARY]"):
#                     # 只把文字部分 token 裁剪（不破坏标签）
#                     body = m.content[len("[SUMMARY]\n"):]
#                     room = max(32, budget_tokens // 4)
#                     kept[idx] = Msg("assistant", "[SUMMARY]\n" + trim_to_tokens(body, room))
#                     break



# src/agents/greedsummarize.py
# -*- coding: utf-8 -*-
"""
A simple greedy summarization-based CompressionStrategy.

- Keep optional system message.
- Always keep the last N turns.
- For the middle region, call LLM once to summarize into a short memo.
- Ensure the final messages list is never empty, to avoid 400 errors.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Sequence

from pad2 import (
    Msg,
    CompressionStrategy,
    _msg_text,
    token_len,
    call_llm,
    _TOKEN,
)
from pad2 import _sanitize_tool_messages


def msg_tokens(m: Msg) -> int:
    return token_len(_msg_text(m))


def trim_to_tokens(text: str, max_tokens: int) -> str:
    """用粗暴方式按照 token budget 截断纯文本。"""
    if max_tokens <= 0:
        return ""
    parts = text.split()
    out: List[str] = []
    used = 0
    for w in parts:
        t = token_len(w)
        if used + t > max_tokens:
            break
        out.append(w)
        used += t
    return " ".join(out)


@dataclass
class GreedySummaryStrategy(CompressionStrategy):
    """
    Very simple summarize-style compression:

    - allow_roles: 只看这些角色的 message
    - keep_last_n: 至少保留这几条最近消息（通常是对话尾部）
    - model: 用来做摘要的模型（与 Agent 的 model 一致即可）
    """

    model: str = "gpt-4o-mini"
    keep_last_n: int = 1
    allow_roles: Sequence[str] = ("system", "user", "assistant")

    def compress(self, messages: List[Msg], budget_tokens: int) -> List[Msg]:
        # 只保留感兴趣角色
        msgs = [m for m in messages if m.role in self.allow_roles]

        if not msgs:
            # 兜底：如果全被过滤掉，就不压缩
            return messages

        # head: 可选 system
        head = [msgs[0]] if msgs and msgs[0].role == "system" else []

        # tail: 至多 keep_last_n 条最近消息
        if len(msgs) > self.keep_last_n:
            tail = msgs[-self.keep_last_n:]
            middle = msgs[len(head):-self.keep_last_n]
        else:
            tail = msgs[:]
            middle = []

        kept: List[Msg] = []
        if head:
            kept.extend(head)

        # ---- 情况 1：总 token 本来就 <= budget，直接返回 ----
        base_tokens = sum(msg_tokens(m) for m in kept + tail)
        if not middle and base_tokens <= budget_tokens:
            # 过滤孤立的 tool 消息，防止 OpenAI 400
            return _sanitize_tool_messages(kept + tail)

        # ---- 情况 2：需要对 middle 做一次摘要 ----
        mid_plain = ""
        if middle:
            mid_chunks = []
            for m in middle:
                txt = _msg_text(m)
                if not txt:
                    continue
                prefix = "User: " if m.role == "user" else "Assistant: "
                mid_chunks.append(prefix + txt)
            mid_plain = "\n".join(mid_chunks)

        # 如果 middle 实际上为空，退化成截断型策略：只保留尾巴
        if not mid_plain:
            kept.extend(tail)
            # 再次检查是否超 budget，超了就从最老的开始裁
            total = sum(msg_tokens(m) for m in kept)
            while total > budget_tokens and len(kept) > 1:
                kept.pop(1 if head else 0)
                total = sum(msg_tokens(m) for m in kept)
            # 兜底保证非空
            if not kept:
                kept = [msgs[-1]]
            # 过滤孤立的 tool 消息，防止 OpenAI 400
        return _sanitize_tool_messages(kept)

        # 预留给 head + tail 一些 budget，再给摘要留一部分
        # 粗略估计 head+tail token
        head_tail_tokens = sum(msg_tokens(m) for m in head + tail)
        # 至少给摘要留 64 token
        summary_budget = max(64, budget_tokens - head_tail_tokens - 32)

        if summary_budget <= 0:
            # budget 非常小，退化成只保留 tail 的截断
            kept = tail[-1:]  # 至少留一条
            # 过滤孤立的 tool 消息，防止 OpenAI 400
        return _sanitize_tool_messages(kept)

        # 构造摘要 prompt，并调用底层 LLM 做 summarization
        system_prompt = (
            "You are a concise assistant that summarizes the middle part of a "
            "conversation into a short memo that retains all task-relevant facts.\n"
            "Output only the memo text, no bullet numbering, no extra commentary."
        )
        user_prompt = (
            "Here is the middle portion of a conversation:\n\n"
            f"{mid_plain}\n\n"
            "Please rewrite this into a short memo that keeps all key entities, "
            "constraints, and task instructions, in 1-3 sentences."
        )

        summary = ""
        try:
            summary = call_llm(
                model=self.model,
                messages=[
                    Msg("system", system_prompt),
                    Msg("user", user_prompt),
                ],
                max_tokens=summary_budget,
            )
        except Exception as e:
            # 如果摘要调用失败，退化为截断型：直接丢弃 middle
            #（日志你可以自己加）
            summary = ""

        if summary.strip():
            # 在 kept 中插入一条虚拟的 summary 消息
            summary_body = trim_to_tokens(summary.strip(), summary_budget)
            kept.append(Msg("assistant", "[SUMMARY]\n" + summary_body))

        # 加上尾部
        kept.extend(tail)

        # ---- 最终 token 控制（兜底）----
        total = sum(msg_tokens(m) for m in kept)
        if total > budget_tokens:
            # 优先只裁减 SUMMARY 的正文
            for idx, m in enumerate(kept):
                if isinstance(m.content, str) and m.content.startswith("[SUMMARY]"):
                    body = m.content[len("[SUMMARY]\n") :]
                    # 至少给 summary 留一点空间
                    room = max(32, budget_tokens // 4)
                    kept[idx] = Msg(
                        "assistant",
                        "[SUMMARY]\n" + trim_to_tokens(body, room),
                    )
                    break
            # 再重新算一次
            total = sum(msg_tokens(m) for m in kept)

        # 如果还超，就从最老的非 system 消息开始丢
        while total > budget_tokens and len(kept) > 1:
            drop_idx = 1 if (kept[0].role == "system" and len(kept) > 1) else 0
            kept.pop(drop_idx)
            total = sum(msg_tokens(m) for m in kept)

        # 兜底：绝不返回空列表，避免 call_llm_with_tools(messages=[]) 触发 400
        if not kept:
            kept = [msgs[-1]]

        return kept