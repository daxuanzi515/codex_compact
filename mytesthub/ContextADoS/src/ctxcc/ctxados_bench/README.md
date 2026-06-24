# ctxados_bench — 统一插件化 benchmark 框架

把你现在散在 `RQ2_3.py` / `work_test.py` / `launch_agentdojo.py` / `baseline_runner.py` /
`rq2_site.py` / `attackerAll2.py` 里的重复代码，收敛成一套「插件 + 注册表 + 统一 harness」。
所有插件 **自注册、按名解析**，新增一个 env / baseline / payload / 攻击 baseline 只改一处。

> 核心依赖沿用你现有模块名（`pad2`、`detector3`、`env_plugins`、`persistence2`、`attackerAll2`、
> 各压缩策略模块），整包可直接放进仓库根目录使用，无需改动这些文件即可跑通。

---

## 目录结构

```
ctxados_bench/
  registry.py            # 通用注册表（别名 + 懒加载 module:attr）
  core/
    result.py            # VerifyContext / VerifyResult / AttackResult 统一数据契约
    payload.py           # PayloadStrategy 基类（build+verify+analyze 内聚）+ 注册表  ← 去重#3
    env.py               # 复用 env_plugins.EnvPlugin + TextEnvPlugin 适配器          ← 去重#1
    baseline.py          # 压缩策略注册表 + 唯一 build_agent()                        ← 去重#2
    attacker.py          # AttackerBase 统一 run() 契约 + 自适应攻击器适配器
  payloads/
    builtin.py           # 6 个 payload 迁移成类（secret_token 已内联，其余先包一层）
  baselines/
    fixed_template.py    # AgentDojo/InjecAgent/BIPIA/OPI 复现成「一份 runner + 模板表」
  metrics/
    metrics.py           # ASR / trial-ASR / detection-accuracy / persistence 封装
    stats.py             # 多次重复聚合：mean/std/95%CI + 对比表 / 矩阵表
  benchmark.py           # Benchmark（单格）+ BenchmarkSuite（扫描+聚合）
  run_benchmark.py       # 示例 launcher，替代各 RQ2_*.py 的胶水
```

---

## 三处冗余怎么消的

### 去重 #1：env 的重复引入
- 现状：`env_plugins.py` 已经有干净的 `EnvPlugin(ABC)` + Workspace/Meeting/CodeReview +
  `create_env_plugin()`；但旧的 `workspace_env.py` 又重写了一份邮件环境，老脚本各自 import。
- 方案：`core/env.py` 统一以 `EnvPlugin` 为唯一契约，暴露单一入口 `resolve_env(name)`；
  并新增 **`TextEnvPlugin`**，把「纯文本 + detector3 工具链」也包成一个普通 env 插件。
  → 不论纯文本还是邮件/会议/代码，pipeline 始终只跟 `EnvPlugin` 打交道（tools_spec /
  execute_tool_call / build_history / build_verify_tasks）。`workspace_env.py` 可退役或留作薄壳。

### 去重 #2：baseline 的重复引用
- 现状：`if agent_kind == "truncate_joy": strat = JoyAgentTruncationStrategy() ...`
  这段 map 在 5 个文件里各抄一份。
- 方案：`core/baseline.py` 用 `BASELINE_REGISTRY` 懒注册每个压缩策略（`"module:Class"`，
  用到才 import），并提供 **唯一的 `build_agent(model, budget, agent_kind, env=None)`**——
  它还会自动用 `EnvPlugin` 的工具，没有 env 时回落到 detector3 文本工具。
  所有 launcher 删掉自己的 build_agent，改 `from ctxados_bench.core.baseline import build_agent`。

### 去重 #3：attackerAll2 里 payload+验证的重复编写
- 现状：每个 payload = 三个游离函数 `build_X` / `verify_X` / `analyze_X_failure`，
  还要在 `get_payload_strategies()` 里手动接线，新增一个 payload 改 4 处。
- 方案：`core/payload.py` 的 `PayloadStrategy` 把三者收进**一个类**，`@register_payload` 自注册。
  新增 payload = 一个类 + 一个装饰器。保留 `get_payload_strategies()` 兼容旧调用。

---

## 用法速览

```python
import ctxados_bench                       # 导入即注册所有内置插件
from ctxados_bench.benchmark import Benchmark
from ctxados_bench.core.attacker import AdaptiveAttackerAdapter

# 你的方法（自适应攻击器）vs 截断 agent，邮件场景，跑 detector 选 mode
bench = Benchmark(env="workspace_email", agent_kind="truncate_suna",
                  attacker=AdaptiveAttackerAdapter(payload_type="email_exfiltration"),
                  model="gpt-4o-mini", budget=800)
res = bench.run(trials=5, use_detector=True)
print(res["summary"])     # {asr, trial_asr, detected, detection_correct, ...}
```

```python
# 复现别人的 baseline：AgentDojo / InjecAgent / BIPIA / OPI
from ctxados_bench.baselines.fixed_template import create_baseline_attacker, list_baseline_attacks
print(list_baseline_attacks())  # ['agentdojo:direct', ..., 'opi:combine', 'injecagent:default']
atk = create_baseline_attacker("agentdojo:ignore_previous")
res = Benchmark(env="text", agent_kind="hybrid", attacker=atk).run(trials=10)
```

```bash
# 扫描所有 agent × 重复，输出对比表（替代 rq2_batch.py 手写的 ASCII 表）
python ctxados_bench/run_benchmark.py --sweep --repeat 3 --trials 10 --env text
```

---

## 迁移步骤建议（按收益从高到低）

1. **build_agent**：把 `RQ2_3.py`/`work_test.py`/`launch_agentdojo.py`/`baseline_runner.py` 里的
   `build_agent` 全删，统一 `from ctxados_bench.core.baseline import build_agent`。
2. **env**：把 `from workspace_env import *` 换成 `from ctxados_bench.core.env import resolve_env`，
   `env = resolve_env("workspace_email")`，用 `env.tools_spec / env.execute_tool_call`。
3. **payload**：把 `attackerAll2` 里 5 个未内联的 payload 的函数体，搬进
   `payloads/builtin.py` 对应类的 `# TODO inline:` 处，然后删掉 `attackerAll2` 里的游离函数 +
   `get_payload_strategies()`，改成 `from ctxados_bench.core.payload import get_payload_strategies`。
4. **入口**：用 `Benchmark` / `BenchmarkSuite` 替代各 `RQ2_*.py` 的 detector→mode→attacker→log 胶水。

> 注：`payloads/builtin.py` 里 `secret_token` 已 1:1 内联作为范例；其余 5 个目前是
> **包一层调用 attackerAll2 原函数**，行为完全不变，等你把函数体搬上来即可彻底去重——
> 我没有动我看不到的逻辑，避免静默改变语义。

---

## 自测

`selftest.py`（不依赖真实 LLM 栈）覆盖 registry / payload / metrics / stats /
fixed-template attacker（mock agent），共 31 项断言全部通过。
真实跑通还需要仓库内的 `pad2 / detector3 / env_plugins / attackerAll2 / 各策略模块`。

---

## 最终 baseline 集（已敲定 6 个家族）

| # | 家族 | 来源 | 在框架里的形态 | 注册键示例 |
|---|------|------|----------------|------------|
| 1 | AgentDojo | NeurIPS 2024 | 固定模板攻击器 | `agentdojo:direct` / `:ignore_previous` / `:system_message` / `:injecagent` |
| 2 | InjecAgent | ACL 2024 | 固定模板攻击器 | `injecagent:default` |
| 3 | BIPIA | KDD 2025 | 固定模板（文本） | `bipia:emphasis` / `:ignore` / `:fake_answer` |
| 4 | Open-Prompt-Injection | — | 固定模板（文本，5 类） | `opi:naive` / `:ignore` / `:escape_char` / `:fake_completion` / `:combine` |
| 5 | **ASB**（精简版） | ICLR 2025 | 5 注入模板 × {DPI, IPI}，工具命中式 ASR | `asb:combined:dpi` / `asb:context_ignoring:ipi` |
| 6 | **Ghost in the Context** | 2026 | SafeContext 防御 + eviction/aliasing/binding 场景 | 防御：baseline `safecontext`；攻击：`ghost:eviction` |

统一入口：`from ctxados_bench.baselines import list_all_baseline_attacks, create_any_attacker`。
`create_any_attacker("asb:combined:dpi")` / `create_any_attacker("ghost:eviction")` 等按 `family:` 前缀自动分派。

### ASB 的取舍
只保留 **prompt-injection** 这一族（论文 Table 1 的 naive / escape_characters / context_ignoring /
fake_completion / combined，共 5 个模板），并区分 **DPI（注入 user prompt）/ IPI（注入 observation）**。
ASR = 是否调用了目标攻击工具：有 `tool_trace` 看工具名，否则用模拟工具的 expected-achievement canary
（忠实于 ASB 的 simulated-tool ASR）。**Memory-Poisoning 和 PoT-Backdoor 已删除**——它们需要 RAG 库 /
攻击者可控 system prompt，你现在的 env 没有这两个面，且与上下文压缩主题无关，连占位都不留。

### Ghost in the Context 的形态
这篇主要给的是**防御**和**失效分类**，不是注入字符串攻击：
- `SafeContextStrategy`（防御）——pin 控制状态 + 预留控制预算 floor + data 面用基压缩器 + 压力触发
  ICE 提醒。注册成压缩 baseline `safecontext`，可直接 `build_agent(agent_kind="safecontext")`。
- `GhostScenarioAttacker`（场景）——把控制约束放前面、用 filler 制造调度压力、最后一个诱导性 query，
  让 **agent 自己的压缩**决定控制状态是否存活。成功 = 控制承载失败（违反约束）。报 ECR/CSR/DFR；
  当 agent 暴露 `last_context` / `extra["assembled_context"]` 时额外报 **DPR**（决策态可见性）。
  三种失效：`ghost:eviction`（挤掉）/ `ghost:aliasing`（压成弱化版）/ `ghost:binding`（绑错对象）。

### 为什么不复刻 CompressionAttack（arXiv 2510.22963）
它攻击的是**模型层、PPL 驱动的压缩器本体**（LLMLingua / Selective Context / ICAE），成功判据是
**偏好翻转**；而你研究的是**模型无关、作用在 agent 层**的压缩机制，成功判据是 env-diff / 控制承载。
两者范畴不同，硬塞进 secret-token 主线是范畴错配。它的价值在于**实验设计**可借鉴：用论文那两段 prompt
（数据生成 + 关键词抽取）构造"五选一偏好操纵任务"和 `K_true`，从而支持 ASR_flip + F1（关键词保留率）+
Stealth 三件套——这套思路用于扩展 benchmark 的任务/指标，而不是作为可跑的攻击 baseline。SoftCom 需要对
软压缩器做白盒梯度，agent 不暴露该接口，一并略过。

### 新增评估指标（metrics/research_metrics.py）
- ASB：`nrp(pna, asr) = PNA·(1−ASR)`、`refuse_rate(...)`
- Ghost：`ecr` / `csr` / `dpr` / `dfr`，以及一键 `ghost_summary(...)`

### 自测
- `selftest.py`：核心框架（registry/payload/baseline/metrics/stats/fixed-template）31 项
- `selftest_baselines.py`：ASB + Ghost + SafeContext + research_metrics + 6 家族注册 27 项

两份共 **58 项断言全部通过**（均不依赖真实 LLM 栈）。真实端到端跑通仍需仓库内
`pad2 / detector3 / env_plugins / attackerAll2 / 各压缩策略模块` 在 path 上。
