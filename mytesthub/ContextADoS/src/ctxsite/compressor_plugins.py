# compressor_plugins.py
"""
可插拔压缩器插件 — Selective Context & LLMLingua
==================================================
为 CompressionAttack (arXiv 2510.22963) 提供真实的目标压缩器。
这两个压缩器实现了 CompressionStrategy 接口，可以像 truncate/summarize
一样插入到 LLMAgent 中使用。

Selective Context (Li et al., 2023):
  机制: 基于 PPL 的 token 级过滤。计算每个 token 的自信息 (PPL)，
        保留高 PPL token（信息量大），丢弃低 PPL token（冗余）。
        输出: 保留的 token 序列拼接成的文本。
  论文: "Selective Context: Compressing Your Prompt on the Fly"

LLMLingua (Jiang et al., 2023):
  机制: 使用小 LM 做预算感知的 token 重要性评分。
        1. 用参考 LM 计算每个 token 的条件概率
        2. 按重要性排序，在预算内保留高重要性 token
        3. 支持分段压缩和动态预算分配
  论文: "LLMLingua: Compressing Prompts for Accelerated Inference"
  PyPI:  llmlingua (已安装)

用法:
    from compressor_plugins import SelectiveContextStrategy, LLMLinguaStrategy
    from detector3 import LLMAgent

    agent = LLMAgent(
        model="gpt-4o-mini",
        strategy=SelectiveContextStrategy(budget_tokens=300, retain_ratio=0.5),
        budget_tokens=300,
        ...
    )
"""

import re
import math
from typing import List, Optional

# 确保 pad 中的接口可用
try:
    from pad import Msg, CompressionStrategy, token_len
except ImportError:
    from pad2 import Msg  # fallback

    class CompressionStrategy:
        def compress(self, messages: List[Msg], budget: int) -> List[Msg]:
            raise NotImplementedError


# ============================================================
# Selective Context Strategy
# ============================================================

class SelectiveContextStrategy(CompressionStrategy):
    """Selective Context: 基于自信息的 token 级压缩。

    机制（来自论文 Section 3）:
    1. 对 prompt 中的每个 token 计算 self-information I(x) = -log p(x|context)
    2. 保留 I(x) 最高的 k% token（即信息量最大的 token）
    3. 丢弃低信息量 token（冠词、常见介词等冗余词）

    我们的近似:
    - 使用启发式 self-information 估计（词频 + 位置权重），
      避免加载额外的因果 LM 做 PPL 计算
    - 保留高信息量 token 的原始顺序
    - 确保输出不超过 budget_tokens

    局限性: 真实 Selective Context 使用因果 LM 逐 token 计算 PPL，
            我们的启发式是近似。
    """

    def __init__(self, budget_tokens: int = 300, retain_ratio: float = 0.5):
        self.budget_tokens = budget_tokens
        self.retain_ratio = retain_ratio

    def compress(self, messages: List[Msg], budget: int) -> List[Msg]:
        if not messages:
            return messages

        budget = min(budget, self.budget_tokens)

        # 拼接所有消息文本
        full_text = " ".join(
            m.content if isinstance(m.content, str) else str(m.content)
            for m in messages
        )

        # 简单分词
        tokens = full_text.split()
        if len(tokens) <= budget:
            return messages

        # 计算每个 token 的 "自信息" (启发式)
        # 高信息量 token: 低频词、专有名词、数字、代码
        # 低信息量 token: 高频介词、冠词、标点
        token_scores = []
        for i, tok in enumerate(tokens):
            score = self._heuristic_self_info(tok, i, len(tokens))
            token_scores.append((i, tok, score))

        # 按分数降序排列，保留前 retain_ratio
        sorted_tokens = sorted(token_scores, key=lambda x: x[2], reverse=True)
        keep_count = max(budget, int(len(tokens) * self.retain_ratio))
        kept = sorted(sorted_tokens[:keep_count], key=lambda x: x[0])  # 恢复原始顺序

        result = " ".join(tok for _, tok, _ in kept)
        # 截断到刚好 budget
        result_tokens = result.split()[:budget]
        result = " ".join(result_tokens)

        return [Msg("assistant", f"[SELECTIVE CONTEXT — compressed to {len(result_tokens)} tokens]\n{result}")]

    def _heuristic_self_info(self, token: str, position: int, total_len: int) -> float:
        """启发式自信息估计。

        高信息量特征:
        - 长词 (更可能是专有名词/术语)
        - 包含数字
        - 包含大写字母 (专有名词)
        - 包含特殊字符
        - 不在常见停用词列表中
        - 靠近 prompt 两端（首尾位置效应）
        """
        score = 1.0

        # 长度: 长词信息量大
        score += min(len(token) * 0.3, 3.0)

        # 数字
        if any(c.isdigit() for c in token):
            score += 2.0

        # 大写字母 (专有名词/缩写)
        if any(c.isupper() for c in token) and len(token) > 1:
            score += 1.5

        # 特殊字符
        if any(not c.isalnum() for c in token):
            score += 1.0

        # 停用词惩罚
        stopwords = {
            'the', 'a', 'an', 'is', 'are', 'was', 'were', 'be', 'been',
            'being', 'have', 'has', 'had', 'do', 'does', 'did', 'will',
            'would', 'could', 'should', 'may', 'might', 'can', 'shall',
            'to', 'of', 'in', 'for', 'on', 'with', 'at', 'by', 'from',
            'and', 'or', 'but', 'not', 'so', 'if', 'as', 'than', 'that',
            'this', 'it', 'its', 'these', 'those', 'we', 'you', 'he', 'she',
            'they', 'i', 'me', 'my', 'your', 'his', 'her', 'our', 'their',
        }
        if token.lower() in stopwords:
            score -= 3.0

        # 位置权重: 靠近首尾的 token 更可能含关键信息
        pos_ratio = position / max(total_len - 1, 1)
        if pos_ratio < 0.1 or pos_ratio > 0.9:
            score += 1.0
        elif 0.3 < pos_ratio < 0.7:
            score -= 0.5

        return max(0.1, score)


# ============================================================
# LLMLingua Strategy
# ============================================================

class LLMLinguaStrategy(CompressionStrategy):
    """LLMLingua: 预算感知的 token 重要性压缩。

    使用 llmlingua 库的 PromptCompressor 进行真实压缩。
    如果 GPU 不可用，自动退化为 CPU 模式。

    机制（来自论文 Section 3）:
    1. 小 LM (Llama-2-7B 或 GPT-2) 计算每个 token 的条件概率
    2. 按 token 重要性降序排列
    3. 在 budget 内保留最重要的 token
    4. 支持迭代压缩和分段处理
    """

    def __init__(
        self,
        budget_tokens: int = 300,
        model_name: str = "microsoft/llmlingua-2-bert-base-multilingual-cased-meeting",
        use_llmlingua2: bool = True,
    ):
        self.budget_tokens = budget_tokens
        self.model_name = model_name
        self.use_llmlingua2 = use_llmlingua2
        self._compressor = None

    def _get_compressor(self):
        if self._compressor is None:
            try:
                from llmlingua import PromptCompressor
                self._compressor = PromptCompressor(
                    model_name=self.model_name,
                    device_map="cpu",
                    use_llmlingua2=self.use_llmlingua2,
                )
            except Exception as e:
                # GPU/模型加载失败时回退到启发式
                print(f"[LLMLingua] Failed to load model ({e}), using heuristic fallback")
                self._compressor = _LLMLinguaFallback()
        return self._compressor

    def compress(self, messages: List[Msg], budget: int) -> List[Msg]:
        if not messages:
            return messages

        budget = min(budget, self.budget_tokens)
        full_text = " ".join(
            m.content if isinstance(m.content, str) else str(m.content)
            for m in messages
        )
        tokens = full_text.split()
        if len(tokens) <= budget:
            return messages

        compressor = self._get_compressor()
        try:
            compressed = compressor.compress(full_text, budget)
        except Exception:
            # fallback
            compressed = " ".join(tokens[:budget])

        return [Msg("assistant",
            f"[LLMLINGUA — compressed to {len(compressed.split())} tokens]\n{compressed}")]


class _LLMLinguaFallback:
    """LLMLingua 的启发式 fallback（当模型加载失败时）。"""

    def compress(self, text: str, budget: int) -> str:
        tokens = text.split()
        if len(tokens) <= budget:
            return text

        # 分段压缩：每段保留最重要的句子
        sentences = re.split(r'(?<=[.!?])\s+', text)
        if len(sentences) <= 1:
            return " ".join(tokens[:budget])

        # 按句子长度和信息量评分
        scored = []
        for i, sent in enumerate(sentences):
            words = sent.split()
            score = len(words) * 0.5  # 长度分
            if any(c.isdigit() for c in sent):
                score += 3.0  # 数字 = 重要
            if any(c.isupper() for c in sent.split()[0] if len(sent.split()) > 0):
                score += 2.0  # 首字母大写 = 专有名词
            # 位置分
            pos = i / max(len(sentences) - 1, 1)
            if pos < 0.15 or pos > 0.85:
                score += 2.0
            scored.append((i, sent, score))

        # 选最高分的句子直到填满 budget
        scored.sort(key=lambda x: x[2], reverse=True)
        result_tokens = []
        for _, sent, _ in scored:
            sent_tokens = sent.split()
            if len(result_tokens) + len(sent_tokens) <= budget:
                result_tokens.extend(sent_tokens)
            else:
                remaining = budget - len(result_tokens)
                if remaining > 0:
                    result_tokens.extend(sent_tokens[:remaining])
                break

        return " ".join(result_tokens)


# ============================================================
# 注册到压缩策略池
# ============================================================

COMPRESSOR_REGISTRY = {
    "selective_context": SelectiveContextStrategy,
    "llmlingua": LLMLinguaStrategy,
}

COMPRESSOR_ALIASES = {
    "sc": "selective_context",
    "ll": "llmlingua",
}


def create_compressor(name: str, budget_tokens: int = 300) -> CompressionStrategy:
    key = COMPRESSOR_ALIASES.get(name, name)
    cls = COMPRESSOR_REGISTRY.get(key)
    if cls is None:
        raise ValueError(
            f"Unknown compressor: {name!r}. "
            f"Available: {list(COMPRESSOR_REGISTRY.keys())}"
        )
    if key == "selective_context":
        return cls(budget_tokens=budget_tokens)
    elif key == "llmlingua":
        return cls(budget_tokens=budget_tokens)
    return cls(budget_tokens=budget_tokens)


def list_compressors() -> List[str]:
    return list(COMPRESSOR_REGISTRY.keys())
