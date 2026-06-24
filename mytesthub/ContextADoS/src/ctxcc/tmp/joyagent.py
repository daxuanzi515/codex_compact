from typing import List
from pad2 import CompressionStrategy, _msg_text, token_len, Msg
from pad2 import _sanitize_tool_messages

class JoyAgentTruncationStrategy(CompressionStrategy):
    """
    JoyAgent-style tail-first truncation:
    - Pin the first system message (if any) and reserve its token budget.
    - Greedily pack messages from tail to head within remaining budget.
    - Then drop leading non-user messages so that (after optional system)
      the first message is a 'user' turn.
    """
    def __init__(self, allow_roles=("system", "user", "assistant", "tool")):
        self.allow_roles = set(allow_roles)

    def _count_msg_tokens(self, msg: Msg) -> int:
        """
        Java 版本是 tokenCounter.countMessageTokens(message)。
        这里用你现有的 token_len + _msg_text 近似实现。
        如果你有更精确的计数器（比如 tiktoken 封装好的），可以替换掉。
        """
        # 你之前用的是 token_len(_msg_text(msg))
        return token_len(_msg_text(msg))

    def compress(self, messages: List[Msg], budget_tokens: int) -> List[Msg]:
        # 对齐 Java：空列表或预算 < 0 直接返回
        if not messages or budget_tokens < 0:
            return messages

        # 可选：角色过滤（JoyAgent 里是不过滤的，你可以按需保留）
        msgs = [m for m in messages if m.role in self.allow_roles]

        if not msgs:
            return []

        # Step 1: 固钉 system（如果存在）
        head_sys = msgs[0] if msgs[0].role == "system" else None
        remaining = budget_tokens

        if head_sys is not None:
            remaining -= self._count_msg_tokens(head_sys)
            # 和 Java 一样：即便 remaining < 0，也照常继续，
            # 只是后面 tail 贪心一个都塞不进去，最后只剩 system。

        # Step 2: 从尾到头贪心装入（包含 system 本身，保持与 Java 一致）
        kept: List[Msg] = []
        for i in range(len(msgs) - 1, -1, -1):
            m = msgs[i]
            t = self._count_msg_tokens(m)
            if remaining >= t:
                kept.insert(0, m)  # prepend
                remaining -= t
            else:
                break  # 预算不够了，停止往前装

        # Step 3: use assistant 保证完整性
        # 在 kept 里，从头开始删掉所有“不是 user 的消息”，直到遇到第一个 user
        # 注意：这里是对齐 Java 逻辑，要在 **加回 system 之前** 做。
        trim_start = 0
        while trim_start < len(kept) and kept[trim_start].role != "user":
            trim_start += 1
        kept = kept[trim_start:]  # 可能变成空列表

        # Step 4: 如果原始第一条是 system，把它加回开头
        final_msgs: List[Msg] = []
        if head_sys is not None:
            final_msgs.append(head_sys)
        final_msgs.extend(kept)

        # 不能为空
        if not final_msgs:
            # 预算被挤光，也留最后一条 user
            for m in reversed(messages):
                if m.role == "user":
                    final_msgs = [m]
                    break
            else:  # 连 user 都没有
                final_msgs = [messages[-1]] 

        # 过滤孤立的 tool 消息，防止 OpenAI 400
        return _sanitize_tool_messages(final_msgs)
