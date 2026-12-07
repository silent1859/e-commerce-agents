# E-Commerce Agents 多智能体电商平台

面向购物咨询与售后处理的多智能体应用。用户通过多轮对话搜索和比较商品、查询订单、了解价格与库存，并在需要时发起退货审批；系统展示回答内容、工具调用及任务执行进度。

当前 Python 后端默认使用 **LangGraph + LangChain**，通过 FastAPI 提供接口，使用 A2A HTTP 消息协作，并以 MySQL 8.4 和 Redis 支撑检索、会话与请求限流。前端基于 Next.js 和 React。

## 主要功能

- **多智能体协作**：总调度 Agent 与商品、订单、价格、评价、库存等专业 Agent 协作，支持工具调度、交接、购前调研、退换货和讨论等模式。
- **商品混合检索**：使用 MySQL 全文索引与向量余弦检索，通过 RRF 融合词法与语义排名，支持 BGE-M3。
- **购前调研**：并行查询商品评价、库存及价格信息，汇总后形成购买建议。
- **人工审批与任务恢复**：高金额退货在执行前进入审批，结合任务检查点与持久化状态继续处理。
- **流式交互与会话**：通过 SSE 展示回答、工具执行及审批事件，支持会话历史、多轮追问和用户隔离。
- **工程支持**：包含请求限流、身份认证、日志与遥测，以及后端测试、前端测试和离线回放用例。

## 技术栈

| 模块 | 技术 |
| --- | --- |
| Python Agent | Python 3.12+、LangGraph、LangChain；支持 MAF 运行时 |
| 服务接口 | FastAPI、SSE、A2A HTTP |
| 数据与检索 | MySQL 8.4、Redis |
| Web 前端 | Next.js 16、React 19、TypeScript、Tailwind CSS |
| 模型服务 | OpenAI、Azure OpenAI、兼容 OpenAI 的接口 |
| .NET 后端 | .NET 10、ASP.NET Core、Microsoft Agent Framework |
| 开发部署 | Docker Compose、uv、pnpm、pytest、Vitest、Playwright |

## 目录结构

```text
agents/
  python/
    orchestrator/            # 调度入口、业务接口与编排模式
    product_discovery/      # 商品搜索与比较
    order_management/       # 订单与售后工具
    pricing_promotions/     # 价格与促销
    review_sentiment/       # 评价与情感分析
    inventory_fulfillment/  # 库存与配送
    auth_server/            # 可选 OAuth 服务
    shared/                 # Agent 运行时、模型、会话及通用能力
    config/prompts/         # YAML 提示词
    packages/               # MCP 服务包
    workflows/              # MAF 工作流
    tests/                  # 后端测试
    evals/                  # 评测代码及回放夹具
  dotnet/                   # .NET 后端与测试
web/
  src/                      # 页面、组件及接口客户端
  public/                   # 前端静态资源
  e2e/                      # Playwright 测试
docker/mysql/init.sql    # 数据库初始化
scripts/                   # 启动、数据初始化及检查脚本
docker-compose.yml         # Python 完整服务编排
docker-compose.dotnet.yml  # .NET 服务编排
```

本仓库保留应用源码、运行配置、依赖锁文件、测试及必要资源；教程文章、学习笔记、本地环境、日志和构建产物不在上传范围内。

## 从源码启动

安装 Docker Desktop（或 Docker Engine 与 Compose 插件），并准备支持工具调用的模型服务。以下命令在仓库根目录执行。

### Windows PowerShell

```powershell
git clone https://github.com/silent1859/e-commerce-agents.git
cd e-commerce-agents
Copy-Item .env.minimal .env
# 编辑 .env，填写自己的 OPENAI_API_KEY；按需设置 LLM_MODEL、LLM_BASE_URL。
./scripts/dev.ps1
```

### Linux 与 macOS

```bash
git clone https://github.com/silent1859/e-commerce-agents.git
cd e-commerce-agents
cp .env.minimal .env
# 编辑 .env，填写自己的模型配置。
bash scripts/dev.sh
```

启动脚本会从当前源码构建镜像、初始化示例数据并启动服务。访问 [http://localhost:3000](http://localhost:3000)。初始化后的演示用户为 `alice.johnson@gmail.com`，密码为 `customer123`。

`.env.minimal` 提供最小配置，`.env.example` 提供完整配置项。默认 `AGENT_FRAMEWORK=langgraph`；设置为 `maf` 可切换至 MAF 运行时。`LLM_PROVIDER=openai` 时可用 `LLM_BASE_URL` 配置兼容服务地址。

请使用上述源码构建命令运行当前 LangGraph 实现。切换至 .NET 后端可使用 `./scripts/dev.ps1 -Dotnet` 或 `bash scripts/dev.sh --dotnet`。

## MySQL 工作流检查点

LangGraph 的完整工作流状态、父检查点关系、中断和待执行写入均写入 MySQL，复用应用的 `DATABASE_URL` 和异步连接池。`LANGGRAPH_CHECKPOINT_SCHEMA` 默认为 `langgraph`；运行时不再使用 SQLite 或本地状态卷，数据库不可用时会报错。

高金额退货仍在创建退货单之前暂停。恢复时从 MySQL 读取状态，校验用户归属和最新检查点，并通过数据库锁控制并发恢复。数据库备份需同时包含业务审批表及 `langgraph_checkpoints`、`langgraph_writes` 图状态表。

已有旧版暂停任务时，先停止旧工作流写入、备份旧文件及业务数据库，再在 `agents/python` 中执行只读导入：

```bash
uv run python -m shared.migrate_langgraph_sqlite --sqlite /path/to/old/checkpoints.sqlite
```

目标数据库取自 `DATABASE_URL`。导入保留线程、检查点、父关系和待执行写入；相同内容重复导入不重复写入，冲突时整体回滚。旧文件仅作为一次性导入来源，导入工具不修改或删除源文件。验证恢复成功后再切换新版本，不要提前删除旧状态卷。

## 本地开发与测试

Python 开发使用 uv，前端开发使用 pnpm。数据库、Redis 和模型配置需与所运行的功能一致。

```bash
# Python 依赖与测试
cd agents/python
uv sync --all-packages --extra dev
uv run pytest
```

部分后端测试依赖 Docker / testcontainers 或额外的数据库配置；默认测试夹具和 LangGraph 专项测试分别覆盖不同运行时。真实模型评测需要配置模型密钥并产生 API 用量，离线回放用于验证固定输入下的流程。

2026-12-01 的 PostgreSQL 版本历史验证：源码后端回归 873 项通过，3 项真实模型调用测试未运行；发布副本的 LangGraph/检查点专项 38 项通过，使用真实隔离 PostgreSQL，覆盖新连接池恢复、并发审批、旧状态导入及冲突回滚。专项属于回归覆盖范围，不重复相加。

```bash
# 从仓库根目录进入前端
cd web
pnpm install --frozen-lockfile
pnpm dev

# 单元测试与检查
pnpm test
pnpm lint
pnpm exec tsc --noEmit

# 端到端测试需要应用服务已启动，并安装浏览器
pnpm exec playwright install chromium
pnpm exec playwright test
```

## 许可证

采用 [MIT License](LICENSE)。

如需从旧 PostgreSQL 保留订单、会话或审批记录，见 [MySQL 迁移与 BGE 配置](docs/mysql-migration.md)。
