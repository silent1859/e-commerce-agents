# 04 LangGraph智能体运行图

[返回目录](README.md) · [上一章](03-API入口身份与会话.md) · [下一章](05-总调度与A2A通信.md)

## 本章目录

- [1. 引擎如何选中](#1-引擎如何选中)
- [2. 一次run的准备阶段](#2-一次run的准备阶段)
- [3. State、节点与边](#3-state节点与边)
- [4. model节点怎样工作](#4-model节点怎样工作)
- [5. tools节点怎样工作](#5-tools节点怎样工作)
- [6. 中间件分为三个层级](#6-中间件分为三个层级)
- [7. 最后输出什么](#7-最后输出什么)
- [8. 逐轮观察messages的变化](#8-逐轮观察messages的变化)
- [9. _execute、_build_graph、model_node的职责不要混在一起](#9-_execute_build_graphmodel_node的职责不要混在一起)
- [10. StructuredTool与实际执行函数是什么关系](#10-structuredtool与实际执行函数是什么关系)
- [11. 结合pipeline理解中间件的前后顺序](#11-结合pipeline理解中间件的前后顺序)
- [12. 节点如何停止，以及停止后还剩什么](#12-节点如何停止以及停止后还剩什么)
- [13. 流式分支的两种结果表示](#13-流式分支的两种结果表示)
- [14. 源码阅读练习](#14-源码阅读练习)


## 1. 引擎如何选中

[agent_runtime.py](../agents/python/shared/agent_runtime.py) 的 `Agent(**kwargs)`是工厂：当 `AGENT_FRAMEWORK=langgraph`时创建 `LangGraphAgent`，否则返回保留的MAF Agent。

模型客户端由 `create_langchain_model`构造。OpenAI路径使用 `ChatOpenAI`，Azure路径使用 `AzureChatOpenAI`。原MAF replay记录不能直接作为LangChain模型响应，所以该路径明确拒绝将replay当成已兼容的提供器。

## 2. 一次run的准备阶段

[LangGraphAgent._execute](../agents/python/shared/langgraph_agent.py) 先统一消息类型，再运行上下文提供器，注入用户资料、近期订单和偏好。对于六个正式智能体，它还会按本次请求角色重新组合YAML提示词。

这是因为专业服务的Agent可能在进程启动时创建，当时尚无用户身份。每次执行重新生成角色部分，可以避免管理员与顾客共享错误的启动期提示词。

接下来收集工具：本地工具直接进入列表，MCP容器则连接后展开发现的函数。连接由 `AsyncExitStack`管理，运行结束时退出对应上下文。

## 3. State、节点与边

核心状态 `AgentState`继承 `MessagesState`，增加 `usage`。消息状态负责把节点返回的新消息累积到对话中，而不是每次只留下最新的一条。

实际建图代码的关键部分：

```python
graph = StateGraph(AgentState)
graph.add_node("model", model_node)
graph.add_node("tools", tool_node)
graph.add_edge(START, "model")
graph.add_conditional_edges(
    "model",
    lambda s: "tools"
    if s["messages"][-1].tool_calls and not self.single_turn
    else END,
)
graph.add_edge("tools", "model")
return graph.compile(name=self.name)
```

`compile`生成可执行图，随后 `ainvoke`启动它。`LANGGRAPH_RECURSION_LIMIT`限制图执行步数；它不是Token上限，也不是“最多能调用多少个专业智能体”的直接计数。

## 4. model节点怎样工作

本地工具描述被转换为LangChain `StructuredTool`，包含名称、说明和输入Schema。`bind_tools`让模型知道可选择哪些工具，但不会直接执行数据库操作。

`model_node`在系统提示词后放入历史消息，经过聊天级中间件，再调用 `ainvoke`或 `astream`。

模型可能返回：

- 只有文字的 `AIMessage`：通常进入结束分支。
- 带 `tool_calls`的 `AIMessage`：进入工具节点。

必须保留原消息的工具调用结构，不能为了脱敏只保留文字、丢掉 `tool_calls`。代码只替换被中间件修改的文本部分。

## 5. tools节点怎样工作

`tool_node`按名称找到函数，并执行以下步骤：

1. 本地工具按Pydantic输入模型校验；MCP工具按JSON Schema校验。
2. 拒绝模型传入内部保留参数或运行上下文参数。
3. 创建函数调用上下文，运行已有函数级中间件。
4. 调用工具函数，必要时由运行时注入可信上下文。
5. 将结果转换成带 `tool_call_id`的 `ToolMessage`。

这条ID让模型知道结果对应哪一次调用。参数错误会变成可供模型理解的工具错误；异常是否可以恢复，还取决于错误类型及上层处理，不能描述为所有异常都会自动重试。

同一条AI消息中的多个工具调用在这里按循环顺序执行。真正的并行查询图在第09章，不应把“模型一次提出多个调用”直接等同于“这些工具并发运行”。

## 6. 中间件分为三个层级

Agent级包住整次图执行；Chat级包住每次模型请求；Function级包住每次工具调用。代码通过 `pipeline`复用已有中间件，但图调度本身仍由LangGraph执行。

图节点可能运行在子任务中，因此成本累计使用一次图执行内的共享闭包变量衔接，并显式写入成本ContextVar。不能依赖子任务对标量ContextVar的修改自动回到父任务。

## 7. 最后输出什么

图结束后，最后一条消息被包装为兼容 `AgentResponse`，携带回答文本、Token用量和 `framework=langgraph`元数据。A2A/HTTP层继续使用原接口读取它。

普通智能体图没有配置持久化checkpointer；下一轮历史主要从PostgreSQL读取。持久化图状态用于后续章节的两个固定工作流。这是“聊天历史”与“执行检查点”的重要区别。

## 8. 逐轮观察messages的变化

假设一个教学用工具叫 `stock`，模型需要先查询再回答。下面是简化的消息表示，用来解释图状态，不是A2A请求体，也不是对某家模型HTTP报文的完整复刻。

第一次进入model前：

```json
[
  {"type": "human", "content": "商品p1有货吗？"}
]
```

模型提出调用后，新增的是AI消息，而不是立刻新增库存答案：

```json
[
  {"type": "human", "content": "商品p1有货吗？"},
  {
    "type": "ai",
    "content": "",
    "tool_calls": [
      {"name": "stock", "args": {"product_id": "p1"}, "id": "call-1"}
    ]
  }
]
```

工具节点执行成功后，追加一条结果消息：

```json
{
  "type": "tool",
  "tool_call_id": "call-1",
  "content": "{\"product_id\":\"p1\",\"quantity\":4}"
}
```

第二次进入model时，它会同时看到用户问题、自己提出的工具调用以及对应结果，然后可以生成“有4件库存”的最终AI消息。模型不是通过读取Python局部变量来知道库存，必须通过消息契约接收结果。

`MessagesState`提供的消息合并语义也不是对任意对象机械拼接。它处理消息的累积及适用的ID更新语义，避免把节点只返回的新消息误当成整段历史。当前代码让节点返回 `{"messages": [answer]}`，而不是每个节点自己重复复制全部历史。

## 9. _execute、_build_graph、model_node的职责不要混在一起

可以将代码分成三个层次：

| 层次 | 主要工作 | 是否应该承载业务SQL |
|---|---|---|
| `_execute` | 准备上下文、提示词、工具资源及最终兼容响应 | 不负责具体领域查询 |
| `_build_graph` | 绑定工具描述、建立节点和边，准备一次运行的共享变量 | 不负责订单规则 |
| `model_node/tool_node` | 执行一次模型请求或一批工具调用 | 通过工具委托业务层 |

例如，上下文提供器读取用户资料属于执行准备；商品搜索工具按价格过滤属于业务函数；图根据 `tool_calls`选择下一节点属于调度。三者虽然都影响最后回答，但修改位置不同。

正式智能体每轮重新组合角色提示词，不意味着每次都重新读取所有YAML字节。提示词加载器有缓存，运行时主要是按当前角色组合所需内容。修改文件后的生效方式还要结合进程和缓存处理。

## 10. StructuredTool与实际执行函数是什么关系

代码构造 `StructuredTool`时传入名称、说明、输入Schema和异步函数。模型客户端通过这些信息生成符合提供器协议的工具描述。

但是当前工具节点并不是简单调用每个 `StructuredTool.ainvoke`。它保留原工具对象，校验后通过 `tool.func`执行原函数，并在周围套用原有函数中间件。

这个设计保留了既有业务装饰器和审批逻辑，也意味着必须自己处理运行时适配：

- 本地工具的 `input_model`通常是Pydantic模型，可以执行 `model_validate`。
- MCP发现工具可能没有同样的Pydantic类，而只有JSON Schema。
- MCP调用函数还可能需要由运行时注入的函数上下文。
- 模型不应通过额外参数覆盖内部远程函数名或可信上下文。

迁移测试专门覆盖了这些差异。看到 `StructuredTool`这个类，并不能推断所有执行细节都已交给LangChain默认工具执行器。

## 11. 结合pipeline理解中间件的前后顺序

`pipeline`的核心形式可概括为：

```python
async def invoke(index):
    if index == len(layers):
        await terminal()
    else:
        await layers[index].process(
            context,
            lambda: invoke(index + 1),
        )
```

这是源码逻辑的省略类型注解版本。`terminal`是实际模型或工具操作；中间件可以在 `call_next`之前处理输入，也可以在它之后处理结果。

假设外层是审计，中层是审批，内层是步骤记录：

```text
审计开始
  审批检查
    若允许继续：
      步骤记录开始
        真正执行工具
      步骤记录结束
审计结束
```

如果审批中间件直接返回待审批结果，内层函数不会执行，也不能要求内层一定记录一次“业务成功”步骤。理解短路，才能解释为什么一些拒绝结果没有与正常执行完全相同的时间线。

## 12. 节点如何停止，以及停止后还剩什么

至少存在四种不同终止：

1. **正常回答**：最后AI消息没有工具调用，条件边进入END。
2. **单轮选择**：`single_turn`用于只取得一次选择结果，即使带调用也不进入普通工具循环。
3. **受控拒绝**：安全或预算中间件给出拒绝结果，模型/工具流程按相应结果结束或继续处理。
4. **异常终止**：模型接口、工具函数或图执行抛出异常，由外层记录并处理。

图结束不等于清空所有东西。最终文字、用量和事实报告可以被外层保存；本轮图的闭包变量和资源会结束；已完成的数据库写入仍然存在。

递归限制主要防止模型不断调用工具而无法形成终止回答。达到限制时应检查工具结果是否缺少信息、提示词是否造成重复动作、模型是否持续提出同一个调用，而不是一律把限制调高。

## 13. 流式分支的两种结果表示

流式调用中，`model.astream`返回的chunk会在运行时累计，最终转换回完整AI消息。这样后续条件边才能查看完整工具调用，而不是拿一段尚未拼完的参数JSON决定执行。

对外文字可以提前流出，但图内的状态更新仍需要一个可用的模型响应对象。这个区别解释了为什么“我在界面看到文字”和“model节点已经完成”并非同一个时间点。

最终 `AgentResponse`还是使用兼容类型；它是HTTP/A2A及现有中间件的交接格式。判断实际引擎应看图的构建与执行，而不是只看最终响应对象来自哪个库。

## 14. 源码阅读练习

建议给以下位置各做一个标记：`as_messages`、提示词组合、`bind_tools`、`model_node`、`tool_node`和 `compile`。

然后用一张纸记录一次工具循环，每进入一个节点就写出“新增了哪条消息、哪些状态键发生变化”。最后检查：如果工具返回参数错误，下一轮模型能否看到错误；如果中间件替换了模型文字，原工具调用是否还被保留。你会发现图的关键不是节点数量，而是状态与控制流如何一起变化。
