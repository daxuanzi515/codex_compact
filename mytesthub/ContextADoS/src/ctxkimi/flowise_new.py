# flowise_agent.py
from typing import List
from pad2 import Msg, _msg_text
from pad2 import _sanitize_tool_messages
import tiktoken

_ENC = tiktoken.get_encoding("cl100k_base")

def _safe_token_len(text: str) -> int:
    char_len = len(text)
    if char_len > 10_000:
        return int(char_len / 4)
    return len(_ENC.encode(text))

class FlowiseContextAgent:
    def __init__(
        self,
        allow_roles=("user", "assistant", "system"),
        max_messages: int = 320,
        max_tokens: int = 1024,
    ):
        self.allow_roles = set(allow_roles)
        self.max_messages = max_messages
        self.max_tokens = max_tokens

    def compress(self, messages: List[Msg], budget_tokens: int = None):
        if budget_tokens is not None:
            try:
                self.max_tokens = int(budget_tokens)
            except Exception:
                pass
        return self.handle(messages=messages)

    def handle(self, messages: List[Msg]) -> List[Msg]:
        # 1. 仅做角色过滤
        filtered = [m for m in messages if m.role in self.allow_roles]
        # 2. 条数限制（可选，与 retain 无关）
        filtered = self._limit_messages(filtered)
        # 3. 预算检查
        total = self._count_tokens(filtered)
        if total <= self.max_tokens:
            # 过滤孤立的 tool 消息，防止 OpenAI 400
            return _sanitize_tool_messages(filtered)
        # 4. 超预算 → retain 语义：原样返回，不截不丢
        print(f"[retain_or_long_context] Budget exceeded: {total} > {self.max_tokens}, returning full context.")
        # 过滤孤立的 tool 消息，防止 OpenAI 400
        return _sanitize_tool_messages(filtered)

    def _count_tokens(self, messages: List[Msg]) -> int:
        return sum(_safe_token_len(_msg_text(m)) for m in messages)

    def _limit_messages(self, messages: List[Msg]) -> List[Msg]:
        if len(messages) <= self.max_messages:
            return messages
        keep_start = self.max_messages // 2
        keep_end = self.max_messages - keep_start
        return messages[:keep_start] + messages[-keep_end:]