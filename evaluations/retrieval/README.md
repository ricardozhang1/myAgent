# 检索评测（M9.1）

固定语料 `parcel-ops-zh-v1` 包含 12 篇虚构寄递文档、23 个问题、17 条预期证据。覆盖中文改述、精确错误码/请求头、跨文档多证据、三组多轮指代、库中没有答案和空知识库。语料里的地址、期限和规则仅用于评测。

评测器通过现有 HTTP 创建独立知识库、导入文本、搜索并删除本次生成的库，不改变产品检索逻辑。使用服务端当前选定的 embedding、分块、索引与所有者检查；不调用聊天模型。模型标签由执行者声明，HTTP 不暴露模型配置，评测器不会自动核实标签。

## 运行

先离线检查样例与预计调用量，无需密钥或服务：

```sh
uv run --locked --group dev \
  --default-index https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple \
  python -m scripts.evaluate_retrieval --describe
```

执行真实质量评测前，在**独立评测环境**启动现有服务：配置隔离 PostgreSQL/Milvus、真实 embedding 和调用者认证，显式迁移至 0006；不需要聊天模型或 checkpoint 初始化。将发给该调用者的原始 token 设置为环境变量 `MYAGENT_TOKEN`，不把 token 放到命令行或报告。

```sh
uv run --locked --group dev \
  --default-index https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple \
  python -m scripts.evaluate_retrieval \
  --base-url http://127.0.0.1:8000 \
  --embedding-label '供应商/模型版本; dimension=实际维度; endpoint=评测端点别名' \
  --evidence-kind real_embedding \
  --k 1 3 5 --warmups 1 --repeats 3 \
  --output data/evaluations/vector-real.json
```

上述命令显式沿用仓库锁文件的清华索引；默认索引不同时，uv 可能要求重新锁定。已有虚拟环境可直接使用 `.venv/bin/python -m scripts.evaluate_retrieval`。

默认串行执行，每题预热一次、计时三次，固定样例预计产生 **104 次 embedding 请求**（12 篇文档 + 23 × 4 次查询），可能产生模型费用。`--warmups 0 --repeats 1` 可缩减为 35 次请求。没有自动重试、替代模型或失败后成功报告。可用 `--dataset` 指定同一格式的数据集，文档/问题 ID、证据引用和原文匹配会先校验。

报告默认写入 Git 忽略的 `data/evaluations/`，记录语料版本/摘要、模型与检索声明标签、K、预热/重复次数、逐题排名/得分/证据命中、分类与总表；不保存 token、服务地址、随机业务 ID 或返回片段全文。新增语料或修改预期时应修改版本；同条件对照还须固定模型版本、维度、端点、应用版本与服务配置，不能仅凭同名标签认定条件一致。后续混合/重排方案用 `--retrieval-label` 明确标记。

## 指标口径

每次实际请求取 `max(K)` 个候选，其他 K 使用同一排名前缀，不分别请求。因此各个 K 的质量指标可对照，耗时对应 `max(K)`，不表示分别使用 K=1/3 时的耗时。

- **Recall@K**：前 K 个片段覆盖的不同预期证据数 / 本题预期证据总数。必须同时匹配本次导入的文档 ID 和证据原文；同一证据出现在多个片段中只计一次。召回正确文档中的无关片段不计命中。
- **MRR@K**：本题前 K 中第一条含预期证据的片段名次的倒数；未找到为 0。多证据题的完整性由 Recall 衡量。先对每次测量计分，再取算术平均；每题重复次数一致。
- **无答案**：不参与 Recall/MRR，值为 `null`，单独记录非空返回率及候选得分；空库另分组。当前搜索没有相关性阈值，有候选不证明语料中存在答案，也不代表 Agent 已给出错误回答。不能把负例的空预期证据当作 Recall=1。
- **多轮指代**：`history` 只记录样例上下文，直接搜索接口仍只发送 `query`。`followup_raw` 测原始追问；`followup_resolved` 是人工补全上下文的独立对照，**不进入主汇总**，也不表示产品已实现查询改写或实际 Agent 多轮测试。
- **耗时**：使用单调时钟测客户端单次搜索请求，包含 query embedding、向量检索、PG 回填及所用传输。报告中位数和最近秩 P95；导入、预热和清理不计时。本机 ASGI 替身不包含真实网络开销，小样本 P95 不是生产性能承诺。

清理使用现有 DELETE 语义：逻辑删除库与文档、删除 Milvus collection，PG 原文仍保留。仅处理本次取得 ID 的库，不扫描其他资源；中途失败也尝试清理全部已创建库。清理失败时命令失败并列出待重试 ID。强制终止进程或创建响应丢失时不能保证自动清理，故使用可丢弃评测环境。

## 当前验证边界

本轮完成可重复运行的评测器、固定样例和真实 PG/Milvus 的确定性 embedding 流程验收。流程结果标为 `deterministic_smoke`，用于核对计分、分类、耗时记录及清理，不作为真实 embedding 的召回质量或是否启用混合检索的依据。真实 embedding 基线待单独执行；M9.2 混合检索、M9.3 reranker 尚未接入。

```sh
.venv/bin/pytest -q tests/test_retrieval_evaluation.py
# 已迁移的可丢弃库；测试会创建/清理随机资源。
MYAGENT_TEST_DATABASE_URL=<独立PG> MYAGENT_TEST_MILVUS_URI=<独立Milvus> \
  .venv/bin/pytest -q tests/test_retrieval_evaluation.py --basetemp=/private/tmp/myagent-eval
```

未设置独立存储时，6 个离线用例执行，1 个真实存储用例跳过。存储用例将完整流程报告保存到 pytest 临时目录中的 `deterministic-storage-smoke.json`。
