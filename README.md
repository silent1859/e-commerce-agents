# E-Commerce Agents

[![Tests](https://github.com/silent1859/e-commerce-agents/actions/workflows/tests.yml/badge.svg)](https://github.com/silent1859/e-commerce-agents/actions/workflows/tests.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)](agents/python/pyproject.toml)
[![LangGraph](https://img.shields.io/badge/Engine-LangGraph-1C3C3C)](docs/langgraph-migration.md)
[![MySQL 8.4](https://img.shields.io/badge/Database-MySQL%208.4-4479A1?logo=mysql&logoColor=white)](docker/mysql/init.sql)
[![Next.js 16](https://img.shields.io/badge/Frontend-Next.js%2016-000000?logo=nextdotjs&logoColor=white)](web/package.json)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

基于 **LangGraph + FastAPI + Next.js + MySQL 8.4 + BGE-M3** 构建的全栈多智能体电商平台。平台将购物导购、购前调研、价格优惠、评价分析、库存核验、订单查询与售后退换货拆分为独立协作的专业智能体，结合 **MySQL 全文检索与本地 BGE-M3 语义向量混合召回（RRF）**、**SSE 流式工具调用时间线** 以及 **可持久化暂停/恢复的人工审批工作流（HITL）**，完整覆盖从对话导购到售后履约的真实电商链路。

> Python 后端默认以 **LangGraph + LangChain** 执行智能体图与业务工作流，兼容 OpenAI、Azure OpenAI 及 DeepSeek / Ollama 等 OpenAI 兼容接口；仓库同时保留 Python MAF 与 .NET 10 实现作为架构对照。

![商城 Agent 的商品推荐演示](docs/images/flow-product-search.png)

---

## 核心功能与演示

| 场景 | 能力说明 |
| --- | --- |
| **自然语言导购与商品推荐** | 输入如「适合长途飞行的头戴式降噪耳机」，编排器路由至商品发现 Agent，执行 MySQL `ngram` 全文 + BGE-M3 语义向量混合检索，流式返回推荐文案与结构化商品卡片。 |
| **多维度购前调研** | 编排器通过 A2A HTTP 协议并行调度评价、库存、历史价格等专业 Agent，汇总为带配送时效与性价比结论的购买建议。 |
| **身份隔离的订单查询与售后** | 顾客仅可查询与操作本人订单；取消订单、退款、改单及高金额退换货进入人工审批队列，管理员审核后从 MySQL 检查点恢复执行。 |
| **全链路执行可视化** | 前端通过 SSE 实时渲染回复增量、商品卡片及 Agent / 工具调用时间线，会话历史与运行日志持久化至 MySQL。 |

<details>
<summary>查看其他界面截图（执行时间线 / 订单查询 / 退货审批）</summary>

| Agent 执行时间线 | 订单查询与物流跟踪 | 售后退换货与审批 |
| :---: | :---: | :---: |
| ![Agent 执行时间线](docs/images/agent-timeline.png) | ![订单查询](docs/images/flow-order-tracking.png) | ![退货审批](docs/images/flow-refund.png) |

</details>

---

## 系统架构

```mermaid
flowchart LR
    Web[Next.js 16 商城前端<br/>:3000] --> API[FastAPI 总编排服务<br/>Orchestrator :8080]
    API -->|A2A HTTP / SSE| Agents[5 个专业智能体<br/>:8081 - :8085]
    API -->|滑动窗口限流| Redis[(Redis 7)]
    API -->|会话 / 审批 / 检查点| DB[(MySQL 8.4)]
    Agents -->|业务查询与混合检索| DB
    Agents -.->|可选 MCP 协议| MCP[FastMCP 服务<br/>:9000 / :9001]
    Agents -->|Query 向量编码| BGE[本地 BGE-M3 服务<br/>:8000]
    Sync[后台向量同步进程] -->|增量扫描与 Hash 校验| DB
    Sync -->|商品向量编码| BGE
```

### 服务与模块划分

| 服务 / 模块 | 默认端口 | 核心职责 | 源码目录 |
| --- | :---: | --- | --- |
| **Web Storefront** | `3000` | 商城首页、商品详情、购物车、对话导购、执行时间线与审批后台 | [web/](web/) |
| **Orchestrator** | `8080` | 统一 API 网关、JWT/OAuth 鉴权、会话管理、SSE 流式输出与多模式编排 | [agents/python/orchestrator/](agents/python/orchestrator/) |
| **Product Discovery** | `8081` | 商品筛选、MySQL + BGE-M3 混合检索、相似商品推荐、商品对比与热门榜 | [agents/python/product_discovery/](agents/python/product_discovery/) |
| **Order Management** | `8082` | 订单列表/详情查询、物流状态、取消/修改订单与退换货退款工具 | [agents/python/order_management/](agents/python/order_management/) |
| **Pricing & Promotions** | `8083` | 优惠券与促销计算、会员折扣及历史价格追踪 | [agents/python/pricing_promotions/](agents/python/pricing_promotions/) |
| **Review Sentiment** | `8084` | 商品评论聚合、情感倾向统计与优缺点提炼 | [agents/python/review_sentiment/](agents/python/review_sentiment/) |
| **Inventory Fulfillment** | `8085` | 实时库存核验、多仓可用性、配送估算与补货申请 | [agents/python/inventory_fulfillment/](agents/python/inventory_fulfillment/) |
| **Auth Server（可选）** | `8090` | 自托管 OAuth2 / RS256 授权服务（`AUTH_MODE=oauth` 时启用） | [agents/python/auth_server/](agents/python/auth_server/) |
| **MCP Servers（可选）** | `9000` / `9001` | 商品与库存 FastMCP 工具服务（`MCP_ENABLED=true` 时启用） | [agents/python/packages/](agents/python/packages/) |

---

## 核心技术亮点

### 1. 基于 LangGraph 的五种可切换协作模式
编排服务支持在运行时按请求切换协作策略（实现见 [orchestrator/modes/langgraph_modes.py](agents/python/orchestrator/modes/langgraph_modes.py)）：
- **`tool`（默认）**：编排 Agent 以工具路由方式按需调用远程 A2A 专业智能体，并实时转发下游 SSE 增量流。
- **`handoff`**：路由节点识别意图后，通过 LangGraph 条件边单次转交对应专业智能体处理并返回。
- **`workflow:pre-purchase`**：购前调研并行图——并行拉取商品评价、库存状态与历史价格，汇总后计算配送方案并输出购买建议。
- **`workflow:return-replace`**：退换货持久化工作流——资格核验 → 高金额人工审批暂停（默认阈值 `$500`）→ 创建退货 → 替代商品推荐 → 会员折扣。通过 `interrupt()`、`Command(resume=...)` 与 `AsyncMySQLSaver` 将图状态持久化至 MySQL，并使用 advisory lock 防止并发重复恢复。
- **`group-chat`**：多视角讨论模式——价格与质量双视角共享记录依次发言，由确定性主持节点收敛输出。

### 2. MySQL 8.4 + 本地 BGE-M3 商品混合检索与增量同步
- **双路召回 + RRF 融合**：词法侧基于 MySQL 8.4 `ngram FULLTEXT` 匹配中英文关键词与型号；语义侧通过本地 Sentence Transformers 启动 `BAAI/bge-m3`（提供 OpenAI 兼容 `/v1/embeddings`，输出 1024 维归一化向量），在 MySQL 内计算精确余弦相似度，并以 **RRF（`k=60`）** 融合排名。
- **降级与版本一致性**：当 BGE 服务超时、故障或当前模型尚未生成向量时，自动降级为全文检索保障可用性；独立同步进程 `product_discovery.embedding_sync` 定时扫描新增与变更商品，基于 `source_hash` 过滤过期向量，写入前校验商品内容一致性。

### 3. 工程级安全护栏、事实核验与人工审批（HITL）
- **多层中间件流水线**（[shared/guardrails/](agents/python/shared/guardrails/)、[shared/grounding/](agents/python/shared/grounding/)）：在 LangGraph 节点中统一接入入站提示注入检测、工具输出防间接注入净化、PII 敏感信息脱敏、输出审核、单次运行成本预算控制与服务端事实核验（核对回复中出现的商品与价格，降低幻觉）。
- **人工审批与权限隔离**：`cancel_order`、`process_refund`、`initiate_return`、`modify_order`、`place_backorder` 等高风险工具默认进入 `hitl_requests` 队列等待管理员审批；工具函数通过 `ContextVars` 强制绑定登录用户身份，严格隔离顾客、卖家与管理员数据边界。
- **限流与可观测性**：Redis 实现聊天接口滑动窗口限流；内置 OpenTelemetry 链路追踪，可对接 Aspire Dashboard 或 Langfuse 查看跨 Agent 调用链。

---

## 技术栈

| 层级 | 技术选型 |
| --- | --- |
| **前端** | Next.js 16、React 19、TypeScript 5、Tailwind CSS 4、Radix UI / shadcn、Recharts、Vitest |
| **后端与智能体** | Python 3.12、FastAPI、LangGraph 1.x、LangChain、Pydantic v2、FastMCP、uv Workspace |
| **数据与检索** | MySQL 8.4（业务表 / `ngram FULLTEXT` / JSON 向量 / 会话与检查点）、Redis 7、BAAI/bge-m3 |
| **认证与观测** | JWT（HS256）/ 自托管 OAuth2（RS256 + JWKS）、OpenTelemetry、Aspire Dashboard |
| **部署与质量** | Docker Compose、pytest + testcontainers、ESLint、GitHub Actions CI |

---

## 快速开始

### 前置依赖
- Docker & Docker Compose
- 一个支持工具调用（Tool Calling）的聊天模型 API（支持 OpenAI、Azure OpenAI、DeepSeek、Ollama 等 OpenAI 兼容服务）

### 1. 克隆项目并配置环境变量

```bash
git clone https://github.com/silent1859/e-commerce-agents.git
cd e-commerce-agents
cp .env.minimal .env
```

> Windows PowerShell 可使用：`Copy-Item .env.minimal .env`

编辑 `.env`，填写模型与密钥（以 OpenAI 兼容接口如 DeepSeek 为例）：

```dotenv
AGENT_FRAMEWORK=langgraph
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat
OPENAI_API_KEY=your-api-key
```

### 2. 启动演示环境

```bash
docker compose -f docker-compose.demo.yml up --build
```

启动完成后访问：
- 商城前端：<http://localhost:3000>
- 编排器 API 文档：<http://localhost:8080/docs>
- Aspire 观测面板：<http://localhost:18888>

内置演示账号（由 `scripts/seed.py` 自动初始化 50 件商品、库存、订单与 20 个账号）：

| 角色 | 邮箱 | 密码 | 说明 |
| --- | --- | --- | --- |
| 顾客（Gold） | `alice.johnson@gmail.com` | `customer123` | 购物咨询、个人订单查询、发起退货 |
| 卖家 | `seller.demo@gmail.com` | `seller123` | 卖家视角与商品/库存管理 |
| 管理员 | `admin.demo@gmail.com` | `admin123` | 审批后台 `/admin/approvals` 审核高风险操作 |

### 3. 启用本地 BGE-M3 混合检索（可选）

默认配置下无需本地模型即可运行全文检索；如需启用本地 BGE-M3 语义召回与 RRF 混合排序：

1. 按 [模型准备步骤](docs/mysql-migration.md#启动本地-bge-m3) 下载 `BAAI/bge-m3` 权重，并在宿主机启动本地 Embedding 服务：
   ```bash
   uv run --script agents/python/product_discovery/bge_server.py --model-dir "path/to/bge-m3"
   ```
2. 在 `.env` 中配置 `EMBEDDING_MODEL=BAAI/bge-m3`：
   - Docker Desktop 容器访问宿主机服务：`EMBEDDING_BASE_URL=http://host.docker.internal:8000/v1`
   - 宿主机运行同步进程时覆盖为：`EMBEDDING_BASE_URL=http://127.0.0.1:8000/v1`
3. 启动商品向量后台同步进程（默认每 10 秒轮询一次，加 `--once` 执行单轮退出）：
   ```bash
   uv run --project agents/python -m product_discovery.embedding_sync
   ```

---

## 开发与测试

**Python 后端与 MCP 包**（部分集成测试通过 `testcontainers` 自动拉起隔离 MySQL）：

```bash
cd agents/python
uv sync --all-packages --extra dev
uv run pytest
```

**Web 前端**：

```bash
cd web
pnpm install --frozen-lockfile
pnpm exec tsc --noEmit
pnpm lint
pnpm test
pnpm build
```

本地演示环境已端到端验证登录与令牌刷新、订单身份隔离、50 件演示商品的 BGE-M3 向量同步、混合检索排序以及 LangGraph `tool` 模式 SSE 流式导购链路，详见 [本地演示验收记录](docs/mysql-migration-discussion.md#本地演示验收)。

---

## 目录结构与源码导读

```text
e-commerce-agents/
├── agents/
│   ├── python/                 # Python 后端（默认 LangGraph 引擎 + MAF 对照实现）
│   │   ├── orchestrator/       # 总编排服务、FastAPI 路由、SSE 与 5 种协作模式
│   │   ├── product_discovery/  # 商品发现 Agent、混合检索、本地 BGE 服务与向量同步
│   │   ├── order_management/   # 订单与售后 Agent
│   │   ├── pricing_promotions/ # 价格与促销 Agent
│   │   ├── review_sentiment/   # 评论情感分析 Agent
│   │   ├── inventory_fulfillment/ # 库存与履约 Agent
│   │   ├── workflows/          # 购前调研并行图、退换货审批图、群聊协作图
│   │   ├── shared/             # LangGraph 运行时、A2A Host、HITL、Guardrails、Grounding
│   │   └── packages/           # 公共 MySQL 驱动（db）与 FastMCP 服务包
│   └── dotnet/                 # .NET 10 对照实现
├── web/                        # Next.js 16 商城与审批管理前端
├── docker/mysql/init.sql       # MySQL 8.4 业务表、ngram 全文索引、会话与检查点表
├── scripts/                    # 种子数据、向量生成、PostgreSQL -> MySQL 迁移脚本
├── docs/                       # 架构、迁移、安全、配置与验收文档
└── 项目实现详解/                # 中文全链路源码导读（16 篇）
```

| 推荐阅读入口 | 说明 |
| --- | --- |
| [项目实现详解 / 源码导读](项目实现详解/README.md) | 沿着一条真实购物请求，系统拆解前端、API、LangGraph、A2A、检索与审批恢复 |
| [LangGraph 迁移说明](docs/langgraph-migration.md) | LangGraph 图执行结构、`AsyncMySQLSaver` 检查点与中断恢复语义 |
| [MySQL 迁移与 BGE 配置](docs/mysql-migration.md) | MySQL 8.4 表结构、旧库导入演练、本地 BGE-M3 与后台同步说明 |
| [本地演示验收记录](docs/mysql-migration-discussion.md#本地演示验收) | 实测检索延迟、容量压测与流式聊天回归记录 |
| [系统架构文档](docs/architecture.md) | 多智能体通信协议与整体分层设计 |

---

## License

本项目采用 [MIT License](LICENSE) 开源协议。
