# 商品父子文档与 Redis 旁路缓存

适用于 Python 商品发现服务和商城网关。MySQL 中 products 是父文档，product_embeddings 的每一行是一个子文档。旧版向量允许空序号，以便逐步升级。新写入的序号从 0 起，按商品、模型和序号唯一。

## 上线和重建

先在测试库验证并备份已有数据。停止旧版同步进程，确认 DATABASE_URL、REDIS_URL 和 Embedding 配置指向同一环境。在 agents/python 目录使用项目环境执行以下命令。

```sh
uv run python -m product_discovery.embedding_sync --once
```

同步程序和商品发现服务启动时会在命名锁内检查列和索引。旧库首次运行需要 ALTER 权限。首次扫描会重建缺少分块信息的活跃商品，包括旧版单向量。每件商品的全部子文档编码通过后才加锁、检查原文指纹并在一个事务中替换。失败时旧数据不被部分替换。只读账号应当在升级完成后再启动。所有调用语义搜索的进程都需要使用升级后的表。

日常增量同步使用同一命令去掉 --once，默认每 10 秒扫描一次。修改分块规则后应运行全量脚本 scripts/generate_embeddings.py，保持项目根目录和 agents/python 在 Python 导入路径中。全量脚本只重建活跃商品，失败时返回非零退出码。

```sql
SELECT product_id, embedding_model, COUNT(*) AS stored, MAX(chunk_count) AS expected
FROM product_embeddings
GROUP BY product_id, embedding_model
HAVING COUNT(chunk_index) <> COUNT(*) OR COUNT(*) <> MAX(chunk_count)
    OR MIN(chunk_index) <> 0 OR MAX(chunk_index) <> COUNT(*) - 1;
```

## 检索行为

短商品复用原始文本。长商品按描述和规格拆分，重复商品名、分类及品牌。每块上限为 3072 个 UTF-8 字节，优先在标点或空白处断开。模型服务仍校验实际 Token 数。

语义搜索先按商品去除首尾空格后文本完全相同的子块，保留余弦相似度最高的副本。设去重后的前三个余弦分依次为 s1、s2、s3。动态门槛 T = max(0.70, s1 − 0.10)。向量榜按以下分数降序排列，缺失的项奖励为零。

```text
bonus = min(0.03, 0.30 × max(0, s2 − T) + 0.15 × max(0, s3 − T))
ranking_score = s1 + bonus
```

门槛仅用于第二、三块。第一块即使低于 0.70 也保留。相近但不同的表述仍可能重复加分。参数是初始值，需要用标注查询对比原 Max 基线。MySQL FULLTEXT 仍按商品独立排名。两路各取 max(4 × limit, 20) 个候选，按 RRF 融合，每路贡献 1/(60 + 名次)，最后按评分和商品 ID 破同分。返回的 similarity 是最高原始余弦分，score 是 RRF 分数。仅全文命中时 similarity 为空。相似商品工具仍用归一化子向量的平均方向查询，候选商品保持 Max 聚合。子块增加 MySQL JSON 计算量，此版本没有 ANN 索引。

每次 semantic_search 为返回的 JSON 数组预留 4000 Token，优先保留商品核心字段，再分配剩余空间。单块商品在预算内返回描述和规格。多块商品保留 matched_chunk、chunk_index、chunk_type，额外达标的两块放进 additional_chunks，空间不足时截短最佳块并略去放不下的附加块。仅全文命中时返回描述。核心字段本身超出总预算时减少末尾商品。旧缓存由查询版本 parent-v2 隔离，无需清库。这次仅修改检索，已完成分块的商品无需重新生成向量。

预算按 LangGraph 默认 JSON 序列化和 cl100k_base 估算，不含消息封装、历史对话和其他工具调用。不同模型计数可能不同。Python 镜像构建时缓存词表。本地可在服务使用的同一环境执行以下命令预热，缺少词表时按转义后 JSON 的字节数保守限制。

```sh
uv run python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"
```

## 缓存与一致性

PRODUCT_CACHE_ENABLED 控制商品缓存，独立于聊天限流。PRODUCT_CACHE_NAMESPACE 应按环境隔离，同一环境中的网关、同步进程及商品服务使用相同值。使用单实例 Redis 7。键包含目录版本、查询类型、参数的 SHA-256。目录版本轮换后旧键自然过期。

| 内容 | 基础 TTL |
|---|---:|
| 商城详情，含库存和评价 | 20 秒 |
| 商城列表、Agent 关键词查询 | 60 秒 |
| Agent 商品详情 | 120 秒 |
| Agent 语义检索结果 | 45 秒 |
| 未找到的商品和空结果数组 | 10 秒 |

各项最长增加 20% 随机抖动。超过 512000 字节的结果不缓存。未命中时采用 20 秒租约和二次检查，Lua 校验持有者后回填并释放租约。等待其他请求最长 2 秒，语义搜索 12 秒。超时和 Redis 故障会回源，仍可能出现重复查询。

下单提交后撤销受影响的商城详情及回填租约。种子导入和向量同步写入成功后更新目录版本。外部商品写入方应在事务提交后调用 shared.product_cache.invalidate_catalog()。直接写 SQL、失效通知失败或外部评价变更时，旧结果可保留到 TTL 到期。订单和结算不读取展示缓存。缓存未命中时仍需要 MySQL，此设计不保证数据库宕机时持续提供服务。

## 商品 ID 布隆过滤器

商城详情和 Agent 的 get_product_details 在未命中详情缓存时共享同一个过滤器。列表、关键词和向量查询没有确定的商品 ID，不能用这个过滤器排除请求。开关沿用 PRODUCT_CACHE_ENABLED。使用 Redis 7 的普通位图和 Lua，无需 RedisBloom 模块。

首次未命中或快照过期后，一个请求拿到 10 秒构建租约，扫描 MySQL products 的全部 ID。在本地构建位图后，只有目录版本和租约仍有效时才一次性发布，TTL 为 60 秒。每个 ID 使用 7 个位置，按每件商品 12 位分配，最小 128 字节。Lua 检查到任一位为 0 就返回未找到，不为随机无效 ID 建立空缓存。全部为 1 的请求继续通过原有回源流程核验，误判时保留短期空缓存。

构建中、Redis 故障、扫描超时或商品数超过 100000 时不根据不完整的位图拒绝查询，保留原有缓存回源路径。大目录应改用后台分页构建。新增、删除、批量导入商品后必须在事务提交后调用 invalidate_catalog()，新版本会重建过滤器。绕过失效机制的外部写入可能在快照过期前看不到新商品，旧空缓存也可能保留至自身过期。该机制不能替代接口限流。
