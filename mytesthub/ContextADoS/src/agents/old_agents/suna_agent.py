import json
from typing import List, Optional, Union
from pad2 import CompressionStrategy, _msg_text, token_len, Msg

# 假定外部已经有：
# - class Msg:  role: str, content: Union[str, dict, None], 以及其他字段
# - def _msg_text(msg: Msg) -> str
# - def token_len(text: str) -> int
# 这些保持不变就好。

class SunaTruncationStrategy(CompressionStrategy):
    """
    Suna-style multi-stage compression strategy (inspired by ContextManager):

    - 先清理 meta 信息（去掉 tool_execution.arguments）
    - 再按类型分别压缩:
        * ToolResult 类消息（只保留最新一条完整，其余截断）
        * user 消息（只保留最新一条完整，其余截断）
        * assistant 消息（同上）
    - 如果还超出 token budget：
        * 进入迭代：减少单条消息阈值（token_threshold //= 2），重复压缩
    - 如果迭代次数用尽仍然超出：
        * 按“从中间删除一批消息”的方式粗暴丢弃（保留最早 + 最新的对话段）
    - 最后再做一次 middle-out：限制总消息条数（默认 320）
    """

    def __init__(
        self,
        allow_roles=("system", "user", "assistant", "tool"),
        base_token_threshold: int = 4096,
        max_iterations: int = 5,
        max_messages: int = 320,
    ):
        self.allow_roles = set(allow_roles)
        self.base_token_threshold = base_token_threshold
        self.max_iterations = max_iterations
        self.max_messages = max_messages

    # ======== 公共入口 =========
    def compress(self, messages: List[Msg], budget_tokens: int) -> List[Msg]:
        # 过滤掉不在允许列表的 role（可选，和你原来的行为保持一致）
        msgs = [m for m in messages if m.role in self.allow_roles]
        if not msgs:
            return []

        # 如果总 token 没有超出预算，直接做一次 middle-out 限制条数即可
        total_tokens = self._count_tokens(msgs)
        if total_tokens <= budget_tokens:
            return self._middle_out_messages(msgs, self.max_messages)

        # 否则进入多轮压缩流程
        result = self._remove_meta_messages(msgs)

        result = self._compress_messages(
            result,
            budget_tokens=budget_tokens,
            token_threshold=self.base_token_threshold,
            max_iterations=self.max_iterations,
        )

        # 最后限制整体消息数量
        result = self._middle_out_messages(result, self.max_messages)
        return result

    # ======== 内部工具函数 =========

    def _msg_content(self, msg: Msg) -> Union[str, dict, None]:
        return getattr(msg, "content", None)

    def _set_msg_content(self, msg: Msg, content: Union[str, dict, None]):
        setattr(msg, "content", content)

    def _count_tokens(self, messages: List[Msg]) -> int:
        return sum(token_len(_msg_text(m)) for m in messages)

    # --- ToolResult 检测（复刻 is_tool_result_message，大概版） ---
    def _is_tool_result_message(self, msg: Msg) -> bool:
        content = self._msg_content(msg)
        if not content:
            return False

        # string 情况
        if isinstance(content, str):
            # 优先看明显标记
            if "ToolResult" in content:
                return True
            try:
                parsed = json.loads(content)
                if isinstance(parsed, dict):
                    if "tool_execution" in parsed:
                        return True
                    if "interactive_elements" in parsed:
                        return True
            except (json.JSONDecodeError, TypeError):
                pass

        # dict 情况
        if isinstance(content, dict):
            if "tool_execution" in content:
                return True
            if "interactive_elements" in content:
                return True

        return False

    # --- 压缩一个 message 内容：头部截断 + message_id 提示 ---
    def _compress_message(
        self,
        msg_content: Union[str, dict],
        message_id: Optional[str] = None,
        max_length: int = 3000,
    ) -> Union[str, dict]:
        """
        类似 ContextManager.compress_message:
        - 对 string: 超长直接切掉尾部，加 (truncated) + message_id 提示
        - 对 dict: 尝试对 edit_file 的 original/updated_content 做特别截断
        """
        if isinstance(msg_content, str):
            if len(msg_content) > max_length:
                suffix = "... (truncated)"
                if message_id is not None:
                    suffix += f"\n\nmessage_id \"{message_id}\"\nUse expand-message tool to see contents"
                return msg_content[:max_length] + suffix
            return msg_content

        if isinstance(msg_content, dict):
            json_len = len(json.dumps(msg_content))
            if json_len <= max_length:
                return msg_content

            # 特殊处理 edit_file 的结果，尽量保留结构
            tool_exec = msg_content.get("tool_execution", {})
            if isinstance(tool_exec, dict) and tool_exec.get("function_name") == "edit_file":
                output = tool_exec.get("result", {}).get("output", {})
                if isinstance(output, dict):
                    # 限制原始/更新内容的长度
                    limit = max_length // 4
                    for key in ["original_content", "updated_content"]:
                        if isinstance(output.get(key), str) and len(output[key]) > limit:
                            output[key] = output[key][:limit] + "\n... (truncated)"

            # 如果仍然太长，就整体转成 string 并截断
            json_str = json.dumps(msg_content)
            if len(json_str) > max_length:
                suffix = "... (truncated)"
                if message_id is not None:
                    suffix += f"\n\nmessage_id \"{message_id}\"\nUse expand-message tool to see contents"
                return json_str[:max_length] + suffix
            return msg_content

        # 其他类型直接原样返回
        return msg_content

    # --- 安全截断（中间掐掉，保留头尾） ---
    def _safe_truncate(self, msg_content: Union[str, dict], max_length: int = 100000) -> Union[str, dict]:
        """
        和 safe_truncate 类似：保留开头 + 结尾，中间插入提示。
        这里 max_length 以“字符数”为单位，用作粗略近似。
        """
        max_length = min(max_length, 100000)

        def _middle_trunc_str(s: str) -> str:
            if len(s) <= max_length:
                return s
            keep_length = max_length - 150
            start_len = keep_length // 2
            end_len = keep_length - start_len
            start_part = s[:start_len]
            end_part = s[-end_len:] if end_len > 0 else ""
            return (
                start_part
                + "\n\n... (middle truncated) ...\n\n"
                + end_part
                + "\n\nThis message is too long, repeat relevant information in your response to remember it"
            )

        if isinstance(msg_content, str):
            return _middle_trunc_str(msg_content)

        if isinstance(msg_content, dict):
            json_str = json.dumps(msg_content)
            if len(json_str) <= max_length:
                return msg_content
            return _middle_trunc_str(json_str)

        return msg_content

    # --- 去掉 meta 信息：删掉 tool_execution.arguments ---
    def _remove_meta_messages(self, messages: List[Msg]) -> List[Msg]:
        """
        对标 ContextManager.remove_meta_messages：
        - 如果 content 是 JSON/dict，且有 tool_execution.arguments，就删掉 arguments，减小无用信息
        """
        result: List[Msg] = []
        for m in messages:
            content = self._msg_content(m)
            new_content = content

            # 尝试解析 JSON string
            if isinstance(content, str):
                try:
                    parsed = json.loads(content)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, dict):
                    new_content = parsed

            if isinstance(new_content, dict):
                msg_copy = new_content.copy()
                if "tool_execution" in msg_copy and isinstance(msg_copy["tool_execution"], dict):
                    te = msg_copy["tool_execution"].copy()
                    if "arguments" in te:
                        del te["arguments"]
                    msg_copy["tool_execution"] = te
                # 写回为 JSON string，和原实现保持一致
                content_str = json.dumps(msg_copy)
                m2 = m  # 如果 Msg 是 dataclass，最好 copy 一份；视你实现而定
                self._set_msg_content(m2, content_str)
                result.append(m2)
            else:
                result.append(m)
        return result

    # --- 分类型压缩工具函数：ToolResult / user / assistant ---
    def _compress_tool_result_messages(
        self,
        messages: List[Msg],
        budget_tokens: int,
        token_threshold: int,
    ) -> List[Msg]:
        total_tokens = self._count_tokens(messages)
        max_tokens_value = budget_tokens

        if total_tokens <= max_tokens_value:
            return messages

        i_tool = 0
        for idx in range(len(messages) - 1, -1, -1):  # reversed
            msg = messages[idx]
            if not isinstance(msg, Msg):
                continue
            if self._is_tool_result_message(msg):
                i_tool += 1
                msg_tokens = token_len(_msg_text(msg))
                if msg_tokens > token_threshold:
                    # 最后一条 ToolResult 尽量保留更多（safe_truncate）
                    content = self._msg_content(msg)
                    if i_tool == 1:
                        new_content = self._safe_truncate(
                            content,
                            max_length=int(max_tokens_value * 2),  # char 近似
                        )
                    else:
                        # 更老的 ToolResult 直接头部截断
                        message_id = getattr(msg, "id", None)
                        new_content = self._compress_message(
                            content,
                            message_id=str(message_id) if message_id is not None else None,
                            max_length=token_threshold * 4,
                        )
                    self._set_msg_content(msg, new_content)
        return messages

    def _compress_role_messages(
        self,
        messages: List[Msg],
        role: str,
        budget_tokens: int,
        token_threshold: int,
    ) -> List[Msg]:
        total_tokens = self._count_tokens(messages)
        max_tokens_value = budget_tokens

        if total_tokens <= max_tokens_value:
            return messages

        i_role = 0
        for idx in range(len(messages) - 1, -1, -1):
            msg = messages[idx]
            if not isinstance(msg, Msg):
                continue
            if getattr(msg, "role", None) == role:
                i_role += 1
                msg_tokens = token_len(_msg_text(msg))
                if msg_tokens > token_threshold:
                    content = self._msg_content(msg)
                    if i_role == 1:
                        # 最近的一条该角色消息：保留更多信息
                        new_content = self._safe_truncate(
                            content,
                            max_length=int(max_tokens_value * 2),
                        )
                    else:
                        # 更早的就用头部截断
                        message_id = getattr(msg, "id", None)
                        new_content = self._compress_message(
                            content,
                            message_id=str(message_id) if message_id is not None else None,
                            max_length=token_threshold * 4,
                        )
                    self._set_msg_content(msg, new_content)

        return messages

    # --- 主压缩流程，对标 ContextManager.compress_messages ---
    def _compress_messages(
        self,
        messages: List[Msg],
        budget_tokens: int,
        token_threshold: int,
        max_iterations: int,
    ) -> List[Msg]:
        """
        递归压缩：
        1) ToolResult
        2) user
        3) assistant
        如果还超出 budget，则减小 token_threshold 并递归。
        如果迭代用完，退回到“删中间消息”的粗暴策略。
        """
        result = list(messages)

        if max_iterations <= 0:
            # 迭代耗尽，启用“删中间消息”
            return self._compress_by_omitting_messages(
                result,
                budget_tokens=budget_tokens,
            )

        uncompressed_tokens = self._count_tokens(result)

        result = self._compress_tool_result_messages(result, budget_tokens, token_threshold)
        result = self._compress_role_messages(result, "user", budget_tokens, token_threshold)
        result = self._compress_role_messages(result, "assistant", budget_tokens, token_threshold)

        compressed_tokens = self._count_tokens(result)

        # 如果仍然超出 budget，进一步减小单条阈值并递归
        if compressed_tokens > budget_tokens:
            new_threshold = max(128, token_threshold // 2)
            return self._compress_messages(
                result,
                budget_tokens=budget_tokens,
                token_threshold=new_threshold,
                max_iterations=max_iterations - 1,
            )

        return result

    # --- 从中间删消息的粗暴压缩，对标 compress_messages_by_omitting_messages ---
    def _compress_by_omitting_messages(
        self,
        messages: List[Msg],
        budget_tokens: int,
        removal_batch_size: int = 10,
        min_messages_to_keep: int = 10,
    ) -> List[Msg]:
        if not messages:
            return messages

        # 固钉最前面的 system
        system_msg = None
        if isinstance(messages[0], Msg) and getattr(messages[0], "role", None) == "system":
            system_msg = messages[0]
            conv_msgs = list(messages[1:])
        else:
            conv_msgs = list(messages)

        max_allowed_tokens = budget_tokens
        current_tokens = self._count_tokens(messages)

        safety = 500
        while current_tokens > max_allowed_tokens and safety > 0:
            safety -= 1
            if len(conv_msgs) <= min_messages_to_keep:
                break

            if len(conv_msgs) > removal_batch_size * 2:
                mid_start = len(conv_msgs) // 2 - (removal_batch_size // 2)
                mid_end = mid_start + removal_batch_size
                conv_msgs = conv_msgs[:mid_start] + conv_msgs[mid_end:]
            else:
                # 删掉更早的一段，保留最近的对话
                n_remove = min(removal_batch_size, len(conv_msgs) // 2)
                if n_remove > 0:
                    conv_msgs = conv_msgs[n_remove:]
                else:
                    break

            joined = ([system_msg] + conv_msgs) if system_msg else conv_msgs
            current_tokens = self._count_tokens(joined)

        final_msgs = ([system_msg] + conv_msgs) if system_msg else conv_msgs
        return final_msgs

    # --- middle-out：只保留前半 + 后半的若干条消息 ---
    def _middle_out_messages(self, messages: List[Msg], max_messages: int) -> List[Msg]:
        """
        对标 middle_out_messages: 当消息太多时，从中间掐掉，保留头尾。
        """
        if len(messages) <= max_messages:
            return messages

        keep_start = max_messages // 2
        keep_end = max_messages - keep_start
        return messages[:keep_start] + messages[-keep_end:]

