# 项目介绍与源码导读

**E-Commerce Agents** 是一个基于 **LangGraph + FastAPI + Next.js 16 + MySQL 8.4 + BGE-M3** 实现的多智能体电商平台。平台将真实商城场景中的商品导购、购前调研、价格促销、评论分析、库存核验、订单管理与高风险售后审批拆分为可独立运行、通过 A2A 协议协作的专业智能体，并在前端以流式对话、商品卡片与执行时间线呈现完整推理与工具调用过程。

> Python 后端默认采用 **LangGraph + LangChain** 执行图与检查点引擎，同时保留 Python MAF（`AGENT_FRAMEWORK=maf`）与 .NET 10 实现作为双栈对照。

---

## 一、项目解决什么问题

相比单 Agent + 单提示词的问答 Demo，真实电商业务面临四类核心挑战，本项目围绕这些痛点展开工程实现：

1. **多域职责解耦与协作编排**：商品搜索、订单查询、促销计算、评论情感与库存履约的数据源和权限边界不同。平台将总编排器（Orchestrator）与 5 个专业智能体拆分为独立服务，并通过运行时可切换的 **5 种协作模式**（`tool`、`handoff`、`workflow:pre-purchase`、`workflow:return-replace`、`group-chat`）适配不同复杂度的任务。
2. **中英文商品混合检索与向量一致性**：纯关键词搜索难以覆盖口语化场景需求（如「适合长途飞行的头戴式降噪耳机」），纯向量检索则容易漏掉精确型号。平台结合 **MySQL 8.4 `ngram FULLTEXT`** 与 **本地 `BAAI/bge-m3` 1024 维语义向量**，通过 **RRF（`k=60`）** 融合排序，并配独立后台同步进程按 `source_hash` 增量更新商品向量，同时在模型服务异常时自动降级为全文检索。
3. **高风险操作人工审批与持久化恢复（HITL）**：取消订单、退款、改单、补货及高金额退换货不能由模型静默执行。平台在工具层与 LangGraph 工作流层分别接入人工审批：通过 `interrupt()`、`Command(resume=...)` 与 `AsyncMySQLSaver` 将执行现场落盘至 MySQL，管理员在后台审批后以原顾客身份继续执行，并以 MySQL advisory lock 避免并发重复恢复。
4. **生产级安全护栏、权限隔离与可观测性**：通过 `ContextVars` 强制约束用户角色与订单归属，串联入站注入检测、工具输出净化、PII 脱敏、服务端事实核验（Grounding）与成本预算中间件；使用 Redis 滑动窗口限制聊天频率，并接入 OpenTelemetry 追踪跨 Agent 调用链。

---

## 二、一条真实请求的完整链路

以顾客在商城聊天框输入 **「适合长途飞行的头戴式降噪耳机」** 为例：

```mermaid
sequenceDiagram
    participant U as 顾客浏览器 (Next.js)
    participant O as Orchestrator (FastAPI + LangGraph)
    participant R as Redis
    participant P as Product Discovery (A2A)
    participant B as 本地 BGE-M3
    participant M as MySQL 8.4

    U->>O: POST /api/chat/stream (JWT + 会话 ID)
    O->>R: 滑动窗口限流检查
    O->>M: 读取会话历史与用户上下文
    O->>P: A2A POST /message:stream (附带身份头)
    P->>B: POST /v1/embeddings (生成 1024 维 Query 向量)
    P->>M: ngram FULLTEXT + JSON 精确余弦相似度 + RRF 融合
    P-->>O: 流式返回候选商品与工具步骤
    O->>O: 输出净化 / 事实核验 / 汇总推荐
    O-->>U: SSE 推送 delta、tool_step、商品卡片与结束帧
    O->>M: 持久化消息、Agent 名单与执行步骤
```

其他核心业务链路：
- **购前调研（`workflow:pre-purchase`）**：LangGraph 并行分叉调用评价、库存与历史价格节点，汇合后计算配送时效并生成购买建议。
- **高金额退换货（`workflow:return-replace`）**：资格核验后先触发 `interrupt()` 暂停并写入 `hitl_requests` 与检查点；管理员批准后从断点恢复并依次创建退货、推荐替代品及计算会员折扣，拒绝则安全终止且不产生脏数据。

---

## 三、按请求路径阅读源码详解

本目录共包含 **16 篇源码导读 + 1 份术语速查**，建议按「请求从前端进入 → 编排与工具执行 → 检索与持久化 → 工作流与安全」的顺序阅读：

| 阶段 | 章节目录 | 对应核心代码 |
| --- | --- | --- |
| **全局与入口** | [00-项目全貌与总流程](00-项目全貌与总流程.md) · [01-系统架构与目录边界](01-系统架构与目录边界.md) · [02-前端页面与请求发起](02-前端页面与请求发起.md) · [03-API入口身份与会话](03-API入口身份与会话.md) | `web/src/`、`agents/python/orchestrator/routes/` |
| **Agent 与 A2A** | [04-LangGraph智能体运行图](04-LangGraph智能体运行图.md) · [05-总调度与A2A通信](05-总调度与A2A通信.md) · [06-专业智能体与业务工具](06-专业智能体与业务工具.md) | `agents/python/shared/langgraph_agent.py`、`shared/agent_host.py` |
| **检索与流式渲染** | [07-数据库检索与记忆](07-数据库检索与记忆.md) · [08-流式返回与前端渲染](08-流式返回与前端渲染.md) | `agents/python/product_discovery/`、`docker/mysql/init.sql` |
| **工作流与协作模式** | [09-购买前调研并行图](09-购买前调研并行图.md) · [10-退换货审批与恢复](10-退换货审批与恢复.md) · [11-五种协作模式的区别](11-五种协作模式的区别.md) | `agents/python/workflows/`、`orchestrator/modes/` |
| **安全、运行与扩展** | [12-权限安全与可靠性](12-权限安全与可靠性.md) · [13-配置启动与部署](13-配置启动与部署.md) · [14-测试观测与排错](14-测试观测与排错.md) · [15-完整案例与扩展方法](15-完整案例与扩展方法.md) · [术语与源码速查](术语与源码速查.md) | `agents/python/shared/guardrails/`、`shared/grounding/`、`shared/hitl.py` |

---

## 四、关联文档说明

> 注：部分早期章节仍保留迁移前的 PostgreSQL 示例，当前项目的最新配置、表结构与实测结论请以下列文档为准：

- 快速启动与项目总览：[仓库 README](../README.md)
- MySQL 8.4 表结构、旧库导入与本地 BGE-M3 配置：[MySQL 迁移与配置](../docs/mysql-migration.md)
- LangGraph 执行引擎与检查点恢复语义：[LangGraph 迁移说明](../docs/langgraph-migration.md)
- 本地混合检索压测与聊天链路回归结果：[本地演示验收记录](../docs/mysql-migration-discussion.md#本地演示验收)
