# 从 PostgreSQL 迁移到 MySQL 8.4

Python、.NET 和两个 MCP 服务共享 [MySQL 建表脚本](../docker/mysql/init.sql)。标准 Compose、.NET Compose 和演示 Compose 分别使用独立的 MySQL 数据卷。旧 PostgreSQL 数据卷可以保留用于备份或回滚。

## 全新演示环境

在项目根目录运行下列命令。Windows 也可以运行 `./scripts/dev.ps1`，启动 .NET 后端时加 `-Dotnet`。

```bash
docker compose -f docker-compose.demo.yml up --build
```

后端在 Compose 内使用 `db:3306`。在宿主机上运行应用时使用 `mysql://ecommerce:ecommerce_secret@127.0.0.1:3306/ecommerce_agents`。配置文件中的 `MAF_SESSION_BACKEND` 和 `MAF_CHECKPOINT_BACKEND` 改用 `mysql`。种子程序只自动初始化空库。有业务数据的库会跳过初始化。

## 保留历史数据

| 数据 | 处理方式 |
| --- | --- |
| 用户、商品、购物车、库存、订单、退款 | 保留原 UUID、外键、金额和时间。应用将数据库读写时区设为 UTC。 |
| 会话、消息、运行日志 | 保留消息与会话、运行与事件的关联。PostgreSQL 文本数组写为 MySQL JSON 数组。 |
| 审批和检查点 | 同时复制审批任务、MAF 状态以及项目自定义的 LangGraph 快照和待处理写入。用测试账号验收一个已暂停的真实业务流程。 |
| OAuth | 保留用户密码哈希、客户端注册、令牌摘要和加密的签名私钥。沿用现有 `AUTH_SIGNING_KEY_ENCRYPTION_KEY` 和 OAuth 配置，才能验证旧状态。 |
| 商品检索 | MySQL 自动构建全文索引。使用选定的新模型重新生成商品向量。 |

1. 备份旧 PostgreSQL，并开一个空 MySQL 库。先加载 `docker/mysql/init.sql`。导入和核验期间目标应用保持关闭，演示种子也应在此之前停用。
2. 在项目根目录设置 `LEGACY_DATABASE_URL` 和 `DATABASE_URL`。前者指向旧库的只读账号，后者指向目标 MySQL。命令默认只统计源表并检查目标为空。

   ```bash
   uv run --project agents/python --with asyncpg -m scripts.migrate_postgres_to_mysql
   ```

3. 在隔离环境中演练导入。正式切换前停止旧应用的写入和后台任务，再向新的空目标运行导入命令。导入使用 PostgreSQL 一致性快照和 MySQL 事务。它逐表核对行数，同时核对订单、明细和退款金额汇总。失败时回滚目标库事务。

   ```bash
   uv run --project agents/python --with asyncpg -m scripts.migrate_postgres_to_mysql --apply
   ```

4. 使用一个测试账户验证登录、历史消息、订单详情和审批恢复，生成新向量后再切换服务连接。在新库开始接收写入前，可以通过恢复旧连接回到旧系统。新库已有写入时，回切需要先处理切换后的增量。

脚本面向本仓库的 PostgreSQL 表结构。自定义检查点 schema 可以用 `--langgraph-schema` 指定。已有数据要合并进非空 MySQL 库，或是要缩短停写时间，需要额外设计冲突规则或增量同步方案。

## BGE 与 RRF

商品搜索使用 MySQL 8.4 的 `ngram FULLTEXT` 处理中文和英文。InnoDB 的布尔模式相关度按基于 BM25 和 TF-IDF 的变体实现，与标准 BM25 的分数和排序可能不同。项目用 RRF 融合词法排名和 BGE 向量余弦排名，默认 `k=60`。向量存入 MySQL JSON，并只和同模型的数据比较。语义搜索和相似商品查询将输入向量解析一次，再计算每个商品的精确余弦相似度。部署这项查询优化可直接使用现有表和向量。

### 启动本地 BGE-M3

本地服务沿用 TrailCode 的 Sentence Transformers 推理方式，启动时从磁盘加载 BGE-M3，提供 `GET /health` 和 OpenAI 兼容的 `POST /v1/embeddings`。服务返回 1024 维归一化向量，`uv` 为它创建独立环境。

在项目根目录运行，将 `--model-dir` 设为你电脑上 BGE-M3 的完整模型目录，包含权重、分词器和 Sentence Transformers 配置。

```bash
uv run --script agents/python/product_discovery/bge_server.py --model-dir ".claude/runtime/bge-m3"
```

已安装服务依赖的 Python 环境也可用 `python agents/python/product_discovery/bge_server.py --model-dir "path/to/bge-m3"`。默认自动选择推理设备，可显式指定 `--device cpu` 或 `--device cuda`。服务默认监听 `127.0.0.1:8000`。

如果已有 TrailCode 的模型快照，可以直接使用其 `.codeagent/models/bge-m3-5617a9f61b02` 目录。如果需要下载，可从项目根目录获取 TrailCode 使用的同一版本，权重及分词器约 2.29 GB。

```bash
uvx --from huggingface-hub hf download BAAI/bge-m3 config.json config_sentence_transformers.json modules.json 1_Pooling/config.json sentence_bert_config.json sentencepiece.bpe.model special_tokens_map.json tokenizer.json tokenizer_config.json pytorch_model.bin --revision 5617a9f61b028005a4858fdac845db406aefb181 --local-dir .claude/runtime/bge-m3
```

### 生成商品向量并启用混合检索

宿主机直接运行应用和向量生成器时，在项目根目录的 `.env` 使用以下配置。已有 OpenAI 兼容 BGE 服务也可填入对应地址。

```dotenv
EMBEDDING_BASE_URL=http://127.0.0.1:8000/v1
EMBEDDING_MODEL=BAAI/bge-m3
```

使用 Docker Desktop 运行应用时，将 `.env` 中的 `EMBEDDING_BASE_URL` 设为 `http://host.docker.internal:8000/v1`。本机已验证容器能通过这个地址访问监听在 `127.0.0.1` 的 BGE 服务。宿主机运行生成器时，在该终端把 `EMBEDDING_BASE_URL` 覆盖为 `http://127.0.0.1:8000/v1`。

如需 Bearer 鉴权，给服务和应用配置同一个专用 `EMBEDDING_API_KEY`。服务启动命令的 `uv run` 支持用 `--env-file .env` 读取配置。

服务启动后，从项目根目录对当前 MySQL 商品生成向量。应用启动时读取配置，更新地址或模型名后重启商品发现服务。

```bash
uv run --project agents/python -m scripts.generate_embeddings
```

生成器完成本次编码后才替换该模型的向量。Python 商品搜索在 BGE 请求失败、超时或当前模型尚无商品向量时，会用全文检索返回结果。切换模型后，重新运行生成器即可建立该模型的商品向量。

### 后台同步商品向量

从项目根目录启动独立同步进程，使用与搜索相同的数据库、模型和 Embeddings 配置。宿主机直连 BGE 时，将运行环境的 `EMBEDDING_BASE_URL` 设为 `http://127.0.0.1:8000/v1`。

```bash
uv run --project agents/python -m product_discovery.embedding_sync
```

同步器默认每 10 秒检查一次通过导入新增或修改的在售商品。用 `--once` 执行一轮，或用 `--interval` 调整扫描间隔。已有 MySQL 库在部署搜索代码前应先启动一次同步器，它会给向量表补上 `source_hash` 列。已有向量会在首轮校验并重新编码。

商品描述等编码字段变化后，搜索会跳过已标记为旧版本的向量，后台重新编码后恢复向量召回。BGE 故障后，后续扫描会继续处理待同步商品。下架商品立即退出结果，删除商品时 MySQL 级联移除对应向量。
