# 子代理委托:主/子控制流、两级 UI 展示、嵌套策略与血缘关联

> 文档性质:设计说明。所有机制结论均标注对应 Pydantic AI 官方文档出处(链接见各节与文末"参考资料");凡属"由文档机制组合推导出的工程决策",一律单独标注为「设计推论」,不与官方表述混同。

## 1. 结论速览

- Pydantic AI **支持**主代理在工具内 `await` 子代理 run 的委托模式;子代理是**独立 run、独立 message history**,默认看不到父会话。
- 主代理发出委托后,它自己的 run 会**等工具返回**;子代理的流式输出**不会自动出现在主代理流里**,需要桥接才能到前端。
- UI 采用**两级展示**:只渲染主代理(level 0)与直接子代理(level 1);level ≥ 2(孙代理)的内容不向上透传,level-1 卡片呈现为"调度/工作中"。
- 嵌套(子代理再带子代理)是官方支持的树形用法,但建议护栏:默认深度 ≤ 2、delegation 图不构成环、每层独立预算、共享顶层 usage_limits 与 CancellationToken。
- 主/子对话**靠捕获点打标 + 血缘表关联**,不能靠消息内容推断,也不能指望框架自动给出血缘。

## 2. 委托的控制流语义

### 2.1 委托 = 工具里 `await` 子代理 run

> 依据:[Multi-agent Applications 文档 - Agent delegation](https://pydantic.dev/docs/ai/guides/multi-agent-applications/)
>
> - 官方示例:`joke_factory(ctx, count)` 工具内 `r = await joke_generation_agent.run(f'...', usage=ctx.usage)`,把 `r.output` 返回给父;
> - 委托函数必须是 `async def`(`run_sync()` 在工具内会抛 `UserError`);
> - 建议把 `ctx.usage` 传给子代理 run,让子代理 token 计入父 run 总用量;`UsageLimits` 可限制请求/总 token,避免失控;
> - 取消是 run 级:子代理自己 `cancel()` 只取消自己,面上给父一个 failed tool return;共享一个 `CancellationToken` 才一次取消整棵树(详见 [Agents 文档 - Cancellation and sub-agents](https://pydantic.dev/docs/ai/core-concepts/agent/))。

### 2.2 子代理不自动继承父会话

> 依据:
> - [Multi-agent Applications 文档 - Agent delegation](https://pydantic.dev/docs/ai/guides/multi-agent-applications/)
> - [Subagents(harnass 能力)文档](https://pydantic.dev/docs/ai/harness/subagents/)
>
> 每次委托都是子代理自己的 run、自己的 message history,官方明确表述:**"Each delegation runs the chosen sub-agent in its own run -- with its own message history, so it never sees the parent conversation."**

### 2.3 主代理"停住"的准确观感

> 依据:[Agents 文档 - Streaming all events / Cancellation](https://pydantic.dev/docs/ai/core-concepts/agent/) 与 [Message history 文档](https://pydantic.dev/docs/ai/core-concepts/message-history/)
>
> 主代理模型先回一个工具调用,框架执行工具;工具内 await 子代理期间,主代理事件流停留在"等待工具结果"阶段,直到子代理 run 结束、工具返回。**主代理的流不会携带子代理的话。**

## 3. 子代理流式对话怎么到前端

### 3.1 官方入口:event_stream_handler 被转发给每个子代理 run

> 依据:[Subagents(harnass 能力)文档](https://pydantic.dev/docs/ai/harness/subagents/)
>
> 原文:**"Sub-agent events can be streamed. Pass an `event_stream_handler` and it's forwarded to each sub-agent run, so the sub-agent's model-streaming and tool events surface to the caller (the handler receives the sub-agent's own `RunContext`)."**

### 3.2 两级展示模型与"孙代理不上抛"

展示需求(产品决策):前端只显示两层——主代理一层、子代理一层;**孙代理(level ≥ 2)不显示**,其工作期间默认把 level-1 子代理呈现为"卡在调度/工作中"。

> 设计推论(由 3.1 机制推出):
> - 只在**最外层**(主代理装配的 `SubAgents`)构造 `event_stream_handler`;level-1 子代理若自己再带 `SubAgents`,构造时**不传** event_stream_handler → 孙代理事件不会浮现到前端,天然实现"两级展示";
> - level-1 子代理发起 delegate 工具调用时,最外层 handler 会收到它(level-1)的 `FunctionToolCallEvent`,可据此转成一个"调度/工作中"状态事件,避免前端看起来像死机;
> - 若改为手写委托工具,同理:孙层不桥接即可,level-1 的 delegate 工具调用事件由父侧 ctx 可见。
>
> 该推论假定 SubAgents 的事件转发只覆盖"本 SubAgents 装配的这层 run";实现阶段需用最小样例验证"子代理自带无 handler 的 SubAgents 时孙事件确实不外漏"。

### 3.3 桥接方式(视前端协议而定)

> 依据:
> - [Subagents(harnass 能力)文档 - event_stream_handler](https://pydantic.dev/docs/ai/harness/subagents/)
> - [Message history 文档 - Injecting messages mid-run](https://pydantic.dev/docs/ai/core-concepts/message-history/)(工具内 `RunContext.enqueue` 可注入 SystemPromptPart/自定义内容)
>
> 两条路:
> 1. **自建 websocket / 自定义事件协议**(仓库尚无 adapter 层):直接订阅子代理 run 流(含 event_stream_handler 收到的子事件),把 token/状态按消息类型(agent 名、role、delta)转发;
> 2. **走 AG-UI / Vercel AI adapter**:把子代理流桥接为主代理 run 上的自定义事件(`ctx.emit` 自定义事件由 adapter 透传给前端),以 `subagent_*` 命名区分,不伪装成主代理文本。
>
> 注:仓库当前未选 adapter 方案,具体协议字段在 UI 层落地时再定;引用 adapter 文档核对 CustomEvent 透传规则后再实现。

## 4. 嵌套(子代理套子代理)策略

### 4.1 框架支持嵌套成树

> 依据:[Subagents(harnass 能力)文档 - Notes](https://pydantic.dev/docs/ai/harness/subagents/)
>
> 原文:**"Sub-agents can themselves have `SubAgents`, forming a tree. Share `usage` (the default) and set a `usage_limits` on the top-level run to bound the whole tree."**
>
> 另:`max_calls` 计数按 `run_id` 作用域,树里每层独立预算;逐 delegate 的 `usage_limits` / `timeout_seconds` / `on_failure` / `contain_errors` 控制单次委托的软/硬失败行为。

### 4.2 什么时候嵌套"合适"

> 依据同上节 + [Multi-agent Applications 文档](https://pydantic.dev/docs/ai/guides/multi-agent-applications/):
>
> 合适的动机 = **每层有独立、可分离的工作范围**(如 主 → 研究子代理 → 查文档/查代码的孙代理),每层上下文互相隔离、预算独立。
> 不合适的动机 = 想用嵌套子代理"维持一段持续会话/人格/品味":子代理 run 是自包含一次性 run、只把 `str(result.output)` 回给父层,无法自然承接对话;这种需求应回到动态 instructions 通道(见《dynamic-instructions-and-prompt-tree.md》)。

> 设计推论(护栏,供产品/工程拍板):
> - 默认**深度 ≤ 2**(主→子→孙封顶);三级以上须逐层论证;
> - delegation 图必须**无环**(A→B→A 禁止);同层递归已被框架排除(SubAgents 的 delegate 工具默认不会被继承、子代理不能再 delegate 到父的委托面),跨层环靠接线约束;
> - 预算/取消用框架现成物:顶层共享 `usage_limits` 罩全树、逐层 `contain_errors`、共享 `CancellationToken`。

## 5. 主/子对话的区分与关联(存储视角)

### 5.1 消息本身没有"主/子"标记

> 依据:[Message history 文档 - Correlating runs with run_id and conversation_id](https://pydantic.dev/docs/ai/core-concepts/message-history/)
>
> - `run_id`:每 run 唯一,**绝不从 message_history 继承**;
> - `conversation_id`:首 run 生成,沿"把消息经 `message_history` 传回继续 run"的链条继承(也可显式传你的 thread id / `'new'` fork)。
>
> **推论(直接由 5.1 id 语义推出)**:子代理委托 run **不接收父的 message_history**(见 §2.2),所以子代理 run 不会继承父 conversation_id,框架不提供父子血缘。区分主/子**必须由捕获点打标**,而不是事后看内容推断。

### 5.2 打标与关联方案

> 设计推论(基于 §5.1 与 §2.2 的官方 id 语义设计存储模型):
>
> - **谁是谁 = 捕获点决定**:主代理消息在应用层 `agent.run(...)` 返回处(或其 run hooks)落库;子代理消息在委托工具内拿到 `RunResult` 处、或子代理自身的 run hooks / event_stream_handler 里落库——每个捕获点都知道当前 agent 的 `name`,直接打 role 标;
> - **血缘 = 显式委托表**:`delegations(parent_run_id, agent_name, task, child_run_id, child_conversation_id, ts)`,记录父 run → 子 run 的每次派发,天然支持任意深度展开;
> - **消息桶**:每条消息带 `agent` / `role` / `run_id` / `conversation_id`;按某 conversation_id 过滤即可完整重放"这一支";恢复主代理对话只喂主历史,不让子代理消息污染主 context;
> - **存储序列化原语**:`ModelMessagesTypeAdapter`(或 `TypeAdapter(list[ModelMessage])`)转 JSON,增量写 `new_messages()`;历史来自不可信前端时先 `sanitize_messages()`(见 [Message history 文档 - Storing and loading messages / Loading untrusted history](https://pydantic.dev/docs/ai/core-concepts/message-history/))。

## 6. 可观测性:子代理在链路中的形态

> 依据:
> - [Message history 文档 - Correlating runs](https://pydantic.dev/docs/ai/core-concepts/message-history/):run_id / conversation_id 同时以 `gen_ai.agent.call.id` / `gen_ai.conversation.id` 输出到 OpenTelemetry span;
> - [Multi-agent Applications 文档 - Observing Multi-Agent Systems](https://pydantic.dev/docs/ai/guides/multi-agent-applications/):子代理 run 会形成嵌套 span 树,可看到"哪个 agent 处理了哪段 / 委托决策 / 各层 token 与耗时"。
>
> 本仓库 telemetry(OpenInference + Phoenix)已全局注册 span processor,子代理 run 自成 span;但 **OTel/Phoenix 是观测不是存储**,"保存会话"仍走 §5.2 的应用存储。

## 参考资料

- Multi-agent Applications(Agent delegation / 依赖与 usage / 观测):
  https://pydantic.dev/docs/ai/guides/multi-agent-applications/
- Pydantic AI Harness Subagents(delegate_task / event_stream_handler / 嵌套树 / 每层预算):
  https://pydantic.dev/docs/ai/harness/subagents/
- Agents(Cancellation and sub-agents / streaming events):
  https://pydantic.dev/docs/ai/core-concepts/agent/
- Message history(messages 序列化 / run_id 与 conversation_id / 持久化 / sanitize / 中段注入):
  https://pydantic.dev/docs/ai/core-concepts/message-history/
- Agent Specs(声明式 agent / from_spec / capabilities):
  https://pydantic.dev/docs/ai/core-concepts/agent-spec/
- 动态指令策略注入的配套设计(同仓库另一份文档):
  docs/dynamic-instructions-and-prompt-tree.md
