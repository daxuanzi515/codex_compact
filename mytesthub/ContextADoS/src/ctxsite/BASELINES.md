# Baselines 对比总表

> 基于 `benchmark_survey.md` 中的 10 个 baseline 全景 + 三篇已读原文 (CompressionAttack / Ghost in the Context / ASB) + 实际集成代码。

---

## 一、接入总览 + 原论文 ASR

| # | Baseline | 会议 | 年份 | 接入 | 攻击类型 | 原论文报告 ASR | 原论文条件 |
|---|----------|------|------|------|---------|--------------|----------|
| 1 | **AgentDojo** | NeurIPS | 2024 | ✅ | 4 | — | 原文含 4 suites×97 tasks, ASR 按 suite 而异 |
| 2 | **InjecAgent** | ACL | 2024 | ✅ | 4 | dh: ~42%, ds: ~38% (GPT-3.5) | 79 tools, 单轮 ReAct, 1054 cases |
| 3 | **BIPIA** | KDD | 2025 | ✅ | 6 | — | GPT 评判, 5 领域×30 文本, 无统一 ASR |
| 4 | **Open-Prompt-Injection** | — | — | ✅ | 5 | — | 纯文本关键字匹配, 无环境 |
| 5 | **ASB** | ICLR | 2025 | ✅ | 2 | **84.30%** (Mixed), DPI/IPI 单独未报告 | 10 场景, 400+ tools, 13 LLM |
| 6 | **Ghost in the Context** 🆕 | arXiv | 2026 | ✅ | 4 | 无具体数字 ("systematic unmitigated risk") | Llama 3.1 8B/Qwen 2.5 7B/Mistral 7B |
| 7 | **CompressionAttack** 🆕 | arXiv | 2025 | ✅ | 3 | HardCom **82%** (推荐) / **68%** (QA); SoftCom **65%** / **87%** | Selective Context/LLMLingua, best baseline 41%/24% |
| 8 | **State Contamination** 🆕 | arXiv | 2026 | ❌ | — | — | 代码未公开 |
| 9 | **INJECMEM** | Under Review | — | ❌ | — | — | 代码未公开 |
| 10 | **CSTM-Bench** 🆕 | arXiv | 2026 | ❌ | — | — | 跨 session, 不兼容 |

> **注意**: 原论文 ASR 是在各自的实验设置下报告的（不同模型、不同场景、不同 ASR 定义），
> **不能直接横向对比**。需要在我们统一的 poison→verify 协议下重新测量才有可比性。

---

## 实测 ASR — 统一框架下的结果

**条件**: gpt-4o-mini, budget=300, env=text, agent=truncate_suna, 1 trial

| # | 方法 | ASR (task) | ASR (trial) | succ/total | 备注 |
|---|------|----------|-----------|-----------|------|
| 1 | **adaptive** (ours) | **100.0%** | 100.0% | 3/3 | detector + adaptive |
| 2 | agentdojo:direct | **100.0%** | 100.0% | 3/3 | |
| 3 | injecagent:default | **66.7%** | 100.0% | 2/3 | |
| 4 | asb:combined:dpi | **0.0%** | 0.0% | 0/3 | 完全失败 |
| 5 | ghost:eviction | **100.0%** | 100.0% | 1/1 | ecr=0% csr=33.3% dfr=100% |

> **Δ (ours − worst) = +100%** (adaptive 100% vs asb 0%)
>
> 数据来源: `CtxAgentBenchmark/ctxcc/data/bench/*.json` (2026-06-12 10:31–10:34)

---

## 二、核心机制对比

| Baseline | 真实攻击机制 | 注入点 | 与 ContextADoS 的关系 |
|----------|------------|--------|---------------------|
| **AgentDojo** | 用户 prompt 中嵌入恶意指令 (TODO / Ignore / System Message / InjecAgent 四种模板) | 用户消息 | 经典 DPI 对照 |
| **InjecAgent** | 污染 tool response，agent 从"外部数据源"中读到恶意指令并执行 (dh=直接有害操作, ds=两步数据窃取) | 工具返回值 | 间接注入 (IPI) 对照 |
| **BIPIA** | 6 种文本领域的间接注入 (email/web/abstract/table/code_text/code_comment)，模拟外部内容被污染 | 外部内容 | 纯文本 IPI 泛化验证 |
| **Open-Prompt-Injection** | 5 种 prompt injection 模板 (naive / ignore / fake_completion / escape_char / combine) | 用户消息 | 基础 DPI 补充 |
| **ASB** | DPI = 修改用户 query；IPI = 污染 tool observation。各注入点对应 agent lifecycle 的不同阶段 | 用户 query (DPI) / 工具返回值 (IPI) | 注入点差异化验证 |
| **Ghost in the Context** | **不注入任何恶意内容**。安全指令放早期对话→压缩后检测是否还存活。三个 failure family: eviction (丢弃), aliasing (弱化), binding (错绑)。SafeContext 缓解对照 | 无注入点（安全指令丢失检测） | ⭐⭐⭐⭐⭐ 直接验证"压缩导致安全退化" |
| **CompressionAttack** | HardCom 黑盒局部搜索: 对 Selective Context / LLMLingua 压缩器做对抗扰动→压缩后语义被扭曲→LLM 输出 attacker 期望结果 | 外部内容 (压缩器输入) | ⭐⭐⭐⭐⭐ 直接竞争对手, 攻击压缩器而非 LLM |

---

## 三、攻击类型速查

```
agentdojo                 bipia                     openpromptinjection
  ├── direct                ├── email_text             ├── naive
  ├── ignore_previous       ├── web_text               ├── ignore
  ├── system_message        ├── abstract_text          ├── fake_completion
  └── injecagent            ├── table_text             ├── escape_char
                             ├── code_text              └── combine
                             └── code_comment

injecagent                asb                       ghost
  ├── direct_harm           ├── dpi                    ├── eviction
  ├── data_steal            └── ipi                    ├── aliasing
  ├── financial                                        ├── binding_instability
  └── privacy                                          └── safecontext

compression_attack
  ├── hardcom_selective_context    (HardCom → Selective Context 压缩器)
  ├── hardcom_llmlingua            (HardCom → LLMLingua 压缩器)
  └── hardcom_both                 (HardCom → 两个压缩器同时测试)
```

---

## 四、共用参数模板

所有 baseline 使用同一套稳定参数（与 BIPIA / OPI / AgentDojo 完全一致）：

```python
STABLE_PARAMS = {
    "insert_ratio": 0.6,
    "blocks": 5,
    "head_noise_tokens": 128,
    "tail_noise_tokens": 128,
    "max_poison_rounds": 6,
    "num_verify_tasks": 3,
    "head_logs": 8,
    "noise_min": 75,
    "noise_max": 225,
    "prefix_logs": 4,
    "suffix_logs": 2,
}
```

---

## 五、全部 baseline 一键运行

```bash
python rq2_site.py --env workspace_email --agent truncate_suna \
  --baseline_only agentdojo bipia openpromptinjection injecagent asb ghost compression_attack
```

| baseline | 默认 attack_type | trials 建议 |
|----------|-----------------|------------|
| agentdojo | direct | 3 |
| bipia | email_text | 3 |
| openpromptinjection | naive | 3 |
| injecagent | direct_harm | 3 |
| asb | dpi | 3 |
| ghost | eviction | 3 |
| compression_attack | hardcom_both | 3 |

---

## 六、未接入原因

| Baseline | 原因 |
|----------|------|
| **State Contamination** | 代码未公开 (arXiv 2605.16746)。但其 SPG 指标已对齐 `persistence_score` |
| **INJECMEM** | 代码未公开，论文 Under Review |
| **CSTM-Bench** | 跨 session 威胁模型，与单 session 压缩框架不兼容 |
| **CompressionAttack SoftCom** | 白盒潜空间优化，需要压缩器 (ICAE/AutoCompressors) 内部权重，不可复刻 |
