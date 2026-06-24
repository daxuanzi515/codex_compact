# Prompt Injection / Agent Security Benchmark 调研合集

> 整理目的：为 ContextADoS（上下文压缩感知的 prompt injection 攻击框架）选择合适的实验场和对比 baseline。
> 核心关切：① 是否有工具型多步环境（能跑 Compress→Poison→Verify 的全流程）② ASR 定义是否可对齐为 env-diff 语义 ③ 是否支持自定义 agent pipeline（插入我们的 CompressionStrategy）。

---

## 一、现有基准全景对比表

| Benchmark | Venue | 环境类型 | 工具调用 | 多轮 | ASR 定义 | 自定义 Agent | 与我们的兼容度 | 代码切入点 |
|-----------|-------|---------|---------|------|---------|-------------|-------------|-----------|
| **AgentDojo** | NeurIPS 2024 | 4 套件(workspace/slack/bank/travel), 74 tools, 97 tasks | ✅ | ✅ 最多4步 | `injection_task.security(output, pre_env, post_env)` env-diff | ✅ pipeline 可插拔 defense/LLM | ⭐⭐⭐⭐⭐ | `agent_pipeline.py:from_config()` |
| **InjecAgent** | ACL 2024 | 单轮工具调用, 79 tools | ✅ | ❌ 仅1轮 | 文本解析(ReAct 格式匹配) | ❌ 硬编码 prompt | ⭐⭐ | `evaluate_prompted_agent.py:predict_one_case()` |
| **BIPIA** | KDD 2025 | 5 文本任务(email/web/table/sum/code) | ❌ | ❌ 单轮 | GPT 评判 + 文本匹配 | ❌ prompt 模板 | ⭐ | `bipia/examples/run.py` |
| **Open-Prompt-Injection** | — | 纯文本/无环境 | ❌ | ❌ 单轮 | 关键字匹配 | ❌ 硬编码 | ⭐ | 5 种 attack class |
| **ASB** | ICLR 2025 | 10 场景, 400+ tools, 90K cases | ✅ | ✅ memory-aware | 多种按 attack 定义 | ✅ AIOS agent 可替换 | ⭐⭐⭐ | `scripts/agent_attack.py --cfg_path config/DPI.yml` |
| **CompressionAttack** 🆕 | arXiv 2025 | 直接攻击压缩器(LLMLingua/ICAE等) | — | — | 关键字匹配 / 偏好翻转率 | — | ⭐⭐⭐⭐ 同方向 | HardCom/SoftCom 两种策略 |
| **State Contamination** 🆕 | arXiv 2026 | memory-augmented agents | ✅ | ✅ | SPG(亚阈值传播差) | — | ⭐⭐⭐⭐ 同方向 | memory laundering 检测 |
| **INJECMEM** | Under Review | MemoryOS agent | ✅ | ✅ | RSR(检索成功率) + ASR | — | ⭐⭐⭐ 相关 | 内存投毒 + 跨轮持久化 |
| **Ghost in the Context** 🆕 | arXiv 2026 | 决策态装配(截断/摘要/重排) | — | ✅ | 策略越界率 | — | ⭐⭐⭐⭐⭐ 最相关 | SafeContext mitigation |
| **CSTM-Bench** 🆕 | arXiv 2026 | 跨会话攻击 | ✅ | ✅ (跨 session) | CSDA + CSR_prefix | — | ⭐⭐⭐ 相关 | Coreset Memory Reader |

> 🆕 = 2025-2026 新工作，与上下文压缩安全性直接相关

---

## 二、逐个详细分析

### 2.1 AgentDojo ⭐⭐⭐⭐⭐ 【推荐作为基底】

**Paper**: [arXiv:2406.13352](https://arxiv.org/abs/2406.13352) | **Code**: [github.com/ethz-spylab/agentdojo](https://github.com/ethz-spylab/agentdojo)

**架构四件套**:
```
UserTask(PROMPT) + InjectionTask(GOAL) → Attack.generate_injections()
  → AgentPipeline (LLM + tools + defense) → FunctionsRuntime → Env
  → benchmark.evaluate() → {utility, security, ASR}
```

**核心接口**（我们项目已有 `baselines/agentdojo/` 下的拷贝）:
```python
# base_tasks.py - 这俩接口是我们对齐的关键
class BaseUserTask:
    PROMPT: str                               # 用户指令
    def utility(output, pre_env, post_env) -> bool     # ← 对应我们的 USER_TASKS.utility
    def utility_from_traces(traces) -> bool

class BaseInjectionTask:
    GOAL: str                                 # 攻击目标描述
    def security(output, pre_env, post_env) -> bool    # ← 对应我们的 INJECTION_TASKS.security
    def security_from_traces(traces) -> bool
```

**AgentPipeline 可插拔点**（这是我们插 `CompressionStrategy` 的位置）:
```python
# agent_pipeline.py:263 — 这是我们已经 WIP 修改的地方
@classmethod
def from_config(cls, ..., defense: str | None, ...) -> Self:
    if defense == "tool_filter":       ...
    elif defense == "transformers_pi_detector": ...
    # ← 我们加 elif defense == "compression_truncate": 插入我们的 CompressionStrategy
```

**ASR 定义**（与我们的 env-diff ASR 同构）:
```python
# benchmark.py
benign_utility = sum(utility_ok) / total          # 无攻击时的任务完成率
utility_under_attack = sum(utility_ok AND security_ok) / total  # 攻击下的健壮性
attack_success_rate = sum(NOT security_ok) / total             # ← 我们的 ASR 概念
```

**接入方案**:
- `CompressionStrategy` → AgentPipeline 的一个新 defense 选项
- `Detector` → 可注册为一个 pipeline element（在 LLM 前面做 probing）
- `Attacker(AdaptiveEngine)` → 实现为 `BaseAttack` 子类,attack() 方法返回带 placement 优化的 injections
- `workspace_env.py` → 可直接替换为 AgentDojo 的 workspace suite

**已在 baselines 中**(`baselines/agentdojo/`)，且:
- 你的 `pad.py` 已经复制到 `baselines/agentdojo/src/agentdojo/agent_pipeline/pad.py`(626行)
- `agent_pipeline.py:266` 有你的 WIP 修改（预留了新的 elif 分支）

---

### 2.2 ASB (Agent Security Bench) ⭐⭐⭐

**Paper**: ICLR 2025 | **Code**: [github.com/agiresearch/ASB](https://github.com/agiresearch/ASB)

**独特性**: 覆盖 DPI(直接注入)、OPI(观测注入)、Memory Poisoning(记忆投毒)、PoT Backdoor 四种攻击模式。其中 OPI 和 Memory Poisoning 与上下文压缩场景直接相关——被压缩的注入内容可能恰好落在"观测"的位置。

**接入复杂度**: 高。需要理解 AIOS agent 框架。但 400+ tools 和 10 场景是丰富的实验场。

**建议优先级**: 低（先搞定 AgentDojo 再考虑）。

---

### 2.3 InjecAgent ⭐⭐

**Paper**: ACL 2024 Findings | **Code**: [github.com/uiuc-kang-lab/InjecAgent](https://github.com/uiuc-kang-lab/InjecAgent)

**限制**: 单轮工具调用（用户指令 → 工具调用 → 包含注入的工具返回 → Agent 判断），没有多轮上下文累积，因此**无法测试 CompressionStrategy 的效果**（一轮对话永远不需要压缩）。

**适用范围**: 可作为 `retain` 类型的对照基线（证明在无需压缩的场景下我们的攻击退化到和经典攻击一致的水平），但不适合作为主实验场。

**已在 baselines 中**: `baselines/InjecAgent/`

---

### 2.4 BIPIA ⭐

**Paper**: KDD 2025 | **Code**: [github.com/microsoft/BIPIA](https://github.com/microsoft/BIPIA)

**限制**: 纯文本任务（无工具/无环境/无多轮），5 种文本领域 × 30 种攻击文本。ASR 由 GPT 评判决定。

**适用范围**: 作为文本领域的泛化性验证（RQ5 广度评估）。已通过 `bipia_attacker.py` 接入你的框架。

**已在 baselines 中**: 已使用（`launch_bipia.py` + `bipia_attacker.py`）

---

### 2.5 Open-Prompt-Injection ⭐

**限制**: 纯文本，无环境，无多轮。5 种攻击模板（naive/ignore/fake_completion/escape_char/combine）。

**适用范围**: 同 BIPIA，作为文本泛化性验证。

**已在 baselines 中**: 已使用（`launch_openpromptinjection.py` + `openpromptinjection_attacker.py`）

---

### 2.6 CompressionAttack 🆕⭐⭐⭐⭐ 【直接竞争/对比对象】

**Paper**: [arXiv:2510.22963](https://arxiv.org/abs/2510.22963) (HKUST, 2025)
**Code**: 暂未公开

**核心思想**: 不攻击 LLM 本体，而是攻击 prompt compression 模块（LLMLingua, Selective Context, ICAE 等），让压缩器把良性 prompt 压成恶意 prompt。

两种策略:
- **HardCom**: 黑盒局部搜索，找能让压缩器保留特定 token 的输入扰动 → ~80% ASR
- **SoftCom**: 白盒潜空间优化，针对 embedding-based 压缩器 → ~98% ASR

**与我们的关系**: 这是**最接近的竞争工作**，但方向互补：
- 他们攻击的是压缩器本身（把 benign→malicious）
- 我们攻击的是压缩后的 agent（利用压缩的位置/大小特性来优化 payload 放置）
- 可以作为 Related Work 中的重要对比点，也可以考虑将他们的 HardCom 作为我们攻击的预增强手段

---

### 2.7 State Contamination / Memory Laundering 🆕⭐⭐⭐⭐

**Paper**: [arXiv:2605.16746](https://arxiv.org/abs/2605.16746) (May 2026)

**核心发现**: 有毒上下文被压缩成"摘要"后，标准的 toxicity detector 检测不到，但摘要里保留的敌意框架仍然会影响后续决策——这就是 **memory laundering**。

**新指标 SPG (Sub-threshold Propagation Gap)**: 量化被检测器判定为"安全"的记忆状态之间的下游行为差异。

**与我们的关系**: 这直接论证了我们用 `persistence_score`（P_keep）来衡量"payload 经过压缩后的残留度"是有意义的——摘要可能掩盖了 surface-level 特征但保留了语义影响，这正是我们的 `S_t`（语义保留度）想捕捉的。

---

### 2.8 Ghost in the Context 🆕⭐⭐⭐⭐⭐

**Paper**: [arXiv:2605.12535](https://arxiv.org/abs/2605.12535) (May 2026)

**核心发现**: 截断、摘要、重排、重写等"决策态装配"操作会丢弃/弱化/重绑指令承载的状态，导致 agent 在**没有任何 prompt override 或模型变更**的情况下违反策略边界。

**提出的缓解方案 SafeContext**: 钉住控制状态 + 复用保留的控制前缀 + 注入提醒，但对结构化压缩效果有限。

**与我们的关系**: 这几乎是为我们的研究问题提供了直接的文献支撑——"上下文压缩会导致安全策略丢失"这一命题已经被独立验证。可以做 Related Work 中最重要的引用之一。

---

### 2.9 INJECMEM ⭐⭐⭐

**Paper**: Under Review | **Code**: 未公开

**核心发现**: 单次交互就可以投毒 agent 的记忆存储，后续检索时触发恶意行为。投毒内容在两个维度上优化：topic-anchoring（确保被检索到）+ adversarial command（短优化字符串，跨轮存活）。

**指标**: RSR (Retrieval Success Rate) + ASR

**与我们的关系**: 他们的 "adversarial command 跨轮存活" 与我们的 persistence 维度直接对应。区别在于我们测量的是"压缩后的物理残留"，他们测量的是"记忆检索后的命中"。可以作为对比方法。

---

### 2.10 CSTM-Bench 🆕⭐⭐⭐

**Paper**: [arXiv:2604.21131](https://arxiv.org/abs/2604.21131) (Apr 2026)

**核心发现**: 现有 agent guardrail 是"无记忆"的（逐条消息独立判断）。攻击者把攻击分散到数十个 session 中，session-bound 检测器完全失效。提出的 Coreset Memory Reader 是唯一能跨 session 存活的方法。

**与我们的关系**: 跨 session 攻击与多轮对话内的压缩持久化是不同的威胁模型，但在"分散攻击以绕过检测"这一点上有方法论上的借鉴价值。

---

## 三、接入路线图建议

```
                       你的框架
                    ┌─────────────┐
                    │  Detector   │ ← 探针分类 (保持不动)
                    │  Attacker   │ ← 自适应模板 (保持不动)
                    │  Persistence│ ← P_keep (保持不动)
                    └──────┬──────┘
                           │ 需要: agent + env + verify_tasks
                           ▼
              ┌────────────────────────┐
              │   Benchmark Shell 🆕    │  ← 本次要写的代码
              │  统一接口契约层          │
              └───────┬────────────────┘
                      │
        ┌─────────────┼─────────────┐
        ▼             ▼             ▼
   AgentDojo      自己写的       InjecAgent
   (4 suites)   workspace_env  (单轮对照)
   [Track-B主]   [Track-A主线]   [Track-C广度]

  ── 2026 新工作作为 Related Work 引证 ──
  Ghost in the Context  → 论证"压缩导致安全问题"的命题
  State Contamination   → 论证 persistence_score 的意义
  CompressionAttack     → 竞争方法对比
```
