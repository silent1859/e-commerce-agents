# Python 后端迁移至 LangGraph

这份本地版本默认使用 **LangGraph + LangChain 模型客户端**执行 Python 智能体。
前端、业务数据库、A2A HTTP 接口和 YAML 提示词继续复用。原 Python MAF 实现保留，
通过 `AGENT_FRAMEWORK=maf` 切换；.NET 后端和教学示例仍使用 MAF。

## 迁移内容

| 模块 | LangGraph 实现 |
|---|---|
| 总调度和五个专业智能体 | `StateGraph` 的 model → tools → model 循环，条件边决定继续调用工具或结束 |
| 模型接入 | LangChain 的 `ChatOpenAI` / `AzureChatOpenAI`，支持原有 `LLM_BASE_URL` |
| 工具接入 | 将原工具的函数和 Pydantic 输入模型转换为 LangChain `StructuredTool` |
| 默认 `tool` 模式 | 总调度通过业务工具调用远程 A2A 专业智能体 |
| `handoff` | 路由节点选择一个专业智能体，通过条件边转交并返回其回答；每次请求单次转交 |
| `workflow:pre-purchase` | 评价、库存、历史价格并行查询，全部完成后进入配送估算和总结节点 |
| `workflow:return-replace` | 资格检查 → 审批 → 创建退货 → 替代商品 → 会员折扣 → 完成 |
| `group-chat` | 价格、质量两个视角依次发言并共享记录，主持节点使用原有确定性汇总函数 |
| 工作流暂停恢复 | `interrupt()`、`Command(resume=...)` 和 MySQL `AsyncMySQLSaver` |

这是真实的 LangGraph 图执行，LangGraph 路径不调用 MAF 的 `Agent.run()` 或工作流执行器。
仍然保留 `agent-framework-*` 依赖，因为原有工具的装饰器、消息类型、审核及安全中间件，
以及可选 MAF 对照后端还需要它们。这个版本并未完全移除 MAF 代码。

业务函数继续读取 ContextVars 中的用户身份，保留其角色、数据归属和幂等校验。
LangGraph 图节点调用已有中间件，继续进行 PII 脱敏、注入检测、工具输出净化、
工具级审批、事实校验、成本预算和执行步骤记录。

## 执行流程

```mermaid
flowchart TD
    UI[Next.js 前端] --> API[FastAPI / SSE / A2A 接口]
    API --> SELECT{AGENT_FRAMEWORK}
    SELECT -->|langgraph| MODEL[LangGraph model 节点]
    SELECT -->|maf| MAF[原 MAF 对照实现]
    MODEL -->|存在 tool_calls| TOOL[LangGraph tools 节点]
    TOOL --> CHECK[输入校验与现有安全中间件]
    CHECK --> BUSINESS[业务工具 / 远程专业智能体]
    BUSINESS --> DB[(MySQL)]
    BUSINESS --> RESULT[ToolMessage]
    RESULT --> MODEL
    MODEL -->|无工具调用| FINAL[最终回答与事实校验]
    FINAL --> UI
```

## Windows 启动

先启动 Docker Desktop，再在项目根目录执行：

```powershell
Set-Location 'D:\实习\e-commerce-agents-main\e-commerce-agents-main'
if (-not (Test-Path .env)) { Copy-Item .env.minimal .env }
notepad .env
```

至少配置：

```dotenv
AGENT_FRAMEWORK=langgraph
LLM_PROVIDER=openai
OPENAI_API_KEY=填写自己的密钥
```

然后从本地源码构建：

```powershell
.\scripts\dev.ps1
```

`-Demo` 下载的是上游预构建镜像，不包含本地迁移，请使用源码构建。
启动后打开 `http://localhost:3000`，以
`alice.johnson@gmail.com` / `customer123` 登录，在聊天输入框选择协作模式。
工作流需要审批时，在 `/runs` 页面查看并批准或拒绝。

若只想切回原 Python 后端，将 `.env` 中的配置改为：

```dotenv
AGENT_FRAMEWORK=maf
```

再重新运行启动脚本。已暂停的工作流根据其检查点中的框架标记选择恢复实现，
不会因为默认引擎切换而误交给另一种框架。

## 检查点和审批语义

- `AsyncMySQLSaver` 使用 `DATABASE_URL` 保存完整图状态和待处理写入。首次运行工作流时，
  checkpointer 自动创建和升级自己的表，数据库用户需要相应的建表权限。
- 源码 Compose 的 `pgdata` 卷保存图状态、业务数据和审批记录。连接到同一数据库的总调度副本可以恢复同一工作流。
- MySQL 的 `workflow_checkpoints` 保留与原运行记录、审批页面关联的元数据，
  `hitl_requests` 保存审批请求。
- 高金额退货会在创建退货记录之前暂停。批准后重新构建图，从检查点继续；拒绝则结束，
  不创建退货。这个顺序是相对原 MAF 工作流的有意改进。
- 恢复时校验检查点、暂停请求和用户归属；管理员批准时，业务工具仍在原顾客身份下执行。
  MySQL advisory lock 防止多个 HTTP worker 同时恢复同一运行，过期恢复返回 409。

普通聊天从现有 MySQL 会话表加载历史。
工作流的状态事件持续通过 SSE 返回；固定工作流、handoff 和 group-chat 的最终文本
可以作为完整块返回，并不承诺每个模式都有逐 token 输出。
普通智能体聊天支持增量文本；当 `GROUNDING_MODE=enforce` 或
`OUTPUT_MODERATION_MODE=enforce` 时，相应输出会先缓冲检查，以免提前发送未通过检查的文本。

## 导入旧版 SQLite 检查点

已有待审批流程时，先停止旧版总调度，再备份旧检查点和原 MySQL 数据库。
旧容器仍在时，可从停止的容器中复制整个检查点目录。宿主机直接运行的部署使用原
`LANGGRAPH_CHECKPOINT_DB` 指向的文件。

```powershell
$oldOrchestrator = docker compose ps -aq orchestrator
docker compose stop orchestrator
docker cp "${oldOrchestrator}:/app/.claude/langgraph" ./legacy-langgraph
```

数据库服务保持运行。从 `agents/python` 执行下列命令，将路径替换为备份文件的实际位置。
`DATABASE_URL` 应指向保存原运行和审批记录的 MySQL 数据库。导入提交后再启动新版本。

```powershell
uv run python -m orchestrator.migrate_langgraph_checkpoints ../../legacy-langgraph/checkpoints.sqlite
```

导入保留线程、检查点和待处理写入的标识。若目标中已存在同一线程，整次导入会回滚。
没有旧检查点的部署可以直接启动新版本。迁移完成后可从环境配置中移除旧的
`LANGGRAPH_CHECKPOINT_DB`，并保留原文件作为备份。

## 原生 Windows 启动

在原生 Windows 上从 `agents/python` 直接运行总调度时，给 Uvicorn 指定 Psycopg 支持的 Selector 事件循环。

```powershell
uv run uvicorn orchestrator.main:app --port 8080 --reload --loop asyncio:SelectorEventLoop
```

## 测试与复现

安装 uv 后，在 `agents/python` 执行：

```powershell
uv sync --all-packages --extra dev
uv run pytest tests/test_langgraph_runtime.py -q
```

检查点集成测试通过 Testcontainers 使用真实 MySQL，需要运行 Docker。
仅运行无数据库测试可添加 `-m "not integration"`。模型由确定性脚本提供响应，
不连接模型服务、不消耗 API 配额。
覆盖六个工厂、工具循环、上下文、SSE 增量文本、A2A 交接、群聊、并行汇聚、
审批前不写入、新图实例恢复、拒绝审批、跨用户拒绝、过期恢复、权限、输入校验、
预算及取消流时的清理。原测试默认验证 MAF 对照实现，新增测试显式选择 LangGraph。

MCP 适配另有真实 FastMCP 会话的进程内 HTTP 测试，验证工具发现、JSON Schema、
运行时上下文注入，以及非法参数不能执行远程工具；它不替代商品/库存服务的真实数据库验收。

原有 MAF replay 记录不等同于 LangChain 的模型响应格式，使用这些记录评测时需设置
`AGENT_FRAMEWORK=maf`。本次迁移不宣称两套框架的 replay 评测结果已经等价。

完整浏览器端到端测试还需要运行前端、各专业智能体和配置好的模型服务。

## 关键代码

- `agents/python/shared/agent_runtime.py`：框架选择和 LangChain 模型配置。
- `agents/python/shared/langgraph_agent.py`：原生图循环、工具适配、中间件和流式接口。
- `agents/python/orchestrator/modes/langgraph_modes.py`：协作图、MySQL 检查点和审批恢复。
- `agents/python/tests/test_langgraph_runtime.py`：LangGraph 行为与检查点集成测试。

实现依据：[LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)、
[中断与恢复](https://docs.langchain.com/oss/python/langgraph/interrupts)、
[LangChain OpenAI 客户端](https://docs.langchain.com/oss/python/integrations/chat/openai)。
