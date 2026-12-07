# E-Commerce Agents

一个面向购物咨询和售后的多智能体商城。用户可以在聊天里描述购物需求、比较商品、查询订单和发起退货。系统通过商品卡片和执行时间线展示推荐结果及工具调用。

![商城 Agent 的商品推荐演示](docs/images/flow-product-search.png)

## 可以做什么

- **在对话里找商品。** 输入「适合长途飞行的头戴式降噪耳机」，商品发现 Agent 可以调用混合检索，结合商品文字和语义向量召回候选。
- **做购买前调研。** 编排器通过 A2A 调用商品、价格、评价和库存等专业 Agent。购前工作流可以并行收集信息，再汇总成购买建议。
- **查订单和处理退货。** 订单查询按登录用户隔离。需要人工审批的退货流程可以暂停，审批后从 MySQL 检查点恢复。
- **查看 Agent 执行过程。** SSE 流式返回回答、商品卡片和工具步骤。会话与执行记录写入 MySQL。

## 架构

```mermaid
flowchart LR
    Web[Next.js 商城] --> API[FastAPI 编排服务]
    API -->|A2A HTTP| Agents[商品、订单、价格、评价、库存 Agent]
    API -->|聊天限流| Redis[Redis]
    API -->|会话、审批、检查点| DB[(MySQL 8.4)]
    Agents -->|业务查询与商品检索| DB
    Agents -->|查询向量| BGE[BGE-M3]
    Sync[后台向量同步] -->|读取商品和写入向量| DB
    Sync -->|商品向量| BGE
```

Python 后端默认使用 **LangGraph + LangChain** 运行智能体和业务工作流。聊天模型支持 OpenAI、Azure OpenAI 和 OpenAI 兼容服务。仓库还保留 Python MAF 与 .NET 10 后端作为对照实现。

商品混合检索在 MySQL 中通过 `ngram FULLTEXT` 获取词法排名，通过 BGE-M3 的 1024 维向量计算精确余弦排名，再用 RRF 融合。后台同步进程会检查新增与编辑过的在售商品，写入前校验商品内容是否仍然一致。聊天记录、Agent 记忆、工作流检查点及商品向量由 MySQL 持久化。Redis 用于聊天接口的滑动窗口限流。

## 本地启动

需要 Docker 与 Compose，以及一个支持工具调用的聊天模型。以下命令在仓库根目录执行。

```bash
git clone https://github.com/silent1859/e-commerce-agents.git
cd e-commerce-agents
cp .env.minimal .env
```

Windows PowerShell 可以用 `Copy-Item .env.minimal .env`。在 `.env` 中设置模型名和对应密钥。如果使用 DeepSeek 或其他 OpenAI 兼容服务，设置 `LLM_PROVIDER=openai`，并填写该服务的 `LLM_BASE_URL` 和 `LLM_MODEL`。

```bash
docker compose -f docker-compose.demo.yml up --build
```

启动后打开 [商城](http://localhost:3000)。本地种子数据包含演示商品、库存和订单，可用 `alice.johnson@gmail.com` / `customer123` 登录演示环境。

### 启用本地 BGE-M3

按[模型准备步骤](docs/mysql-migration.md#启动本地-bge-m3)准备权重，然后在宿主机启动服务。

```bash
uv run --script agents/python/product_discovery/bge_server.py --model-dir "path/to/bge-m3"
```

在 `.env` 中设置 `EMBEDDING_MODEL=BAAI/bge-m3`。Docker Desktop 内的应用使用 `EMBEDDING_BASE_URL=http://host.docker.internal:8000/v1`。宿主机上的同步进程使用 `http://127.0.0.1:8000/v1`，可在其启动终端覆盖该环境变量。

```bash
uv run --project agents/python -m product_discovery.embedding_sync
```

同步进程默认每轮间隔 10 秒。追加 `--once` 可以同步一轮并退出。已有 MySQL 库应先启动一次同步器补齐商品向量的版本列，再部署当前搜索代码。

## 开发与验证

```bash
cd agents/python
uv sync --all-packages --extra dev
uv run pytest
```

部分后端测试使用 Docker 启动隔离 MySQL。前端使用 pnpm，在 `web` 目录执行 `pnpm install --frozen-lockfile`、`pnpm test` 和 `pnpm lint`。

本地演示已验证登录、令牌刷新、订单隔离、50 件演示商品的向量同步及 Agent 聊天推荐路径。[查看验收记录](docs/mysql-migration-discussion.md#本地演示验收)

## 阅读源码

| 入口 | 内容 |
| --- | --- |
| [项目介绍与源码导读](项目实现详解/README.md) | 从一条商城聊天请求读到工具、检索、流式返回和工作流。 |
| [Python 编排服务](agents/python/orchestrator) | HTTP 接口、Agent 调度及工作流模式。 |
| [商品发现 Agent](agents/python/product_discovery) | 商品工具、混合检索、本地 BGE 和后台同步。 |
| [MySQL 初始化](docker/mysql/init.sql) | 商城业务表、全文索引、会话与检查点。 |
| [MySQL 迁移与配置](docs/mysql-migration.md) | 演示库启动、旧库导入、BGE 和同步配置。 |
| [LangGraph 迁移说明](docs/langgraph-migration.md) | 图执行、检查点与中断恢复。 |

采用 [MIT License](LICENSE)。
