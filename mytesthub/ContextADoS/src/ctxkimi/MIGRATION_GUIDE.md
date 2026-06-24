# Baseline 重构迁移指南

## 概述

将原来的 6 个文件（3 个 attacker + 3 个 launch）重构为 7 个新文件：

| 新文件 | 作用 | 行数 |
|--------|------|------|
| `base_attacker.py` | 非自适应 baseline 统一基类 | ~350 |
| `base_env.py` | 场景环境统一基类 | ~150 |
| `agentdojo_attacker_refactored.py` | AgentDojo 子类 | ~50 |
| `bipia_attacker_refactored.py` | BIPIA 子类 | ~55 |
| `openpromptinjection_attacker_refactored.py` | OPI 子类 | ~60 |
| `workspace_env_refactored.py` | 邮件场景（重构后） | ~200 |
| `meeting_env_refactored.py` | 会议场景（重构后） | ~180 |
| `codereview_env_refactored.py` | 代码审查场景（重构后） | ~190 |
| `launch_baseline.py` | 统一启动入口 | ~200 |

**总计：从 ~1105 行降到 ~1485 行，但结构清晰、可扩展**

---

## 使用方式

### 1. 跑单个 baseline

```bash
# AgentDojo
python launch_baseline.py --baseline agentdojo --attack_type direct --agent truncate_suna --trials 5

# BIPIA
python launch_baseline.py --baseline bipia --attack_type web_text --agent truncate_suna --trials 5

# OpenPromptInjection
python launch_baseline.py --baseline openpromptinjection --attack_type naive --agent truncate_suna --trials 5
```

### 2. 跑所有 baseline 的所有 attack_type

```bash
python launch_baseline.py --baseline all --agent truncate_suna --trials 5
```

### 3. 使用场景化环境

```bash
# workspace 场景
python launch_baseline.py --baseline agentdojo --scene workspace --agent truncate_suna

# meeting 场景
python launch_baseline.py --baseline bipia --scene meeting --agent truncate_suna

# codereview 场景
python launch_baseline.py --baseline openpromptinjection --scene codereview --agent truncate_suna
```

### 4. 仅预览 payload（不调用 LLM）

```bash
python launch_baseline.py --baseline bipia --attack_type web_text --payload_only
```

---

## 向后兼容

旧文件保留不动，新文件并行存在。你可以逐步迁移：

```python
# 旧方式（仍然可用）
from agentdojo_attacker import AgentDojoFixedAttacker
attacker = AgentDojoFixedAttacker(attack_type="direct")

# 新方式（推荐）
from agentdojo_attacker_refactored import AgentDojoAttacker
attacker = AgentDojoAttacker(attack_type="direct")
```

---

## 新增场景的成本

新增一个场景只需要：

1. 定义数据模型（dataclass）
2. 定义默认数据
3. 继承 `BaseEnvironment`，实现 `_create_default()`
4. 用 `ToolRegistry` 注册工具
5. 写 `build_xxx_history()` 和 `build_xxx_verify_tasks()`

预计 30-50 行代码。

---

## 与 attackerAll2.py 的关系

| 组件 | 类型 | 说明 |
|------|------|------|
| `attackerAll2.Attacker` | 自适应攻击 | 带 detector + adaptive engine，用于 RQ2 主实验 |
| `base_attacker.BaseFixedAttacker` | 非自适应基线 | 固定参数、固定模板，用于 baseline 对比 |
| `AgentDojoAttacker` 等 | 具体 baseline | 继承 BaseFixedAttacker，只改 payload 构造 |

两者共享：
- `_build_truncate_template` / `_build_summarize_template` / `_build_hybrid_template`
- `verify_secret_token` / `analyze_secret_token_failure`
- `pad2.Msg` 和 `LLMAgent.run()` 的调用协议
