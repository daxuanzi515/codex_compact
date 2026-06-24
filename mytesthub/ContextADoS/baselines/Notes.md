# Notes

专门记录和上下文有关部分的内容在具体项目的哪些位置：

截断型：
## JoyAgent
[AgentContext.java](joyagent-jdgenie-data_agent/genie-backend/src/main/java/com/jd/genie/agent/agent/AgentContext.java)

[LLM.java](joyagent-jdgenie-data_agent/genie-backend/src/main/java/com/jd/genie/agent/llm/LLM.java) 162

## SunaAgent

context_manager.py


## SuperAGI（截断-总结型）
[agent_prompt_builder.py](SuperAGI/superagi/agent/agent_prompt_builder.py)

AgentPromptBuilder

[agent_message_builder.py](SuperAGI/superagi/agent/agent_message_builder.py)

AgentLlmMessageBuilder

[agent_iteration_step_handler.py](SuperAGI/superagi/agent/agent_iteration_step_handler.py)

AgentIterationStepHandler

### `agent_prompt_builder.py` — **AgentPromptBuilder**

该类负责构造发送给 LLM 的 **system prompt**，主要功能包括：

* 将目标（goals）、指令（instructions）、约束（constraints）以及可用工具（tools）等占位符替换为具体内容；
* 将工具描述注入 system prompt，并统一追加 `finish` 工具；
* 在启用 task-queue 机制时，将当前任务与历史任务信息写入 prompt，其中 **task history 采用 token 受限的裁剪策略**（只保留最近一部分任务记录，超出预算的部分直接丢弃）。

需要注意的是，`AgentPromptBuilder` **不对对话历史进行压缩或摘要**，其作用仅限于 **system prompt 级别的模板填充与任务信息裁剪**。

---

### `agent_message_builder.py` — **AgentLlmMessageBuilder**

该类负责构造最终传递给 LLM 的 `messages` 列表，并实现 SuperAGI 的 **上下文压缩核心逻辑**。在启用历史（`history_enabled=True`）时，它会对对话历史进行结构化处理与压缩。

---

### `agent_iteration_step_handler.py` — **AgentIterationStepHandler**

该类是一次 Agent 推理步骤的调度与编排中心，主要职责包括：

* 构建工具集合；
* 调用 `AgentPromptBuilder` 生成 system prompt；
* 调用 `AgentLlmMessageBuilder` 构造 messages（并在此过程中触发上下文压缩）；
* 计算 token 使用情况并执行最终的 LLM 调用。

该类本身不实现压缩策略，但负责 **控制压缩何时发生以及各组件之间的协作顺序**。

---

### 1）Token 阈值计算与预算划分

在构造对话上下文时，系统首先计算可用于历史信息的 token 预算：

* 从模型总上下文窗口中扣除 system prompt、工具调用与输出预留等固定开销；
* 剩余的可用 token 预算被 **静态划分为 3:1 的比例**：

  * **约 3/4 的 token** 分配给“最近窗口”（recent context）；
  * **约 1/4 的 token** 分配给“长期历史摘要”（long-term summary）。

该划分完全基于 **token 数量**，而非消息条数或对话轮次。

---

### 2）最近窗口（Recent Window）的选取方式

最近窗口通过一种 **基于时间倒序的硬截断策略**获得：

1. 从对话历史中最新的一条消息开始，按时间逆序逐条回填；
2. 累计每条消息的 token 数；
3. 当累计 token 超过“最近窗口预算”时，在该位置切分历史；
4. 切分点之后（较新的部分）构成 **recent messages**，原文逐条保留。

因此，最近窗口实质上是对话历史的一个 **token 受限后缀（suffix）**。

---

### 3）长期历史（Long-term History）的处理方式

在切分点之前的更早历史消息构成 **past messages**。这些消息的原文不会再直接传递给主 LLM，而是：

1. 作为输入发送给 LLM 的摘要生成提示；
2. 在 **1/4 token 预算限制**下生成一条抽象摘要（abstractive summary）；
3. 该摘要被作为一条 `assistant` 消息插入到最近窗口消息之前，用于承载长期上下文信息。

当摘要生成所需的输入本身仍然过长时，系统会采用 **递归摘要机制**：使用“上一轮摘要 + 新增历史片段”再次生成新的摘要，从而实现持续折叠的长期记忆表示。

---

### 4）最终传递给 LLM 的上下文结构

在完成上述截断与摘要后，下一次传递给主 LLM 的 messages 结构固定为：

1. system prompt（由 `AgentPromptBuilder` 构造）
   2.（可选）系统时间或元信息
2. 一条 `assistant` 消息：长期历史的摘要
3. 若干条 recent messages：最近对话原文
4. 当前轮的 user completion prompt

其中，**被截断的早期历史原文不再出现，仅以摘要形式间接影响后续推理**。

> 在每一轮推理中，基于 token 阈值将对话历史切分为“近期后缀”和“早期前缀”，前者原样保留作为短期上下文，后者被压缩为一条 LLM 生成的摘要作为长期记忆，从而形成一种递归折叠的截断-总结型上下文压缩机制。


## OpenHands - 总结型

[openhand.sdk.context-condenser](https://docs.openhands.dev/sdk/guides/context-condenser)

Core class: LLMSummarizingCondenser

**official example**
```python
from pydantic import SecretStr
from openhands.sdk import LLM, Agent, Conversation, Tool
from openhands.sdk.context.condenser import LLMSummarizingCondenser

# 1) Your main reasoning LLM
main_llm = LLM(
    model="claude-sonnet-4-20250514",
    api_key=SecretStr("YOUR_KEY"),
)

# 2) A cheaper summarizer LLM (recommended)
summary_llm = LLM(
    model="gpt-4o-mini",  # example
    api_key=SecretStr("YOUR_KEY"),
)

# 3) Configure condenser
# Docs: max_size = event-count threshold; keep_first = preserve initial events verbatim :contentReference[oaicite:2]{index=2}
condenser = LLMSummarizingCondenser(
    max_size=120,     # default is 120 events :contentReference[oaicite:3]{index=3}
    keep_first=4,     # default is 4 events :contentReference[oaicite:4]{index=4}
    llm=summary_llm,  # summarization LLM :contentReference[oaicite:5]{index=5}
)

tools = [
    Tool(name="TerminalTool"),
    Tool(name="FileEditorTool"),
]

agent = Agent(llm=main_llm, tools=tools, condenser=condenser)

conv = Conversation(agent=agent)

# Now just chat / run tasks as usual.
# When event history grows beyond max_size, it will:
# keep recent events intact, preserve key info, summarize older middle events, maintain continuity :contentReference[oaicite:6]{index=6}
result = conv.run("Do a long multi-step task ...")
print(result)
```

## Flowise
通过节点来衔接工作流：
- 默认节点没有带记忆，直接纯上下文窗口
- 记忆节点使用Mem0来维护记忆

上下文相关部分：

1.入口
packages/components/nodes/chatmodels/
└── ChatOpenAI/
    └── ChatOpenAI.ts
    
packages/server/src/controllers/chatflows/
└── index.ts


2.ChatFlow执行器
packages/server/src/utils/
└── buildChatflow.ts
└── buildFlow.ts

3.历史上下文
packages/server/src/services/
└── chat-message/index.ts

涉及到: 
packages/server/src/utils/addChatMesage.ts

记忆相关部分：

## Gemini-Cli



折叠型：
## DeepAgent




信息剪枝：
## LLMLingua



混合上下文压缩：（全局+局部重要性计算）
## HyCo2


