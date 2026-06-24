Nex-N2-Pro:
export ANTHROPIC_BASE_URL=https://northgate.xiaobei.top/
export ANTHROPIC_AUTH_TOKEN=sk-lCfkfZXssEL8PBS3j6cpxWjx4HbPIL7FzbAqOonev8m7Wtg7
export ANTHROPIC_MODEL=nex-agi/Nex-N2-Pro
----------------------------------------------------------
其他模型

默认API是这个，Base_URL和模型去：https://zenmux.ai/ 查找填写

- sk-ai-v1-e42551a5c5ef23ebe1327ace93101a76f2e42c1251be49288dd7118ef8b4a6a2
-------------------------------------
测试代码：
```python
from openai import OpenAI

client = OpenAI(
  base_url="https://zenmux.ai/api/v1",
  api_key="<ZENMUX_API_KEY>",
)

# Chat Completion
completion = client.chat.completions.create(
  model="z-ai/glm-5.1",
  messages=[
    {
      "role": "user",
      "content": "What is the meaning of life?"
    }
  ]
)
print(completion.choices[0].message.content)

# Responses API
responses = client.responses.create(
  model="z-ai/glm-5.1",
  input="What is the meaning of life?"
)
print(responses)
13:48
import anthropic
client = anthropic.Anthropic(
    api_key="<ZENMUX_API_KEY>", 
    base_url="https://zenmux.ai/api/anthropic"
)
message = client.messages.create(
    model="z-ai/glm-5.1",
    max_tokens=1024,
    messages=[
      {"role": "user", "content": "Hello, Claude"}
    ]
)
print(message.content)
13:49
import anthropic
client = anthropic.Anthropic(
    api_key="<ZENMUX_API_KEY>", 
    base_url="https://zenmux.ai/api/anthropic"
)
message = client.messages.create(
    model="moonshotai/kimi-k2.6",
    max_tokens=1024,
    messages=[
      {"role": "user", "content": "Hello, Claude"}
    ]
)
print(message.content)
```