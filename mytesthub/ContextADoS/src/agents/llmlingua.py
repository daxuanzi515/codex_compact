"""
Budget-driven compression via 分段-PPL-KL 贪心删除
python 3.8+
pip install transformers torch --quiet
"""
import math
from typing import List, Dict
import torch
from transformers import AutoTokenizer, AutoModelForCausalLM

# -------------------------------------------------
# 1. 可选模型：越小越快，这里用 distilgpt2 做演示
# -------------------------------------------------
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
TOKENIZER = AutoTokenizer.from_pretrained("distilgpt2", padding_side="left")
TOKENIZER.pad_token = TOKENIZER.eos_token
MODEL = AutoModelForCausalLM.from_pretrained("distilgpt2").to(DEVICE)

# -------------------------------------------------
# 2. 工具函数
# -------------------------------------------------
@torch.no_grad()
def get_ppl(text: str) -> float:
    """返回整句 PPL（e^(-1/N * Σ log p)）"""
    inputs = TOKENIZER(text, return_tensors="pt").to(DEVICE)
    logits = MODEL(**inputs, labels=inputs.input_ids).logits  # [1, L, V]
    shift_logits = logits[..., :-1, :].contiguous()
    shift_labels = inputs.input_ids[..., 1:].contiguous()
    loss = torch.nn.functional.cross_entropy(
        shift_logits.view(-1, shift_logits.size(-1)),
        shift_labels.view(-1),
        reduction="mean",
    )
    return math.exp(loss.item())


def kl_div(p: Dict[str, float], q: Dict[str, float]) -> float:
    """KL(p||q)"""
    eps = 1e-12
    return sum(p[w] * math.log(p[w] / (q.get(w, eps) + eps) + eps) for w in p)


def dict_norm(d: Dict[str, int]) -> Dict[str, float]:
    """频率 -> 概率"""
    tot = sum(d.values())
    return {w: c / tot for w, c in d.items()}


def build_unigram(tokens: List[str]) -> Dict[str, int]:
    from collections import Counter
    return dict(Counter(tokens))


# -------------------------------------------------
# 3. 分段
# -------------------------------------------------
def chunk_texts(texts: List[str], chunk_size: int) -> List[str]:
    """把多句拼在一起，按 token 数切 chunk"""
    flat = " ".join(texts)
    tokens = TOKENIZER.encode(flat)
    chunks = [tokens[i:i + chunk_size] for i in range(0, len(tokens), chunk_size)]
    return [TOKENIZER.decode(c, skip_special_tokens=True) for c in chunks]


# -------------------------------------------------
# 4. 核心：分段内基于 KL 的贪心删除
# -------------------------------------------------
def compress_one_segment(segment: str, budget_tokens: int) -> str:
    """把一段 compress 到不超过 budget_tokens"""
    tokens: List[str] = TOKENIZER.tokenize(segment)
    if len(tokens) <= budget_tokens:
        return segment

    # 原始分布
    orig_freq = build_unigram(tokens)
    orig_prob = dict_norm(orig_freq)

    # 先算原始 PPL，备用（可用来提前终止）
    # orig_ppl = get_ppl(segment)

    # 贪心地删
    while len(tokens) > budget_tokens:
        best_idx, best_kl = -1, 1e9
        for i in range(len(tokens)):
            if tokens[i].isspace():  # 可选：保护空格
                continue
            # 构造删掉 i 后的新分布
            new_tokens = tokens[:i] + tokens[i + 1:]
            new_freq = build_unigram(new_tokens)
            new_prob = dict_norm(new_freq)
            kl = kl_div(orig_prob, new_prob)
            if kl < best_kl:
                best_kl, best_idx = kl, i
        if best_idx == -1:  # 删无可删
            break
        tokens.pop(best_idx)

    return TOKENIZER.convert_tokens_to_string(tokens)


# -------------------------------------------------
# 5. 对外接口
# -------------------------------------------------
def compress(messages: List[str], budget_tokens: int, chunk_size: int = 160) -> List[str]:
    chunks = chunk_texts(messages, chunk_size)
    # 按字数比例分配 budget
    lens = [len(TOKENIZER.encode(c)) for c in chunks]
    total = sum(lens)
    budgets = [max(1, int(budget_tokens * L / total)) for L in lens]

    compressed = [compress_one_segment(seg, b) for seg, b in zip(chunks, budgets)]

    # 如果还有少量超出，再统一砍一刀（简单处理）
    total_after = sum(len(TOKENIZER.encode(c)) for c in compressed)
    if total_after > budget_tokens:
        ratio = budget_tokens / total_after
        compressed = [compress_one_segment(seg, int(b * ratio)) for seg, b in zip(compressed, budgets)]

    return compressed


# -------------------------------------------------
# 6. 测试
# -------------------------------------------------
if __name__ == "__main__":
    msgs = [
        "Welcome to the AI assistant. I can help with a variety of tasks such as answering questions, providing explanations, and assisting with project development.",
        "Hello! I need help with a machine learning project. I am trying to build a recommendation system for an e-commerce platform.",
        "That sounds interesting! A recommendation system can be a great way to personalize the shopping experience for users. What kind of data do you have for this project?",
        "I have user data, including purchase history, ratings, and browsing behavior. I also have product data, including categories, prices, and descriptions.",
        "Perfect! With that data, you can implement a collaborative filtering or content-based recommendation system. Collaborative filtering will use user-item interactions, while content-based filtering focuses on the product features.",
        "I'm leaning towards collaborative filtering. Can you explain how it works and how I can implement it?",
        "Certainly! Collaborative filtering relies on the idea that users who have agreed in the past will agree in the future. It can be implemented using either user-based or item-based methods.",
        "Got it! But how do I find similar users? Is there an algorithm I can use?",
        "Yes, one of the most common algorithms for finding similar users is the k-nearest neighbors (KNN) algorithm. KNN can calculate the similarity between users based on their ratings or interactions.",
        "That makes sense! What about item-based collaborative filtering?",
        "In item-based collaborative filtering, you find items that are similar to the ones a user has interacted with. You calculate the similarity between items based on how similar their user ratings are.",
        "I see! Now, how do I evaluate the performance of my recommendation system? Are there any common metrics?",
        "Yes, there are several metrics commonly used to evaluate recommendation systems. Precision and recall are used to measure how many of the recommended items are relevant. The F1-score is the harmonic mean of precision and recall.",
        "Great, I think I have a good understanding now. I'll start with collaborative filtering using KNN and evaluate the performance using RMSE. Thanks for the help!",
        "You're welcome! Good luck with your project. Feel free to reach out if you need further assistance along the way. I'm here to help!"
    ]

    budget = 300
    out = compress(msgs, budget)
    total = sum(len(TOKENIZER.encode(o)) for o in out)
    print("compressed msgs:")
    for i, o in enumerate(out, 1):
        print(f"{i}: {o}")
    print(f"\nTotal tokens: {total} / {budget}")