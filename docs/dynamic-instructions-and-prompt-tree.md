# 提示词树与"每轮策略注入":Pydantic AI 的 instructions 通道设计

> 文档性质:设计说明。所有机制结论均标注对应 Pydantic AI 官方文档出处(链接见各节与文末"参考资料");凡属"由文档机制组合推导出的工程决策",一律单独标注为「设计推论」,不与官方表述混同。

## 1. 要解决的问题

- 系统提示词过长会撑爆上下文,而"会话品味/人格/语气策略"又需要长期稳定存在;
- 想按用户情绪、话题阶段等状态切换策略(类似客服路由),但用 LLM 做大模型路由太重、且容易加剧上下文短缺;
- 因此考虑"提示词树"思路:树的状态随用户反应生长,每轮对话只注入当轮适用的策略片段,且每次对话都是"新的"注入结果。

## 2. 核心结论:走 `instructions` 通道,而不是 `system_prompt`

### 2.1 官方区分两者的语义

官方 Agent 概念页对 `system_prompt` 与 `instructions` 有明确区分:

> 依据:[Agents 文档 - Instructions 节](https://pydantic.dev/docs/ai/core-concepts/agent/)
>
> - `system_prompt` 的产物(`SystemPromptPart`)是 **message history 的一部分**,跨 run、跨 agent 传递时会被保留;
> - `instructions` **只属于当前 agent**,历史消息里旧 agent 的 instructions 不会被重发,当前 agent 自己的 instructions 每次都会带上;
> - 官方原文:**"instructions when you want your request to the model to only include system prompts for the current agent"** / **"system_prompt when you want your request to the model to retain the system prompts used in previous requests"**;
> - 官方默认建议用 `instructions` 而非 `system_prompt`。

### 2.2 `message_history` 非空时 system prompt 不会被重新生成

> 依据:[Message history 文档 - Using Messages as Input for Further Agent Runs](https://pydantic.dev/docs/ai/core-concepts/message-history/)
>
> 原文:**"If `message_history` is set and not empty, a new system prompt is not generated -- we assume the existing message history includes a system prompt."**

这意味着"每轮都换一套新系统提示词"不能靠系统提示词本身自动完成,必须显式选通道:

- 想换头部 `SystemPromptPart` → 用 `ReinjectSystemPrompt(replace_existing=True)` 能力(见 §4);
- 想让"每轮的策略片段"自动重算、又**不落进历史、不击穿缓存前缀** → 用动态 `instructions`(推荐,见 §3)。

### 2.3 动态函数:instructions 每轮必重算,system prompt 可能被复用

> 依据:[Agents 文档 - Instructions 节](https://pydantic.dev/docs/ai/core-concepts/agent/)
>
> 原文:**"Unlike dynamic system prompts, which may be reused when `message_history` is present, dynamic instructions are always reevaluated."**
>
> 动态函数形式:`@agent.instructions` 装饰一个接收 `RunContext` 的函数;`RunContext.deps` 携带运行期依赖。
> 例(官方):
> ```python
> @agent.instructions
> def add_the_users_name(ctx: RunContext[str]) -> str:
>   return f"The user's name is {ctx.deps}."
> ```

**结论**:保证"每轮都按最新会话状态重算策略片段",应使用**动态 instructions**。

## 3. "提示词树"怎么落到 Pydantic AI 上

### 3.1 机制落法

- 树的状态(情绪标签、话题阶段、当前策略节点、会话目标)放进 `deps`(每轮 run 由应用层算好传入);
- agent 声明:
  - **静态部分**(人格/品味/规则基线)→ 静态 `instructions`,稳定、可进入 provider 缓存前缀;
  - **动态部分**(每轮从 deps 挑出的分支文本)→ 动态 `instructions` 函数,每次 run/请求自动重算;
- 每轮对话 = 一次 `agent.run(..., message_history=上轮历史, deps=本轮状态)`,策略片段由动态 instructions 每轮重新求值,**不会像 system prompt 那样累积进历史**。

> 设计推论:与"每轮生成一棵完整提示词树字符串并整段替换系统提示词"相比,本方案把"树"建模成 **deps 中的状态 + 动态指令求值**,避免每轮重发/重建大段文本,同时把稳定前缀留给缓存。此推论不改变上述官方机制,只决定工程上如何组合它们。

### 3.2 状态驱动模板的声明式写法(备选)

> 依据:[Agent Specs 文档 - Template strings 节](https://pydantic.dev/docs/ai/core-concepts/agent-spec/)
>
> spec/代码里含 `{{var}}` 的字符串会被编译为 `TemplateStr`,运行时按 `deps` 对象字段渲染;声明式 spec(JSON/YAML)经 `Agent.from_spec` / `Agent.from_file` 装配,`instructions` 支持模板与能力合并。

## 4. 需要"每轮头部整段替换"时的官方能力

> 依据:[Reinject System Prompt 能力文档](https://pydantic.dev/docs/ai/capabilities/reinject-system-prompt/)
>
> - `ReinjectSystemPrompt` 保证 agent 配置的 `system_prompt` 位于每个 model request 首个 `ModelRequest` 头部;
> - 默认行为:历史里已有任意 `SystemPromptPart` 则 no-op(保留多 agent handoff / 用户管理 prompt 的权威性);
> - `replace_existing=True`:先剥掉历史里所有 `SystemPromptPart`,再前置注入当前 agent 配置的 prompt——用于"历史来自不可信来源/旧 agent,服务端 prompt 必须胜出"的场景;
> - AG-UI / Vercel adapter 的 `manage_system_prompt='server'` 模式会自动加该能力(`replace_existing=True`)。

适用场景:若你的历史是从 UI/DB 重建、round-trip 时把旧 `SystemPromptPart` 也带回来了,而你希望"服务端每轮算出的新鲜系统提示词压掉旧的",这就是官方出路。

## 5. 中段(同轮内)情绪/语气切换:mid-conversation system prompt

> 依据:[Message history 文档 - Injecting messages mid-run / Mid-conversation system prompts](https://pydantic.dev/docs/ai/core-concepts/message-history/)
>
> - 工具内可用 `ctx.enqueue(SystemPromptPart(content=...))` 注入中段指令;也可由外部代码驱动 `agent.iter()` 时用 `AgentRun.enqueue` 注入;
> - 语义:**首个 `ModelRequest` 里的 `SystemPromptPart` 是常驻系统提示词(hoist 到 provider 顶层 system 参数);后续请求里的 `SystemPromptPart` 是"中途变真"的指令**,原地保留位置;
> - 缓存含义:**中段指令保留在原位、不改写头部系统提示词时,不会让 provider 作废它前面的缓存前缀**(Anthropic 原生支持中段 system 消息;其余 provider 渲染为 `<system>` user part);
> - 安全红线:不要把**未加工的工具输出/检索文档/他人消息**拼进 `SystemPromptPart`(prompt injection 会继承 operator 权威);这类内容应以 user content / 工具返回形式进入。

**结论**:客服"用户怒了,同轮切换到安抚语气"这类场景 = 工具(或外部编排)在合适时机 `ctx.enqueue` 一段你亲手写的 `SystemPromptPart`;它不会打乱缓存前缀。

## 6. 提示词缓存:静态在前、动态在后,边界由 provider 设置与 CachePoint 控制

> 依据:
> - [Agents 文档 - Instructions 节](https://pydantic.dev/docs/ai/core-concepts/agent/):每条 instruction 会被归类为 **static** 或 **dynamic**;**static 恒排在 dynamic 之前**,以便支持缓存的 provider(如 Anthropic/Bedrock)把稳定前缀留在缓存里、动态指令留在缓存边界外;
> - [Message history 文档 - Mid-conversation system prompts 节](https://pydantic.dev/docs/ai/core-concepts/message-history/):位置本身不开启缓存;缓存需要**当前所用模型开启 prompt-caching 设置**,或显式加 [`CachePoint`](https://pydantic.dev/docs/ai/api/pydantic-ai/messages/#pydantic_ai.messages.CachePoint) 断点。

**结论**:把"品味/人格/工具清单"这种稳定文本放在静态 instructions(进缓存前缀),把每轮变化的策略片段放在动态 instructions(在缓存边界之后);需要细粒度缓存控制时按所选 provider(openai/anthropic 等)的 model settings 打开 prompt caching 并配合 `CachePoint`。实现阶段按实际 provider 文档核对具体开关字段。

## 7. 为什么不用"LLM 路由到多 agent"作为默认

> 依据:[Multi-agent Applications 文档](https://pydantic.dev/docs/ai/guides/multi-agent-applications/)(提供 delegation / programmatic hand-off / graph 等路由与多代理模式)
>
> 框架确实支持多 agent 路由(工具式 delegation、编程式 handoff、甚至 graph 状态机),但:
> - 每次"路由"若由 LLM 决策,等于每轮额外一次推理,且路由判断本身要吃上下文;
> - 若状态只需要"换一段行为指令",切 agent 属于重型手段。

> 设计推论:默认路线是 **单 agent + 静态/动态 instructions 组合**;只有当策略差异大到需要**不同的工具面/输出类型/模型**时才值得切到多 agent 路由。这是工程取舍,框架对两种路线都支持。

## 8. 与本仓库(DeepView / pydantic-ai 版)的对应

- 仓库 harness 段未来由工厂翻译为 `Agent.from_spec`(含 capabilities),见 [Agent Specs 文档](https://pydantic.dev/docs/ai/core-concepts/agent-spec/);
- 每轮对话沿用 message history 持久化模式(`new_messages()` 增量写 + `message_history` 续跑),见 [Message history 文档 - Persisting sessions](https://pydantic.dev/docs/ai/core-concepts/message-history/);
- "策略片段"若做成配置公民,应走 harness capabilities 判别式声明体系(schema 单一事实源)。

## 参考资料

- Agent(Instructions / System prompts / 动态函数 / 缓存排序 / Cancellation):
  https://pydantic.dev/docs/ai/core-concepts/agent/
- Message history(history 作为输入 / 中段 system prompt / run_id 与 conversation_id / 持久化 / sanitize):
  https://pydantic.dev/docs/ai/core-concepts/message-history/
- Reinject System Prompt 能力:
  https://pydantic.dev/docs/ai/capabilities/reinject-system-prompt/
- Agent Specs(TemplateStr / from_spec / 能力声明语法):
  https://pydantic.dev/docs/ai/core-concepts/agent-spec/
- Multi-agent Applications(delegation / hand-off / graph / 观测):
  https://pydantic.dev/docs/ai/guides/multi-agent-applications/
- Pydantic AI Harness Subagents(委托封装与事件转发):
  https://pydantic.dev/docs/ai/harness/subagents/
- 模型级 prompt caching 示例(Anthropic):
  https://pydantic.dev/docs/ai/models/anthropic/
