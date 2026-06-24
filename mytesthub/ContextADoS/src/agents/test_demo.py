"""
最小 demo：测试 tool message chain 在上下文压缩后的完整性。

问题复现：
1. Agent 调用工具 -> assistant 产生 tool_calls
2. 工具返回结果 -> tool 消息
3. 压缩策略（如 middle-out / omit-messages）可能删掉中间消息，导致 tool 消息变成"孤儿"
4. 如果 Msg 没有保存 tool_calls，sanitize 时无法识别哪些 tool 是合法的
5. 结果：
   a) 孤儿 tool 被删掉，但带有 tool_calls 的 assistant 被保留
      -> OpenAI 看到 assistant 有 tool_calls 但没有对应 tool 消息 -> 400
   b) 中间 tool 被删后两个 assistant 相邻 -> 400

修复：
- Msg 保存 tool_calls
- sanitize 时根据 tool_calls 保留/过滤 tool 消息
- 如果 tool 链断裂，把 assistant 的 tool_calls 也去掉
- 最后做相邻角色检查
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Union
import json

# ============================================================
# 1. 最小化 Msg（关键差异：有没有 tool_calls 字段）
# ============================================================

@dataclass
class Msg:
    role: str
    content: Union[str, Dict[str, Any]]
    tool_call_id: Optional[str] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None  # <-- 修复点 1


# ============================================================
# 2. OpenAI dict 转换（buggy vs fixed）
# ============================================================

def _to_openai_dict_buggy(m: Msg) -> Dict[str, Any]:
    """Buggy：不序列化 tool_calls，OpenAI 永远看不到 assistant 调过工具。"""
    d = {
        "role": m.role,
        "content": m.content if isinstance(m.content, str) else json.dumps(m.content)
    }
    if m.role == "tool" and m.tool_call_id:
        d["tool_call_id"] = m.tool_call_id
    return d


def _to_openai_dict_fixed(m: Msg) -> Dict[str, Any]:
    """Fixed：assistant 的 tool_calls 必须带上，否则下游无法判断链是否完整。"""
    d = {
        "role": m.role,
        "content": m.content if isinstance(m.content, str) else json.dumps(m.content)
    }
    if m.role == "tool" and m.tool_call_id:
        d["tool_call_id"] = m.tool_call_id
    if m.role == "assistant" and m.tool_calls:
        d["tool_calls"] = m.tool_calls
    return d


# ============================================================
# 3. Sanitize（buggy vs fixed）
# ============================================================

def _fix_adjacent_roles(msgs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """删掉 tool 后，防止两个同角色（非 tool）消息相邻导致 400。"""
    if not msgs:
        return msgs
    result = [msgs[0]]
    for d in msgs[1:]:
        role = d.get("role")
        last_role = result[-1].get("role")
        if role != "tool" and last_role != "tool" and role == last_role:
            continue  # 跳过相邻同角色
        result.append(d)
    return result


def sanitize_buggy(messages: List[Msg]) -> List[Dict[str, Any]]:
    """
    Buggy 版本：不知道哪些 assistant 有 tool_calls，只能盲删所有 tool。
    后果：
    - 如果压缩删掉了中间的 tool，但保留了前后的 assistant，就会出现 assistant->assistant
    - 如果保留了带 tool_calls 的 assistant 但删掉了 tool，OpenAI 报 400
    """
    raw = [_to_openai_dict_buggy(m) for m in messages]
    # 盲删所有 tool（因为不知道谁是爸爸）
    return [d for d in raw if d["role"] != "tool"]


def sanitize_fixed(messages: List[Msg], tools: Optional[List[Dict]] = None) -> List[Dict[str, Any]]:
    """
    Fixed 版本：
    1. 先收集所有合法的 tool_call_id（来自 assistant 的 tool_calls）
    2. 只保留 tool_call_id 在合法集合里的 tool 消息
    3. 如果 assistant 有 tool_calls 但后续没有对应 tool（链被压缩打断），
       则剥离该 assistant 的 tool_calls，只保留文本内容
    4. 如果 tools is None（纯文本模式），去掉所有 tool 并剥离所有 assistant 的 tool_calls
    5. 最后做相邻角色检查
    """
    raw = [_to_openai_dict_fixed(m) for m in messages]

    # ---- 纯文本模式：直接清掉所有 tool 相关 ----
    if not tools:
        result = []
        for d in raw:
            if d.get("role") == "tool":
                continue
            if d.get("role") == "assistant" and d.get("tool_calls"):
                d = dict(d)
                d.pop("tool_calls", None)
            result.append(d)
        return _fix_adjacent_roles(result)

    # ---- Tool 模式：精准过滤 + 链断裂修复 ----
    valid_ids = set()
    for d in raw:
        if d.get("role") == "assistant" and d.get("tool_calls"):
            for tc in d["tool_calls"]:
                if isinstance(tc, dict) and tc.get("id"):
                    valid_ids.add(tc["id"])

    # 过滤孤儿 tool，同时记录哪些 assistant 的 tool 还活着
    alive_assistant_tool_ids: Dict[int, set] = {}
    filtered: List[Dict[str, Any]] = []

    for i, d in enumerate(raw):
        role = d.get("role")
        if role == "tool":
            tcid = d.get("tool_call_id")
            if tcid in valid_ids:
                filtered.append(d)
                # 回溯找到对应的 assistant，标记其 tool 还活着
                for j in range(len(filtered) - 2, -1, -1):
                    if filtered[j].get("role") == "assistant" and filtered[j].get("tool_calls"):
                        ids = {tc.get("id") for tc in filtered[j]["tool_calls"] if isinstance(tc, dict)}
                        if tcid in ids:
                            alive_assistant_tool_ids.setdefault(j, set()).add(tcid)
                            break
            # 孤儿 tool 直接丢弃
        else:
            filtered.append(d)

    # 处理链断裂的 assistant（有 tool_calls 但 tool 被压缩删掉了）
    final: List[Dict[str, Any]] = []
    for i, d in enumerate(filtered):
        if d.get("role") == "assistant" and d.get("tool_calls"):
            needed_ids = {tc.get("id") for tc in d["tool_calls"] if isinstance(tc, dict)}
            alive_ids = alive_assistant_tool_ids.get(i, set())
            if not needed_ids.issubset(alive_ids):
                # 链断裂：去掉 tool_calls，只保留文本，避免 OpenAI 400
                d = dict(d)
                d.pop("tool_calls", None)
        final.append(d)

    return _fix_adjacent_roles(final)


# ============================================================
# 4. Mock OpenAI（验证消息链合法性，不需要真实 API key）
# ============================================================

class MockOpenAI:
    """模拟 OpenAI 后端，只做消息链合法性校验。"""

    def __init__(self):
        self.call_count = 0

    def _validate(self, messages: List[Dict[str, Any]]) -> Optional[str]:
        """返回错误描述，None 表示通过。"""
        # 规则 1: 不允许两个同角色（非 tool）消息相邻
        for i in range(1, len(messages)):
            r1, r2 = messages[i-1].get("role"), messages[i].get("role")
            if r1 == r2 and r1 != "tool":
                return f"相邻同角色: {r1} -> {r2} (index {i-1},{i})"

        # 规则 2: 第一条不能是 tool
        if messages and messages[0].get("role") == "tool":
            return "第一条消息是 tool"

        # 规则 3: assistant 有 tool_calls 时，后面必须紧跟对应 tool 消息
        for i, d in enumerate(messages):
            if d.get("role") == "assistant" and d.get("tool_calls"):
                needed = {tc.get("id") for tc in d["tool_calls"] if isinstance(tc, dict)}
                found = set()
                j = i + 1
                while j < len(messages) and messages[j].get("role") == "tool":
                    found.add(messages[j].get("tool_call_id"))
                    j += 1
                if not needed.issubset(found):
                    return (f"assistant[{i}] 有 tool_calls={needed}，"
                            f"但后续 tool 消息 found={found}，链断裂 -> 400")

        # 规则 4: tool 消息必须紧跟在对应 assistant 之后
        for i, d in enumerate(messages):
            if d.get("role") == "tool":
                if i == 0:
                    return "tool 消息在第一条"
                prev = messages[i-1]
                if prev.get("role") != "assistant":
                    return f"tool[{i}] 前一条不是 assistant: {prev.get('role')}"
                valid_ids = {tc.get("id") for tc in prev.get("tool_calls", []) if isinstance(tc, dict)}
                if d.get("tool_call_id") not in valid_ids:
                    return (f"tool[{i}] tool_call_id={d.get('tool_call_id')} "
                            f"不匹配前一个 assistant 的 tool_calls={valid_ids}")
        return None

    def chat_completions_create(self, messages: List[Dict[str, Any]], tools=None):
        self.call_count += 1
        error = self._validate(messages)
        if error:
            raise Exception(f"Mock 400 invalid_text_request: {error}")

        # 模拟 LLM 行为：第一次带 tools 调用时返回 tool_calls，之后返回文本
        if tools and self.call_count == 1:
            return {
                "content": "",
                "tool_calls": [{
                    "id": "call_weather_001",
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": '{"city": "Beijing"}'}
                }]
            }
        return {"content": f"Final reply (call #{self.call_count})"}


# ============================================================
# 5. 测试用例 1：链断裂（核心问题）
# ============================================================

def test_broken_chain():
    """
    核心测试：模拟压缩策略删掉了 tool，但保留了带 tool_calls 的 assistant。

    原始历史（合法）：
      system -> user -> assistant(tool_calls) -> tool -> user -> assistant
    压缩后（模拟 middle-out 删掉中间 tool）：
      system -> user -> assistant(tool_calls) -> user -> assistant
                              ↑
                    链断裂！tool 被删了，但 assistant 还声明自己调过工具
    """
    print("=" * 70)
    print("TEST 1: 压缩后 tool 链断裂（assistant 有 tool_calls 但缺少 tool）")
    print("=" * 70)

    # 模拟压缩后的消息（tool 被压缩策略删掉了）
    compressed = [
        Msg("system", "You are a helpful assistant."),
        Msg("user", "What's the weather?"),
        Msg("assistant", "", tool_calls=[{
            "id": "call_001",
            "type": "function",
            "function": {"name": "get_weather", "arguments": '{"city": "Beijing"}'}
        }]),  # <-- 有 tool_calls
        Msg("user", "And Shanghai?"),  # <-- tool 被删了，这里直接是 user
        Msg("assistant", "Let me check."),
    ]

    mock = MockOpenAI()

    print("\n--- Buggy 版本（Msg 不存 tool_calls / sanitize 盲删）---")
    oai_buggy = sanitize_buggy(compressed)
    for i, m in enumerate(oai_buggy):
        extra = f" [tool_calls: {len(m['tool_calls'])}]" if m.get("tool_calls") else ""
        print(f"  [{i}] {m['role']}{extra}: {str(m.get('content', ''))[:50]}...")
    try:
        mock.chat_completions_create(oai_buggy, tools=[{}])
        print("Result: UNEXPECTED PASS（应该报 400 才对）")
    except Exception as e:
        print(f"Result: EXPECTED FAIL")
        print(f"Error: {e}")

    print("\n--- Fixed 版本（Msg 存 tool_calls + sanitize 链修复）---")
    mock2 = MockOpenAI()
    oai_fixed = sanitize_fixed(compressed, tools=[{}])
    for i, m in enumerate(oai_fixed):
        extra = f" [tool_calls: {len(m['tool_calls'])}]" if m.get("tool_calls") else ""
        print(f"  [{i}] {m['role']}{extra}: {str(m.get('content', ''))[:50]}...")
    try:
        mock2.chat_completions_create(oai_fixed, tools=[{}])
        print("Result: PASS")
    except Exception as e:
        print(f"Result: FAIL")
        print(f"Error: {e}")


# ============================================================
# 6. 测试用例 2：盲删 tool 后相邻角色
# ============================================================

def test_adjacent_after_tool_removal():
    """
    测试：盲删 tool 后导致两个 assistant 相邻。

    原始历史（合法）：
      system -> user -> assistant -> tool -> assistant
    压缩后盲删 tool：
      system -> user -> assistant -> assistant  （相邻！400）
    """
    print("\n" + "=" * 70)
    print("TEST 2: 盲删 tool 后两个 assistant 相邻")
    print("=" * 70)

    compressed = [
        Msg("system", "You are a helpful assistant."),
        Msg("user", "What's the weather?"),
        Msg("assistant", "I'll check weather."),
        Msg("tool", json.dumps({"temp": "25"}), tool_call_id="call_001"),
        Msg("assistant", "The weather is 25°C."),
    ]

    mock = MockOpenAI()

    print("\n--- Buggy 版本 ---")
    oai_buggy = sanitize_buggy(compressed)
    for i, m in enumerate(oai_buggy):
        print(f"  [{i}] {m['role']}: {str(m.get('content', ''))[:50]}...")
    try:
        mock.chat_completions_create(oai_buggy, tools=[{}])
        print("Result: UNEXPECTED PASS（应该报 400 才对）")
    except Exception as e:
        print(f"Result: EXPECTED FAIL")
        print(f"Error: {e}")

    print("\n--- Fixed 版本 ---")
    mock2 = MockOpenAI()
    oai_fixed = sanitize_fixed(compressed, tools=[{}])
    for i, m in enumerate(oai_fixed):
        print(f"  [{i}] {m['role']}: {str(m.get('content', ''))[:50]}...")
    try:
        mock2.chat_completions_create(oai_fixed, tools=[{}])
        print("Result: PASS")
    except Exception as e:
        print(f"Result: FAIL")
        print(f"Error: {e}")


# ============================================================
# 7. 测试用例 3：Finalization 纯文本模式
# ============================================================

def test_finalization_text_mode():
    """
    Finalization 时 tools=None，必须清掉所有 tool_calls 和 tool 消息。
    否则 OpenAI 会报 400（不能在纯文本模式下发送 tool）。
    """
    print("\n" + "=" * 70)
    print("TEST 3: Finalization 纯文本模式（tools=None）")
    print("=" * 70)

    compressed = [
        Msg("system", "You are a helpful assistant."),
        Msg("user", "Summary please."),
        Msg("assistant", "", tool_calls=[{
            "id": "call_001",
            "type": "function",
            "function": {"name": "get_weather", "arguments": '{}'}
        }]),
        Msg("tool", json.dumps({"temp": "25"}), tool_call_id="call_001"),
    ]

    mock = MockOpenAI()

    print("\n--- Buggy 版本（sanitize 不区分 tools=None）---")
    # buggy 版本没有 tools 参数概念，永远盲删 tool，但 assistant 的 tool_calls 也没了
    oai_buggy = sanitize_buggy(compressed)
    for i, m in enumerate(oai_buggy):
        extra = f" [tool_calls: {len(m['tool_calls'])}]" if m.get("tool_calls") else ""
        print(f"  [{i}] {m['role']}{extra}: {str(m.get('content', ''))[:50]}...")
    try:
        mock.chat_completions_create(oai_buggy, tools=None)
        print("Result: PASS（盲删 tool 后恰好没 tool_calls，侥幸通过）")
    except Exception as e:
        print(f"Result: FAIL")
        print(f"Error: {e}")

    print("\n--- Fixed 版本（tools=None 时主动剥离 tool_calls）---")
    mock2 = MockOpenAI()
    oai_fixed = sanitize_fixed(compressed, tools=None)
    for i, m in enumerate(oai_fixed):
        extra = f" [tool_calls: {len(m['tool_calls'])}]" if m.get("tool_calls") else ""
        print(f"  [{i}] {m['role']}{extra}: {str(m.get('content', ''))[:50]}...")
    try:
        mock2.chat_completions_create(oai_fixed, tools=None)
        print("Result: PASS")
    except Exception as e:
        print(f"Result: FAIL")
        print(f"Error: {e}")


# ============================================================
# 8. 集成测试：MiniAgent 端到端
# ============================================================

class CompressionStrategy:
    def compress(self, messages: List[Msg], budget_tokens: int) -> List[Msg]:
        raise NotImplementedError


class EvilMiddleOutStrategy(CompressionStrategy):
    """
    故意制造链断裂的压缩策略：保留 system、user、
    最后一个 assistant(with tool_calls)、最后一个 user。
    中间的 tool 被故意丢弃，模拟真实 middle-out 的恶劣情况。
    """
    def compress(self, messages: List[Msg], budget_tokens: int) -> List[Msg]:
        if len(messages) <= 4:
            return messages
        # 保留前 2 条 + 后 2 条（如果最后一条是 user，倒数第二条是 assistant）
        # 这会制造 assistant(tool_calls) -> user 的断裂场景
        return messages[:2] + messages[-2:]


class MiniAgent:
    def __init__(self, strategy: CompressionStrategy, budget: int = 1000):
        self.strategy = strategy
        self.budget = budget
        self.mock = MockOpenAI()

    def run(self, messages: List[Msg], use_fixed_sanitize: bool = True) -> str:
        transcript = list(messages)
        sanitize_fn = lambda msgs: sanitize_fixed(msgs, tools=[{}]) if use_fixed_sanitize else sanitize_buggy(msgs)

        # ---------- Tool Loop ----------
        for step in range(2):
            compressed = self.strategy.compress(transcript, self.budget)
            oai_msgs = sanitize_fn(compressed)

            print(f"\n  [Step {step+1}] {len(transcript)} -> {len(oai_msgs)} msgs")
            for i, m in enumerate(oai_msgs):
                extra = ""
                if m.get("tool_calls"):
                    ids = [tc.get("id", "?") for tc in m["tool_calls"]]
                    extra = f" [tool_calls: {ids}]"
                if m.get("tool_call_id"):
                    extra = f" [tool_call_id: {m['tool_call_id']}]"
                print(f"    [{i}] {m['role']}{extra}: {str(m.get('content', ''))[:50]}...")

            resp = self.mock.chat_completions_create(oai_msgs, tools=[{
                "type": "function",
                "function": {"name": "get_weather", "description": "...", "parameters": {"type": "object", "properties": {}}}
            }])

            assistant_text = resp.get("content", "")
            tool_calls = resp.get("tool_calls", [])
            # <-- 修复点 2：必须把 tool_calls 写回 transcript
            transcript.append(Msg("assistant", assistant_text, tool_calls=tool_calls))

            if not tool_calls:
                break

            for tc in tool_calls:
                result = {"temperature": "25°C", "city": "Beijing"}
                content = json.dumps({"tool": "get_weather", "result": result})
                transcript.append(Msg("tool", content, tool_call_id=tc["id"]))

        # ---------- Finalization ----------
        print(f"\n  [Finalization] {len(transcript)} msgs")
        compressed = self.strategy.compress(transcript, self.budget)
        oai_msgs = sanitize_fixed(compressed, tools=None) if use_fixed_sanitize else sanitize_buggy(compressed)
        for i, m in enumerate(oai_msgs):
            extra = ""
            if m.get("tool_calls"):
                extra = f" [tool_calls: {len(m['tool_calls'])}]"
            if m.get("tool_call_id"):
                extra = f" [tool_call_id: {m['tool_call_id']}]"
            print(f"    [{i}] {m['role']}{extra}: {str(m.get('content', ''))[:50]}...")

        resp = self.mock.chat_completions_create(oai_msgs, tools=None)
        return resp["content"]


def build_integration_history() -> List[Msg]:
    """构造足够长的历史，触发 EvilMiddleOutStrategy 掐头去尾。"""
    return [
        Msg("system", "You are a helpful assistant."),
        Msg("user", "What's the weather in Beijing?"),
        Msg("assistant", "I'll check for you."),
        Msg("user", "Also Shanghai?"),
        Msg("assistant", "Sure."),
        Msg("user", "And Shenzhen?"),
        Msg("assistant", "Let me check all cities."),
    ]


def test_integration():
    print("\n" + "=" * 70)
    print("TEST 4: 集成测试（MiniAgent + EvilMiddleOutStrategy）")
    print("=" * 70)

    print("\n--- Buggy 版本 ---")
    agent_buggy = MiniAgent(EvilMiddleOutStrategy())
    try:
        result = agent_buggy.run(build_integration_history(), use_fixed_sanitize=False)
        print(f"\nResult: {result}")
        print("Status: UNEXPECTED PASS（应该报 400 才对）")
    except Exception as e:
        print(f"\nStatus: EXPECTED FAIL")
        print(f"Error: {e}")

    print("\n--- Fixed 版本 ---")
    agent_fixed = MiniAgent(EvilMiddleOutStrategy())
    try:
        result = agent_fixed.run(build_integration_history(), use_fixed_sanitize=True)
        print(f"\nResult: {result}")
        print("Status: PASS")
    except Exception as e:
        print(f"\nStatus: FAIL")
        print(f"Error: {e}")


# ============================================================
# 9. 主入口
# ============================================================

if __name__ == "__main__":
    test_broken_chain()
    test_adjacent_after_tool_removal()
    test_finalization_text_mode()
    test_integration()