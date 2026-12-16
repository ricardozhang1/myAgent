# myAgent 项目规划

更新日期：2026-12-16。当前阶段：**M1–M5、M6.1 认证/归属、M6.2 知识入库审批、M6.3 隔离文件写工具、M6.4 隔离 Python 、M6.5 知识研究子 Agent 与 M6.6 长期记忆与 M6.7 隔离 Shell 已完成；其余 M6 能力仍为候选**。M7 管理接口与 M8 上传解析已完成。

## 后续推进计划（2026-12-16 修订）

2026-12-16 用户确认：服务面向**团队及互联网用户**，**明确需要接入外部系统**，并要求把后续方向写入阶段计划。据此调整优先级：继续以 FastAPI + LangChain HTTP 服务为目标，在检索增强之外，先补齐可观测性、身份与团队权限、互联网部署安全基线，再接入 MCP 外部工具和多实例。M7、M8 已实现；M9.1 评测工具已完成，真实 embedding 基线待执行。

下列 M9.1 真实基线及 M10–M15 均为规划，**尚未实现，也不因本次写入获得实现授权**；按阶段逐个授权后开工，实现遵守现有分层、可信身份、审批与异步执行约定。M12、M13 完成前，服务仍按本机单进程、单 worker 部署，不对互联网开放。

| 顺序 | 阶段 | 范围 | 状态 |
| --- | --- | --- | --- |
| 1 | M7：管理接口 | 知识库、文档、会话的列表与必要编辑/删除 | 已完成 |
| 2 | M8：文件上传与解析 | PDF、DOCX，接入现有知识入库链路 | 已完成 |
| 3 | M9.1：真实检索基线 | 使用实际 embedding 执行既有评测，作为后续增强对照 | 工具已完成，真实基线待执行 |
| 4 | M11：可观测性与用量 | 请求关联 ID、脱敏结构化日志、每轮模型调用/token/耗时、用量查询 | 未开始 |
| 5 | M12：身份与团队权限 | 外部 IdP（OIDC/JWT）、用户与工作空间、角色、知识库共享 | 未开始，待确定 IdP |
| 6 | M13：互联网部署安全基线 | 限流与配额、HTTPS/CORS、审计日志、应用镜像与 CI、滥用防护 | 未开始 |
| 7 | M10：MCP 外部工具 | 首个外部系统的 MCP Client、凭据与授权、审批与审计 | 已确认需要，待确定首个系统；M12 完成后可与 M13 并行 |
| 8 | M14：多实例与后台任务 | 跨进程互斥、审批恢复、长任务执行、多 worker 验证 | 未开始，以 M11–M13 为前提 |
| 9 | M15：Web 前端 | 登录、会话/SSE、审批、知识库与记忆管理 | 未开始，待确定技术栈 |
| 10 | M9.2 / M9.3：检索增强 | 混合检索、reranker | 以真实基线为前提，可与上述阶段并行 |
| 11 | 后续候选 | 会话分叉恢复、索引重建、OCR/网页导入、Wiki、自动记忆提取等 | 按实际需求另行决定 |

排序依据：外部系统接入通常需要按用户授权和审计，团队使用需要身份、配额与可追溯性，因此 M10 排在 M12 之后，M11 为配额与审计提供数据基础。首个外部系统的选型和凭据方案可以提前确定。

### M7：知识库、文档与会话管理

- [x] 补齐本人知识库、库内文档与本人会话的分页列表，明确排序、筛选与返回字段。
- [x] 增加必要的编辑能力：知识库名称、文档元数据、会话名称；本阶段不修改正文，不引入重新索引。
- [x] 补齐知识库与会话删除，复用现有文档删除；明确关联文档/向量、公开历史、checkpoint、审批记录的处理及保留边界。
- [x] 明确执行中和待审批资源的编辑/删除冲突规则，保持现有所有者隔离。

验收：通过 HTTP 完成创建、列表、必要编辑和删除；列表不泄露其他所有者资源，越权与不存在统一处理；删除后资源不可再用于问答或检索，存储清理失败可观察，现有 JSON/SSE 与审批行为回归通过。接口契约已补入规格。

### M8：PDF、Word 上传与解析

- [x] 提供 multipart 上传入口，支持 PDF、DOCX，单文件 10 MiB；锁定 pypdf、python-docx、python-multipart。
- [x] 将解析文本接入现有知识 Service 的分块、embedding、索引和文档状态流程，保留文件来源与 PDF 页标记。
- [x] 明确空文件、损坏/加密文件、不支持格式及无法提取正文的响应；阻塞解析使用线程池，解析与索引共用期限。

验收：使用固定 PDF、Word 样例完成上传、解析、入库、检索和引用；失败不显示为 ready，上传与查询遵守知识库归属。扫描件 OCR、复杂版式和其他格式按解析结果与实际需求另行评估。

### M9：先评测，再增强检索

- [x] M9.1 工具：固定文档、问题与预期证据样例，覆盖中文、精确关键词、多轮指代和无命中；提供 Recall@K、MRR@K 与客户端搜索耗时报告，完成确定性 embedding 的真实 PG/Milvus 流程基线。
- [ ] M9.1 真实质量基线：在独立环境使用实际 embedding 执行同一评测，记录模型版本/维度与配置；不得使用流程替身的分数判断语义质量。
- [ ] M9.2：基于同一组样例实现并对比关键词/向量混合检索，明确融合方式、权限过滤与索引迁移方案。
- [ ] M9.3：单独接入显式配置的 reranker，对比向量、混合、增加重排后的召回与排序质量、延迟及调用成本。

验收：评测可重复运行，增强效果有同条件对照；各项独立验收，以结果决定启用方式，不静默切换或回退模型。流程测试可用替身，真实检索质量必须使用实际 embedding/reranker 单独记录；查询改写在评测显示必要时再决定。

### M10：MCP 外部工具（已确认需要）

- [ ] 确定首个外部系统及实际用例：MCP Server 来源（官方、第三方或自建）、传输方式（stdio / Streamable HTTP）、工具清单，并区分只读与有副作用的工具。
- [ ] 确定凭据模型：服务级凭据，或按用户委托授权（OAuth）。凭据由服务端保存，不进入模型上下文、checkpoint、日志或 SSE。
- [ ] 优先复用官方或已有适配库（如 `langchain-mcp-adapters`，实现时核对锁定版本），通过注入的工具适配接入现有 Agent；按服务端白名单显式登记工具，不因 MCP Server 声明而自动开放全部工具。
- [ ] 副作用工具沿用现有 HITL 审批（原样批准、每轮一次、15 分钟过期、一次消费）；只读工具设置超时与输出上限；外部返回内容按不可信数据处理。
- [ ] 按工作空间/用户配置可用的外部系统（依赖 M12），调用写入审计记录（依赖 M11/M13）。

验收：首个外部系统完成指定用例；未登记的工具和未授权的用户不能调用；超时、取消、外部错误不返回成功；SSE 不泄露工具参数与外部原文。离线测试使用 MCP 替身，真实联调单独记录。本阶段范围为 MCP Client，对外提供 MCP Server 另行决定。

待决策：首个外部系统与用例；凭据归属（服务级或用户级）。

### M11：可观测性与用量

- [ ] 每个请求生成关联 ID，通过响应头返回并贯穿日志；使用 `logging` 结构化输出，不记录密钥、完整提示词、工具正文或知识原文。
- [ ] 每轮记录模型调用次数、输入/输出 token（取模型返回的 usage）、首段耗时、工具耗时与结果状态，经新业务迁移保存到 PG。
- [ ] 提供本人用量查询接口（按时间段汇总）；工作空间与管理员维度在 M12 后补充。
- [ ] 定位真实验收中观察到的普通问答首段约 52 秒延迟的来源（模型、摘要、工具或排队）。

验收：任一轮可按关联 ID 查到耗时与 token；用量统计与实际模型调用一致；日志脱敏检查通过；不引入未使用的指标平台。

待决策：是否接入 LangSmith、OpenTelemetry 等外部平台（涉及数据外发）。

### M12：身份与团队权限

- [ ] 接入外部 IdP，校验 OIDC/JWT 的签名、iss、aud、exp，取稳定用户标识；本项目不自建注册或密码登录。明确现有静态 token 是改为服务账号、迁移期兼容，还是移除。
- [ ] 新增用户、工作空间与成员关系；角色初版建议 owner / admin / member，viewer 按需增加。
- [ ] 资源归属从个人 owner_id 扩展到工作空间：知识库归属工作空间并按角色读写；会话、记忆、沙箱文件默认仍为个人私有。
- [ ] 现有 owner_id 数据迁移为个人工作空间，保证迁移前后访问结果一致；越权仍统一返回 404。
- [ ] Agent 知识工具、研究子 Agent、审批决定继续传播可信身份，按新的权限模型重新校验。

验收：跨工作空间访问和角色不足的操作被拒绝；成员移除后新请求立即失去权限；已有资源迁移前后访问一致；未配置 IdP 时不回退匿名访问。

待决策：IdP 选型（如 Keycloak、Auth0、企业微信、飞书、Google）；是否需要邀请流程；审批人是否允许工作空间管理员，还是仅限会话所有者。

### M13：互联网部署安全基线

- [ ] 按用户/工作空间限流与配额：请求频率、每日模型调用与 token、存储容量、沙箱执行次数，超限返回 429；依赖 M11 用量数据。
- [ ] 部署：应用镜像、反向代理 HTTPS、可信代理头、CORS 白名单，复核请求体与超时边界；密钥由环境或密钥管理服务注入。
- [ ] 审计日志：认证主体、审批决定、写工具执行、外部系统调用、资源删除。
- [ ] 滥用防护：多用户下上传与 Python/Shell 沙箱的资源和并发上限；评估沙箱 Docker daemon 与 API 进程的隔离。
- [ ] CI：ruff、pytest、迁移 upgrade/downgrade、存储集成测试；依赖漏洞扫描；确定 Swagger/OpenAPI 的公网策略。

验收：未认证、超额、跨域请求按契约拒绝；HTTPS 部署下端到端主流程通过；关键操作可审计追溯；CI 默认无需真实密钥。

待决策：部署平台（自有服务器或云）；Swagger 是否对公网开放。

### M14：多实例与后台任务

- [ ] 把进程内会话锁、文档互斥、collection 创建锁改为跨进程机制（如 PG advisory lock），JSON/SSE、审批、删除冲突语义保持不变。
- [ ] 多实例下待审批恢复与启动恢复不重复执行；明确实例崩溃时 running 轮次的处理方式。
- [ ] 大文档入库、长研究任务可选后台执行：任务记录、进度查询、取消；不改变现有同步接口契约。
- [ ] 评估沙箱执行与 API 实例的部署拓扑（如独立执行节点）。

验收：多 worker/多实例并发测试中互斥、审批一次消费与恢复正确；实例故障不产生重复副作用。前提：M11–M13 完成且有实际扩容需求。

### M15：Web 前端

- [ ] 通过 IdP 登录；会话列表、SSE 流式问答与引用展示；审批查看与批准/拒绝；知识库、文档上传与记忆管理。
- [ ] 使用 fetch 消费 POST SSE；未收到终止事件时查询历史，不自动重发。

验收：团队成员无需 curl 即可完成主流程；前端不持有服务端密钥。

待决策：技术栈、是否独立仓库、托管方式。

### 后续候选（按实际需求决定）

- [ ] 会话分叉恢复：从最后完成的 checkpoint 创建新会话，替代 needs_recovery 后只能新建空会话；历史分页与 50 轮上限调整。
- [ ] embedding 索引重建：更换模型后从 PG 原文重建向量并校验后切换。
- [ ] 内容扩展：OCR、网页导入（含 SSRF 防护）、原始文件保存、正文编辑与重新索引、沙箱二进制导出。
- [ ] SSE `Last-Event-ID` 续传；面向合规的全链路删除。
- [ ] Wiki：确定页面、链接、版本及与现有 RAG 的关系。
- [ ] 自动记忆提取：提取候选后由用户确认，确定删除规则；当前继续采用明确保存与审批。

## M9.1 评测工具与流程验收（2026-12-02）

新增固定语料 `evaluations/retrieval/dataset.json`、中文使用/口径说明、`scripts/evaluate_retrieval.py` 与 `tests/test_retrieval_evaluation.py`。12 篇虚构文档、23 个问题、17 条证据；按原文与所属文档判定证据命中，去重后计 Recall。原始多轮追问与人工补全查询分组，补全组不进入主汇总；无答案与空库不参与 Recall/MRR。每次取 max(K)，其他 K 取同一排名前缀；耗时是客户端搜索请求，报告中位数与最近秩 P95。

仅使用已有 HTTP 接口创建/导入/搜索/删除本轮评测库，不改变产品检索、迁移或依赖。失败和清理失败不生成成功报告；沿用逻辑删除与向量清理语义，PG 原文保留，因此使用可丢弃环境。模型与检索标签由执行者声明，不视为服务器配置自动验证。

实际验证：

- `.venv/bin/python -m scripts.evaluate_retrieval --describe`：样例校验通过；默认预热 1 次、计时 3 次，预计 104 次 embedding 请求。
- `.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`：通过（91 个 Python 文件）。默认专项 `.venv/bin/pytest -q tests/test_retrieval_evaluation.py`：**6 passed、1 skipped**；未配置存储时明确跳过集成用例。
- 独立 PostgreSQL 16 / Milvus 2.6.11，随机本机端口 53677 / 53682；`DATABASE_URL=postgresql://postgres@127.0.0.1:53677/myagent_acceptance .venv/bin/alembic upgrade head`：0001–0006 通过。专项配置两项独立存储变量后为 **7 passed（6.98 秒）**。
- 全量 **149 passed、0 skipped、6 warnings（58.83 秒）**；包含已有实时 SSE、审批、认证、上传、Python/Shell 隔离与持久化。IMAGE 为本地已有不可变 ID `sha256:3962c71987ad56a7f7c905f3c79a1ddfd465e0cfec6a6bbae0ceba066bc046ac`，不自动拉取镜像。6 条 warning 为原研究子图 durability 提示。

```sh
MYAGENT_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:53677/myagent_acceptance \
MYAGENT_TEST_MILVUS_URI=http://127.0.0.1:53682 \
MYAGENT_TEST_PYTHON_IMAGE="$IMAGE" MYAGENT_TEST_SHELL_IMAGE="$IMAGE" \
  .venv/bin/pytest -q --basetemp=/private/tmp/myagent-m91-full-pytest
```

另以本机临时 Uvicorn 服务、真实 Bearer 认证、同一隔离 PG/Milvus 和固定字符特征 embedding 执行独立 CLI：`python -m scripts.evaluate_retrieval --base-url <本机临时地址> --embedding-label 'char-bigram-hash64-v1; dimension=64; local-http' --evidence-kind deterministic_smoke --warmups 1 --repeats 3 --output data/evaluations/m91-deterministic-http.json`。104 次确定性 embedding 调用完成，69 条计时样本；主表 16 个正例（排除人工补全组），Recall@1/3/5 为 **0.125 / 0.59375 / 0.78125**，MRR@1/3/5 为 **0.125 / 0.34375 / 0.384375**，搜索中位数 **16.58 ms**、P95 **22.25 ms**（max K=5）。3 个库中无答案问题的非空返回率 100%，空库为 0%；两库均完成逻辑删除和向量清理。报告保存于 Git 忽略目录。

新增用例覆盖错文档/无关片段不计命中、重复证据、多证据分母、K 截断/首个相关排名、样例引用校验、负例 null、预热/重复、人工补全分组、导入/搜索/范围/清理失败，以及真实 PG/Milvus 评测后库不可见且 collection 已删除。

最终 `git diff --check`、Markdown 围栏与报告 JSON 校验通过。`uv run --locked --offline --group dev --default-index https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple --cache-dir /private/tmp/myagent-uv-cache python -m scripts.evaluate_retrieval --describe` 通过；首次未传现有索引时 uv 报需更新锁文件，未修改锁文件，使用说明已对齐索引。

Python 3.13.3；本轮仅用 `char-bigram-hash64-v1` 替身验收流程，以上分数不是语义质量基线。未调用真实聊天/embedding 模型、未验证 Python 3.12；真实 embedding 基线待单独执行，M9.2/M9.3 未实现。临时测试容器及匿名卷已清理，原容器保留。保留既有 M7/M8 工作，未提交或推送，未操作业务数据库。

## M8 实现与验收（2026-12-02）

已完成 PDF/DOCX multipart 上传、线程解析与现有文本入库链路复用。新增 UploadDocumentRequest、KnowledgeService.import_upload、独立知识解析模块及 tests/test_uploads.py；Router 映射错误，Controller 校验文件名/参数，Service 验证归属并协调解析/索引，Repo/Model/Agent 不变。source 默认使用去目录后的文件名，PDF 正文保留页标记，DOCX 按顺序提取段落和普通表格。不保存二进制原件，没有新迁移或 Agent 写工具。

实际验证：

- `.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`：通过（89 个 Python 文件）；`git diff --check`、Markdown 围栏检查通过。
- `uv lock --check --offline --default-index https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple --cache-dir /private/tmp/myagent-uv-cache`：通过。新增锁定 pypdf 7.2.0、python-docx 1.2.0、python-multipart 0.0.34 和传递依赖 lxml 6.2.1，原有包版本与仓库镜像索引保持。
- 独立 PostgreSQL 16 / Milvus 2.6.11，端口 52481 / 52482；`DATABASE_URL=postgresql://postgres@127.0.0.1:52481/myagent_acceptance .venv/bin/alembic upgrade head`：0001–0006 通过，仅迁移本轮可丢弃数据库。
- 完整回归 **142 passed、0 skipped、7 warnings（51.36 秒）**，包含新增 20 项上传用例。命令如下，IMAGE 为本机已有 python:3.13-slim 的完整不可变 ID `sha256:3962c71987ad56a7f7c905f3c79a1ddfd465e0cfec6a6bbae0ceba066bc046ac`，未自动拉取镜像：

```sh
MYAGENT_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:52481/myagent_acceptance \
MYAGENT_TEST_MILVUS_URI=http://127.0.0.1:52482 \
MYAGENT_TEST_PYTHON_IMAGE="$IMAGE" MYAGENT_TEST_SHELL_IMAGE="$IMAGE" .venv/bin/pytest -q
```

上传专项覆盖实际 PDF/DOCX 提取与表格顺序、来源/文件名、Bearer 和所有者拒绝、参数/额外字段、损坏/加密/空白文件、文件/无长度请求体/页数/正文/ZIP 展开超限；解析线程超时/取消后不交接索引、在途阻止整库删除；真实 PG/Milvus 入库、检索、官方 Agent 图引用，以及索引超时的 failed/document_id 和稳定 chunk ID 显式重试。全量同时回归已有实时 SSE、审批、管理、Python/Shell 隔离与存储链路。

7 条 warning 中 6 条为已有研究子图 durability 提示；另有一次 BaseSubprocessTransport 析构时 Event loop is closed 的 PytestUnraisableExceptionWarning。针对真实 Python/Shell 用例开启该 warning 为 error 后复验：**2 passed、无警告（7.11 秒）**；未复现、未改动相邻 Runner 或屏蔽警告，不将本次记录视为该清理警告已根治。

本次 Python 3.13.3，聊天和 embedding 使用确定性替身，未消费真实模型额度，未评估真实语义质量、OCR 或复杂版式，也未验证 Python 3.12。解析在线程中执行，取消不强制终止第三方解析，资源检查不构成硬内存隔离。README、规格、架构和开发入口已同步；测试容器及匿名卷已清理，原业务容器保留。保留原有 M7 改动，未提交、推送或修改部署方数据库。下一步为 M9.1 检索评测基线。

## M7 实现与验收（2026-12-02）

已完成知识库/文档/会话分页字面查询、知识库与会话改名、文档 title/source 编辑、会话和知识库逻辑删除。采用现有各层业务模块；新增 0006、HTTP 管理专项 tests/test_management.py。文档正文不在本阶段编辑；删除保留 PG 原文、历史、审批和官方 checkpoint，整库清理派生 Milvus collection。规格、架构、开发入口和 README 已同步。

实际验证：

- `.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`：通过（87 个 Python 文件）；`git diff --check` 通过。
- 本轮独立 PostgreSQL 16 / Milvus 2.6.11 上执行 `DATABASE_URL=<独立 PG> .venv/bin/alembic upgrade head`，成功升级至 0006。
- `MYAGENT_TEST_DATABASE_URL=<独立 PG> MYAGENT_TEST_MILVUS_URI=<独立 Milvus> .venv/bin/pytest -q`：**118 passed、4 skipped**。新增 5 项管理用例；跳过项为未显式提供可信 Docker 执行镜像的专项，保留 6 条原 LangGraph 子图 durability 警告。
- 管理用例验证参数/认证、分页/字面查询、所有者隔离、名称与元数据更新、JSON/SSE 删除后拒绝、running/pending 冲突、引用会话阻止整库删除、在途导入冲突、清理失败可观察与重试、实际 collection 消失、PG 原文保留，以及真实官方图执行后的历史/checkpoint 在新连接池/saver 中保留但 HTTP 不可见。
- 同一可丢弃测试库执行 `alembic downgrade 0005` 再 `alembic upgrade head`：通过；未对业务数据库迁移。初次受限沙箱测试因本机监听端口权限失败；获得执行权限后的上述结果才计为通过。

本轮聊天/embedding 使用确定性替身，未调用真实模型，未重复 Python/Shell Docker 执行隔离验收。测试容器及匿名卷验收后清理；保留用户原有规划改动，未提交或推送。部署需显式迁移到 0006；仍只支持单进程单 worker。M8 上传解析为后续阶段，MCP 仍按具体外部工具需求启动。

## Milvus / Docker 同进程输出污染修复（2026-12-02）

用户要求继续修复上一轮的组合失败。根因是宿主将 Docker CLI stderr 合并到工具结果管道，gRPC fork 诊断也随之进入数据。PythonRunner 固定引导程序改为容器内 `os.dup2(1, 2)` 合并脚本输出，Docker CLI stderr 继承服务日志；Shell exec 沿用容器描述符。没有字符串过滤、全局日志屏蔽、额外依赖、close_fds 放宽或容器权限变更。

新增真实集成用例 `test_docker_output_with_active_milvus[python/shell]`：保持 Milvus 客户端活跃，运行分别向 stdout/stderr 写入 OUT/ERR 的脚本，严格断言完整结果等于 OUTERR，并再次查询 Milvus。保留宿主合并行为时实测 1 passed / 1 failed，Shell 结果包含 gRPC fork 诊断；将合并移至容器后完整回归通过。

使用独立临时 PostgreSQL 17、Milvus 2.6.11，端口分别 54948、54949；业务迁移 0001–0005 通过。实际验证命令：

```sh
DATABASE_URL=postgresql://postgres@127.0.0.1:54948/myagent_acceptance .venv/bin/alembic upgrade head
MYAGENT_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:54948/myagent_acceptance \
MYAGENT_TEST_MILVUS_URI=http://127.0.0.1:54949 \
MYAGENT_TEST_SHELL_IMAGE="$IMAGE" MYAGENT_TEST_PYTHON_IMAGE="$IMAGE" .venv/bin/pytest -q
```

IMAGE 为本机已有 `sha256:fd0f71887cde3d48ca3d8c502a12ca21b8aa87d23df9b9720f76252003dc17c4`。单进程结果 **117 passed、0 skipped、6 warnings**（46.71 秒）。包含真实 Docker 的隔离、错误、超量、超时与取消，以及全部 PG/Milvus 集成。6 条 warning 为既有研究子 Agent durability 提示。Ruff、格式及 `git diff --check` 通过；规格、架构和开发验证入口已同步。

本次实际 Python 为 **3.13.11**，grpcio **1.85.4**；历史记录中的 Python 3.13.3 不作为本次环境信息。模型与 embedding 为替身，未验证真实模型质量或 Python 3.12。宿主诊断日志可能仍出现，但不再作为工具结果传给模型。临时容器及匿名卷已清理，未接触业务存储，未提交或推送。上一节的同进程组合输出限制已由本节修复与验证取代。

## PostgreSQL / Milvus 全量存储集成复验（2026-12-02）

用户要求继续执行，补齐上一轮因缺少独立 Milvus 而跳过的 13 项。使用新建临时 PostgreSQL 17、Milvus 2.6.11，PG 随机端口 62990、Milvus 62999；未连接部署方存储，未拉取镜像。PG 显式迁移 0001–0005 后运行全部用例。

首次同时配置 PG、Milvus 和两种 Docker 测试镜像运行 `.venv/bin/pytest -q`，结果 **113 passed、2 failed、6 warnings**（44.09 秒），无跳过。两个失败为真实 Python/Shell Docker 输出断言：宿主 gRPC 的 `FD from fork parent still in poll list` 诊断文本混入捕获输出，容器预期输出仍在。未过滤诊断文本、放宽断言或调整产品配置。

分进程复验命令：

```sh
MYAGENT_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:62990/myagent_acceptance \
MYAGENT_TEST_MILVUS_URI=http://127.0.0.1:62999 \
.venv/bin/pytest -q -k 'not test_real_docker_python and not test_real_docker_shell'

MYAGENT_TEST_SHELL_IMAGE="$IMAGE" MYAGENT_TEST_PYTHON_IMAGE="$IMAGE" \
.venv/bin/pytest -q tests/test_python_execution.py::test_real_docker_python \
tests/test_shell_execution.py::test_real_docker_shell
```

IMAGE 为已有 `sha256:fd0f71887cde3d48ca3d8c502a12ca21b8aa87d23df9b9720f76252003dc17c4`。结果分别为 **113 passed、2 deselected、6 warnings**（36.08 秒）及 **2 passed**（8.50 秒）。真实存储覆盖健康就绪、官方 checkpoint、会话重建、知识索引/检索/删除及失败边界、归属、RAG 引用、上下文压缩、知识入库审批与长期记忆/Shell 审批恢复；聊天及 embedding 均为确定性替身。6 条 warning 为既有研究子 Agent durability 提示。

已知限制：macOS / Python 3.13.3 中 Milvus gRPC 初始化与 Docker 子进程共存存在输出污染，尚未修复，不能宣称单进程全量通过或真实服务组合输出纯净性已验收。下一项明确工作是修复并回归此组合问题。没有真实模型或语义检索质量评估。本轮仅更新验收文档；Ruff、格式及 `git diff --check` 通过，临时 PG/Milvus 容器和匿名卷已清理，原业务容器保留，未提交或推送。

## M6.6 / M6.7：补齐 PostgreSQL 集成验收（2026-12-02）

用户选择补齐长期记忆、Shell 审批的真实存储验收。本次仅增强测试，不修改产品行为、依赖或迁移。

### 长期记忆

强化已有真实 PG 用例：关闭原连接池后重建 MemoryService，验证读取、搜索、所有者隔离及固定 ID 复用；pending 审批在新连接池、官方 saver、图和 Service 中调用启动恢复后批准/拒绝。批准后的固定 memory_id 可在新会话经真实 Agent 工具读取，删除后再次查询返回无记忆。默认不使用真实模型。

### Shell 审批

新增三个真实 PG 用例，分别覆盖批准、拒绝和过期。原连接池关闭后从持久化 pending 中断恢复，批准执行一次，拒绝/过期不执行；再次关闭并重建资源，重复决定仍返回 409（过期为 410），不重放工具，公开历史仅包含最终成功轮次。SSE 不包含命令或工具原始输出。

PG 审批用例使用 RecordingRunner 计数验证执行次数；真实 Docker 隔离由同次回归的既有 Shell/Python 专项独立验证，不将两者描述为单个真实容器跨重启执行用例。重建通过 HTTP 测试装配创建新连接池、saver、图和 Service，非实际杀进程重启。

### 验证结果

本机独立临时 PostgreSQL 17 容器，数据库 myagent_acceptance，使用随机本机端口 49270；未连接业务 PostgreSQL/Milvus，未拉取镜像。先执行 `DATABASE_URL=postgresql://postgres@127.0.0.1:49270/myagent_acceptance .venv/bin/alembic upgrade head`，0001–0005 全部通过。

完整回归命令（IMAGE 为本机已有可信沙箱完整镜像 ID，非自动选择）：

```sh
MYAGENT_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:49270/myagent_acceptance \
MYAGENT_TEST_SHELL_IMAGE="$IMAGE" MYAGENT_TEST_PYTHON_IMAGE="$IMAGE" .venv/bin/pytest -q
```

实际 IMAGE 为 `sha256:fd0f71887cde3d48ca3d8c502a12ca21b8aa87d23df9b9720f76252003dc17c4`。结果 **102 passed、13 skipped、6 warnings**（16.38 秒）。13 项因未配置独立 Milvus 跳过，6 条为既有研究子 Agent durability 警告。初次专项为 16 passed / 1 failed：过期测试仅回写 expires_at 违反 expires_at > created_at 约束；修正测试数据为创建 16 分钟前、到期 1 分钟前后，全量通过，未放宽断言或修改产品。

Ruff、格式检查和 `git diff --check` 通过。验收后删除本次临时 PG 容器及其匿名卷。没有真实模型调用，未承诺多进程并发或副作用恰好一次；未提交或推送。

## M6.7：经审批的隔离 Shell（2026-12-02）

用户确认采用建议：经审批在一次性禁网容器执行 Shell，读取本人文本副本并返回输出。验收：原样批准前不执行，拒绝/重复决定/过期或 checkpoint 不匹配不能执行；输入所有者、路径与摘要核验；命令及工具原始输出不投影到 SSE；失败、超量、超时和取消清理容器。

新增 ShellExecution、ShellService、ShellRunner 与 run_shell 工具，core 通过独立 SHELL_SANDBOX_IMAGE 注入。复用官方 HITL、现有审批接口和 action JSONB、单轮一次提案及剩余预算。ShellRunner 复用 PythonRunner 的容器约束与输入副本，引导后 exec /bin/sh；镜像必须含 Python3 与 /bin/sh，无宿主 Shell 回退、挂载或联网，不自动拉取镜像。结果仅 stdout/stderr，持久化仍需后续文件写审批，无新依赖或迁移。

真实持续输出用例观察到 PythonRunner 在取消后 process.wait 等待未消费管道而卡住；修复为终止后 communicate 排空管道，Python 专项与全量回归均通过。

实际验证：

- `MYAGENT_TEST_SHELL_IMAGE=<本地可信镜像完整ID> MYAGENT_TEST_PYTHON_IMAGE=<同一镜像ID> .venv/bin/pytest -q`：**90 passed、22 skipped、6 warnings**（15.28 秒）。Shell 新增 6 项，包含官方图 HTTP/SSE 批准/拒绝与重复决定、过期/checkpoint 绑定、输入归属/摘要/路径、真实 Docker。Docker 验证管道处理 UTF-8 文本、UID、无宿主目录/socket/模型密钥、只读根目录、禁网、非零退出、持续输出超量、超时/取消，最后确认无 myagent-python- 测试容器。
- `.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`：通过，85 个 Python 文件；`git diff --check` 通过。

验证使用本机已有 wechatopenai/weknora-sandbox 完整镜像 ID，不拉取镜像、不访问部署方业务存储。22 个存储集成用例因未配置独立 PG/Milvus 跳过；6 条警告为既有子 Agent durability 提示。聊天模型为确定性替身，未验证真实模型命令规划质量或本次 Shell 的真实 PG 重建恢复。部署配置未启用；仍单进程单 worker、现有迁移 head 0005。保留已有改动，未提交或推送。

## M6.6：明确记忆与写入审批（2026-12-02）

用户要求新增长期记忆模块，并选择“明确记忆＋写入审批”。验收：所有者明确保存偏好与事实，跨会话读取；HTTP CRUD/分页字面查询；Agent 原样提案审批前不写、批准/拒绝/过期/重复决定；可信 owner 隔离；删除后后续查询不可见，说明历史/checkpoint/审批副本边界。无自动提取、语义索引或子 Agent 记忆授权。

按既有分层新增 memory Controller/Router/Service/Repo/Model/View，core 注入，Agent 使用 remember/recall_memories 可调用适配。0005 增加独立 memories 表；审批沿用 action JSONB 与 document_id 预分配 memory_id。没有新依赖或配置，不修改部署库，不提交或推送。

实际验证：

- `MYAGENT_TEST_DATABASE_URL=<本轮独立 PostgreSQL> .venv/bin/pytest -q`：**92 passed、14 skipped**（10.57 秒）。新增 tests/test_memories.py 共 8 项，覆盖真实 HTTP SSE/官方图暂停、批准/拒绝、到期、重复决定与隐私；HTTP 输入、查询/分页、查看/删除、双用户隔离和真实 Bearer 拒绝；跨会话读取及删除后再次读取。
- 独立 PostgreSQL 17 上 `DATABASE_URL=<本轮独立 PG> .venv/bin/alembic upgrade head`：0001–0005 全部成功；`downgrade 0004` → `upgrade head`：成功。新增 PG 专项验证记忆持久化、字面查询（含 %_）、固定 ID 复用，以及 pending 审批在全新连接池/saver/图/Service 中批准/拒绝与重复决定。
- `.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`（81 个文件）、`git diff --check`：通过。

聊天为确定性替身，未消费真实模型额度，未评估提取/读取遵循质量。14 个跳过项需要独立 Milvus 或 Python 沙箱镜像；已有子 Agent 的 6 条 LangGraph UserWarning 保留，未屏蔽。本次初次受限沙箱实时 HTTP 测试因端口权限失败，在允许本机端口环境完整重跑通过。临时 PG 使用本机已有镜像、不拉取镜像，验收后删除本轮容器与匿名卷；不访问本地业务数据。

部署需显式迁移至 0005。删除只撤回记忆表数据，不清除历史、checkpoint、审批快照、备份或在途模型上下文；批准保存可能先于最终问答成功，应查询结果而非盲目重发。Shell、扩容和检索质量增强仍待具体需求。

## M6.5：知识研究子 Agent（2026-12-02）

用户选择子 Agent，并确认首个任务为知识研究与资料整理。采用官方 create_agent + 工具封装模式，research_knowledge 只传任务，不传父消息历史；每次独立消息，无子图 checkpoint，无递归委派。仅登记 search_knowledge/read_document，复用可信 owner_id、会话知识范围和知识 Service。主子 Agent 使用同一模型与本轮 context，模型调用计入原 20 次预算，执行受原 120 秒期限与取消控制；研究证据进入原 evidence，最终引用和历史继续由 SessionService 校验和提交。无新增 HTTP 接口、依赖、迁移或配置。

SSE 只公开 research_knowledge 开始/完成，研究员消息按官方 lc_agent_name 过滤；任务参数、检索正文和中间报告不投影到事件。最终报告最长 20000 字符，拒绝未知引用、空结果和工具错误。错误沿现有 HTTP/SSE 契约失败，不回退成功。

验证：`.venv/bin/pytest -q`：**78 passed、20 skipped**（7.55 秒）；新增 7 项测试覆盖真实 HTTP SSE 隐私、引用/历史、独立消息、范围拒绝、伪造引用、主子共享预算、超时与取消/锁释放。`.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`（72 文件）通过。未配置独立 PG/Milvus 和 Docker 专项镜像，因此相关用例跳过；未调用真实模型，未验证新增委派在真实 PG 上的保存与审批后恢复。

当前 LangGraph 的无 checkpoint 子图继承父 sync 持久化模式会触发缺失 future 异常，调用时显式指定 durability="async" 避免；依赖因此产生 6 条“无 checkpointer 时 durability 无效果”的 UserWarning，未屏蔽。未修改依赖或访问私有配置。未提交、推送，原有改动保留。

## M6.4：隔离 Python 与文件处理（2026-12-02）

用户确认运行 Python 脚本和文件处理，采用隔离执行。验收：原样审批前不执行，拒绝和重复决定不执行；指定本人文本输入文件并核对摘要；一次性禁网容器、非 root、只读根目录、不挂载宿主数据、资源和输出限制；成功结果返回模型，超时/取消/超量清理容器。复用官方 HITL、既有审批接口和本轮预算，无迁移。文件处理采用临时副本，结果 print 返回，持久化沿用下一轮文件写审批。服务端固定镜像 ID，未配置不登记，无宿主回退。

验证：`MYAGENT_TEST_PYTHON_IMAGE=sha256:<本机已有镜像ID> .venv/bin/pytest -q`：**72 passed、19 skipped**（9.67 秒）。19 项跳过为未配置独立 PG/Milvus；未使用本地业务存储替代测试库。新增 HTTP 官方图审批批准/拒绝、SSE 不投影脚本与输出、重复决定；业务输入所有者/摘要/路径边界；真实 Docker 验证文本求和、UID、根目录只读、无宿主路径/socket/模型密钥、禁网、脚本异常、输出超量、超时、取消和无遗留容器。使用已有 wechatopenai/weknora-sandbox 镜像的完整本地 ID，容器 Python 3.12.16，未拉取镜像。聊天均为脚本替身，未消费真实模型额度；新增审批未单独验证真实 PG 重建。

`.venv/bin/ruff check .`、`.venv/bin/ruff format --check .` 和 `git diff --check` 通过。初次测试的模型替身缺少 target/content 必填字段已修正；本机 SSE 端口限制后在允许本机端口环境重跑完整回归。新增实现/配置/README/规格/架构/计划均已同步；未启用本地部署配置、未提交或推送，保留原有修改。任意 Shell 接口、二进制文件导出与长期运行任务仍未实现。

## M6.3：经审批的隔离文件写工具（2026-12-02）

用户选择先实现其他写工具或 Shell，并要求参考本地 WeKnora。本轮落实其他写工具：参考 sandbox_write.go 的 overwrite/append 与输出约束、service_file.go 的审批和原文件保护，增加 write_sandbox_file 与 read_sandbox_file。Shell、脚本执行和文件删除继续待实现，不将整个候选项标为完成。

验收行为：未批准不写；所有者原样批准或拒绝；每轮一个写提案；一次消费；覆盖/追加检查 expected_sha256；专用 FILE_OUTPUT_ROOT 按所有者隔离，仅单层普通文本文件；拒绝路径穿越、链接、隐藏/凭据文件；输出正文不进入 SSE 工具事件。复用现有官方 HITL、审批查看/HTTP resume 和 action JSONB，无新迁移。文件写入与最终问答非原子，失败不能自动重放。

验证：`.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`；允许本机临时端口执行 `.venv/bin/pytest -q`，**68 passed、19 skipped**。本轮新增 test_file_write.py，包含真实图 HTTP 批准/拒绝与重复决定、真实 HTTP SSE 隐私与重建图/Service 的审批恢复、文件摘要/追加/所有者隔离/链接与大小边界。重建恢复使用持久化替身；未配置独立 PG/Milvus，19 个存储集成测试跳过，未调用真实模型，未自动启用部署目录。既有部署文件与 uv.lock 修改保留，未提交或推送。

## 本地端到端验收（2026-12-02，已通过）

### 有效凭据与真实链路验收

用户提供新密钥并要求继续后，更新本地被忽略的 .env 中聊天/embedding 密钥，保持 600 权限；.env.client 仍为 600。原配置模型无需切换：deepseek-ai/DeepSeek-V4-Flash 最小聊天成功，Qwen/Qwen3-Embedding-8B 返回 4096 维向量，与配置一致。此前单独验证的 Qwen/Qwen3-VL-Embedding-8B 也返回 4096 维，本轮应用继续使用原文本 embedding 模型。

执行临时脚本 `.venv/bin/python /private/tmp/myagent_e2e.py`，通过 127.0.0.1:18000 单 worker uvicorn、真实 SiliconFlow 聊天/embedding、PostgreSQL 17、官方 checkpoint 和 Milvus 2.6.11 完成以下验收：

- 就绪检查三项 ok；普通问答 SSE start → 多段 delta → done，公开历史保存两条消息。首段约 52.16 秒到达，总计 54.40 秒。
- Agent 真实生成文本知识提案，JSON 返回 202；所有者查看 pending 审批。批准前固定 document_id 查询 404，公开历史为空，未提前写入。
- 批准后 SSE 工具执行并以 done 结束，首段约 4.11 秒，总计 6.07 秒；重复批准返回 409。文档状态 ready，真实向量检索命中同一文档。
- 后续真实 Agent 知识问答调用检索工具，SSE 以 done 结束，首段约 37.34 秒，总计 39.09 秒；返回 1 条引用，与公开历史一致。
- 停止临时 HTTP 服务后，以新进程和应用生命周期重建连接池/图/saver，通过 HTTP ASGITransport 查询历史与文档。历史保留 4 条消息、文档仍 ready，回答包含发布时刻、负责人、备份要求和引用。

临时 HTTP 服务已停止，存储容器保持运行；保留本轮两项会话、一项验收知识库及文档供核对。脚本在临时目录，凭据与会话全文未写入仓库。此次是本地真实模型/存储链路验收，不代表全面语义质量或性能评估；普通问答首段延迟较高，未修改超时或添加重试。本轮没有产品代码改动，不重复上一轮已通过的 64 passed / 19 skipped 回归。此前 401 阻塞已解除；其他候选 M6 能力仍待具体需求。

### 继续验收与配置隔离修复（2026-12-02）

用户追加要求核查聊天与 embedding 密钥：应用实际读取值均与本地 .env 对应项一致，无同名进程环境覆盖、无首尾空白，两客户端使用同一密钥。地址均为 https://api.siliconflow.cn/v1，Bearer 认证方式与官方文档一致。绕过 LangChain，直接通过 HTTPX 请求 GET /models、POST /chat/completions、POST /embeddings，三项均返回 401、code 30014、Token is invalid.，无重定向；再用项目 SDK 工厂调用聊天与 embedding，均为认证异常 401。确认当前配置的密钥被该端点拒绝，尚不能认定凭据有效；未修改或输出密钥。

再次使用当前本地配置进行最小真实聊天与 embedding 请求，两者仍返回 401（AuthenticationError），未切换模型，真实问答、审批和检索验收继续受阻，尚未确认真实向量维度。

已定位上次四项默认测试失败：单独运行 Settings(_env_file=None) 无配置；导入 pymilvus 后，其 settings 模块的 load_dotenv() 将仓库 .env 注入 os.environ，使后续 Settings 从环境读取本地部署参数。新增 tests/conftest.py，在测试收集前设置 python-dotenv 官方 PYTHON_DOTENV_DISABLED 开关，阻止依赖的隐式加载；保留 Settings 显式 dotenv 文件读取和环境优先测试，不改变应用配置或原断言。

修复后允许本机临时 HTTP 端口执行 `.venv/bin/pytest -q`：**64 passed、19 skipped**（6.13 秒）；未配置隔离测试存储，集成用例跳过，未将本地业务存储用作集成测试库。`.venv/bin/ruff check .`、`.venv/bin/ruff format --check .` 通过（61 个文件）。初次受限沙箱回归的端口权限失败不计为通过。下一步需有效模型凭据，随后继续真实问答与知识入库审批验收；其余候选 M6 能力未展开。

继续执行部署准备后的真实问答/审批验收。使用临时单 worker HTTP 服务（127.0.0.1:18000），真实 PostgreSQL、checkpoint、Milvus 就绪检查全部 ok，创建会话成功。首轮真实聊天 SSE 返回 start → error（upstream_failed），未产生 delta/done。以相同客户端配置分别做最小聊天和 embedding 调用，均返回 401 `Token is invalid`：聊天模型 deepseek-ai/DeepSeek-V4-Flash，embedding 为 Qwen/Qwen3-Embedding-8B。用户随后提供密钥，已更新本地 .env 中聊天与 embedding 配置并保持权限 600；核对实际读取值与本地一致、无进程环境覆盖后，最小聊天及 embedding 调用仍均为 401 `Token is invalid`。需在 SiliconFlow 控制台确认密钥状态或提供新建的有效密钥后继续，未切换模型。

本轮未进入知识提案、批准、入库、真实检索和引用验收，4096 维真实输出仍未确认。未创建验收知识库或文档；保留首轮失败会话（needs_recovery），不作为成功历史。临时 HTTP 服务已停止，存储保持原状。验收脚本仅放临时目录，未将凭据或会话全文写入仓库。

检查：`.venv/bin/ruff check .` 与 `.venv/bin/ruff format --check .` 通过（60 个文件）。允许本机端口后 `.venv/bin/pytest -q` 得到 60 passed、19 skipped、4 failed；失败为 test_auth_unconfigured_and_openapi、test_models_require_explicit_configuration、test_health_without_storage_or_model_keys、test_knowledge_validation_and_bounded_stream，均表现为预期无配置的 Settings(_env_file=None) 仍获得本地配置。清除子进程对应环境变量、改从临时目录执行均复现，原因尚未确认，未修改断言或应用实现。初次沙箱执行因禁止本机端口中止，不计为通过。下一步先修复有效模型凭据，再继续真实端到端验收；默认测试的配置隔离问题需另行定位。

## 本地部署准备（2026-12-02）

用户授权先执行基础环境准备。检查本机 Docker 镜像后，使用已有 `postgres:17-alpine` 与 `milvusdb/milvus:v2.6.11`，新增 `compose.yaml` 和内嵌 etcd 配置；创建 myagent 专属容器、网络和持久卷，不复用其他项目数据。端口仅绑定 127.0.0.1：PostgreSQL 55432、Milvus 19530/9091。Milvus 采用官方 standalone 内嵌 etcd/本地存储配置，无需额外 MinIO。

本地被 Git 忽略的 `.env` 配置 SiliconFlow `/v1`、指定聊天/embedding 模型、4096 维 embedding、随机数据库密码及 token 摘要映射，启用仓库运行时技能；原始客户端 token 单独保存在 `.env.client`，两文件权限均为 600。Reranker 模型名仅保留在本地配置，当前应用不读取或调用。

实际验证：`uv sync --locked --group migration` 成功；`docker compose up -d --wait --wait-timeout 150` 两容器 healthy；通过 Python 从 Settings 向子进程传入 DATABASE_URL 执行 `.venv/bin/alembic upgrade head`、`alembic current`，结果为 `0004 (head)`；`.venv/bin/python -m scripts.init_checkpoint` 成功。真实应用生命周期配合 HTTPX ASGITransport 验证 `/health`、`/health/ready` 均为 200，postgres/checkpoint/milvus 均为 ok；未认证创建会话 401，使用本地 token 创建会话 201。验证保留一项空会话，无模型请求。

本轮未调用真实聊天、embedding 或 reranker API，4096 维按模型规格配置、尚未通过真实输出确认；未执行完整回归或第二步端到端问答/审批验收。存储容器保持运行，HTTP 服务按 README 单 worker 命令启动。既有 uv.lock 修改保留，未提交或推送。

M4 已完成固定会话知识范围、Agent 搜索/邻近补读和引用持久化。用户已确认并完成 M5 技能/压缩、M6.1 认证/归属；随后确认 M6.2 Agent 文本知识入库审批，本次实现暂停、所有者决定、过期与持久化恢复。下列未勾选任务均未实现。已确认使用 FastAPI + LangChain、PostgreSQL 业务数据库、Milvus RAG 向量数据库。架构按最新约定分层：Router 管路由，Controller 只校验参数，Service 管业务并调用独立 Agent 与 Repo，Repo 管简单存储操作，Model 只定义数据结构；所有新增逻辑必须遵守。

## 本次规划调整

| 项目 | 原规划 | 调整后 |
| --- | --- | --- |
| Agent 参考 | LangChain 教程 | 增加 WeKnora 的会话装配、工具式检索、原文补读和引用流程；循环仍用 `create_agent` |
| 会话存储 | 首版进程内，持久化为候选 | M2 使用 PostgreSQL 业务表和官方异步 PostgreSQL checkpointer |
| PG 表设计 | 只约定数据归属 | 参考 WeKnora，明确五张业务表的字段、约束、状态与迁移验收；checkpoint 由官方维护 |
| 首版业务方向 | 工作区文件问答 | 建议以知识库问答为主线；保留通用对话和原有受限文件工具 |
| RAG | 不在首版范围 | M3 建立知识入库与 Milvus 检索，M4 接入 Agent |
| 问答流式返回 | SSE 为候选 M5 | 用户确认必需，前移到 M2；M4 在完成结果中加入有效知识引用 |
| 扩展 | M3–M5 候选 | 技能/压缩保留候选 M5；审批/子 Agent/长期记忆保留候选 M6 |

主线顺序：**M1 → M2 → M3 → M4**。M2 是包含 SSE 问答的可独立验收会话里程碑；建议首版完整目标为 M4 的持久化 Agentic RAG，SSE 为必选能力。具体接口见[项目规格](specification.md)，参考源码与存储边界见[分层架构](architecture.md)。

## PostgreSQL 表设计规划

状态：2026-11-29 静态核对本地 WeKnora 后确定的首版设计，已接入 Alembic，M2 的 `0001` 和 M3 的 `0002` 已在隔离 PostgreSQL 验证；五张业务表均已实现，未连接部署方业务数据库。业务表共五张：`sessions`、`turns`、`knowledge_bases`、`documents`、`chunks`；分 M2、M3 实现，M4 补齐引用与会话知识库范围的行为。

### WeKnora 参考与本项目取舍

已阅读 WeKnora 的 [PG 初始化迁移](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/migrations/versioned/000000_init.up.sql)及当前实体：[Session](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/types/session.go)、[Message](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/types/message.go)、[KnowledgeBase](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/types/knowledgebase.go)、[Knowledge](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/types/knowledge.go)、[Chunk](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/types/chunk.go)。初始化 SQL 不是其当前全部结构，因此同时核对了后续相关迁移与查询实现。

| WeKnora 设计 | 本项目采用方式 |
| --- | --- |
| `sessions` 与 `messages` 分表；消息含 `request_id`、角色、引用和完成标记 | 保留会话与执行结果分离；一次请求的一问一答放入一条 `turns`，用状态区分执行中、成功和失败，生成公开消息列表 |
| `messages.knowledge_references` 使用 JSON；另有 `agent_steps` 等执行信息 | `turns.citations` 使用 JSONB 保存公开引用；完整工具协议与图状态由官方 checkpointer 保存 |
| `knowledge_bases` 保存分块配置及 embedding 模型关联 | 保存服务端选定的 embedding 身份、维度、分块和索引配置；当前模型由服务端配置，不增加模型管理表 |
| `knowledges` 保存文档归属、来源、处理/启用状态和失败原因 | 对应 `documents`，直接保存文本原文，按现有接口用一个 `status` 管理索引和删除生命周期 |
| `chunks` 保存文档归属、正文、顺序、位置及前后片段关联 | 保留稳定 ID、正文和顺序；相邻片段按同文档的 `chunk_index` 查询，首版不另存前后指针、位置偏移或父子分块 |
| 多租户、文件解析、FAQ、图谱、附件、记忆等扩展字段和表 | 当前首版按单用户文本问答范围设计；这些能力在各自获得授权后另行设计 |

索引参考 [000106 会话消息排序索引](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/migrations/versioned/000106_messages_session_created_index.up.sql)、[000100 分块索引精简](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/migrations/versioned/000100_chunks_index_diet.up.sql)及[分块邻居查询](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/application/repository/chunk.go)：根据本项目实际查询建立联合索引，唯一约束已经覆盖的前缀查询不重复建索引。

### 五张业务表的字段与约束

M6.2 在首版五张业务表之外新增 knowledge_approvals（0004），并增加 awaiting_approval 状态。审批表通过 turn_id 关联会话，一轮一项，保存不可编辑提案、原生中断标识、固定 document_id、预算/证据快照、有效期与决定审计。

M6.1 补充：0003 为 sessions 与 knowledge_bases 增加可空 owner_id UUID；原文档/片段通过知识库继承归属。旧行保持 NULL 隔离状态，只有运维可显式分配。没有新增账户表或对旧资源的自动授权。

业务主键统一为服务端生成的 PostgreSQL `UUID`，无需照搬 WeKnora 的字符串 UUID 或 `uuid-ossp` 扩展；时间使用 `TIMESTAMPTZ`。关系字段使用外键，默认限制物理删除；当前文档删除采用状态变更。字段默认必填，以下标注“可空”的除外。分阶段通过版本化业务迁移创建，存储读写归 Repo，业务校验与事务边界归 Service，数据结构归 Model。

**`sessions`：会话与执行入口（M2）**

| 字段 | 类型与规则 |
| --- | --- |
| `id` | UUID，主键，对外为 `session_id` |
| `thread_id` | TEXT，唯一、非空，服务端生成，用于官方 checkpoint |
| `status` | TEXT，`active / needs_recovery`，默认 `active` |
| `knowledge_base_ids` | UUID 数组，默认空数组表示通用对话；M2 保持为空，M4 创建会话时固定 |
| `owner_id` | M6.1/0003：可空 UUID；新会话由 Service 写入可信主体，NULL 旧资源不可访问 |
| `created_at`、`updated_at` | TIMESTAMPTZ，服务端维护 |

数组元素不具备数据库外键约束，M4 由 Service 校验知识库存在、允许访问及索引配置可用，并去重后通过 Repo 保存；首版没有知识库删除或会话范围修改接口。每次知识工具调用仍须复核范围与文档状态。当前无需会话与知识库关联表；引入权限管理或知识库生命周期接口时再评估。

**`turns`：每轮执行状态与公开历史（M2，引用在 M4 启用）**

| 字段 | 类型与规则 |
| --- | --- |
| `id` | UUID，主键，作为内部轮次关联标识 |
| `session_id` | UUID，外键 → `sessions.id` |
| `turn_no` | INTEGER，从 1 递增；`UNIQUE(session_id, turn_no)` |
| `status` | TEXT，`running / completed / failed` |
| `user_content` | TEXT，本轮新增用户文本 |
| `answer` | TEXT，可空，仅成功后保存最终公开回答 |
| `citations` | JSONB 数组，默认 `[]`，保存与响应一致的引用条目 |
| `error_code` | TEXT，可空，失败时保存领域错误码 |
| `started_at`、`finished_at` | TIMESTAMPTZ；`finished_at` 可空，终态必须填写 |

每轮先保存 `running`；官方 checkpoint 写入结束后，在同一业务事务中保存回答、引用并改为 `completed`。失败记录 `failed`，并在业务事务中将会话改为 `needs_recovery`；中断也归为失败，以错误码区分。启动时处理遗留 `running`。这不构成与官方 checkpoint 的跨连接原子提交。

只将 `completed` 投影为用户/助手两条公开消息，按 `turn_no` 排序；不额外建立完整 `messages`、工具调用或引用关联表。`citations` 包含引用序号、知识库/文档/chunk ID、title、source，与接口返回保持一致；它是历史快照，不因文档逻辑删除而清空，也不承担恢复 Agent 上下文的职责。

**`knowledge_bases`：知识库与固定索引配置（M3）**

| 字段 | 类型与规则 |
| --- | --- |
| `id` | UUID，主键，对外为 `knowledge_base_id` |
| `name` | VARCHAR(200)，非空白；首版不要求名称唯一 |
| `embedding_identity` | JSONB 对象，记录供应商、模型名及可指定的模型版本等非敏感身份，不保存密钥 |
| `embedding_dimension` | INTEGER，正整数，需与实际向量维度一致 |
| `chunking_config` | JSONB 对象，记录 splitter、分块大小、重叠及必要参数 |
| `index_config` | JSONB 对象，记录 Milvus collection、距离度量和实际使用的索引/可见性配置，不保存连接凭据 |
| `index_version` | INTEGER，正整数，首版为 1，用于关联当前配置与向量 |
| `created_at`、`updated_at` | TIMESTAMPTZ，服务端维护 |

配置由服务端选定，创建后固定，重试复用；首版没有在线修改模型或切换索引接口。模型升级与重建按实际需求另行实现，不能只改模型名或版本号就复用旧向量。

**`documents`：原始文本与索引/删除状态（M3）**

| 字段 | 类型与规则 |
| --- | --- |
| `id` | UUID，主键，对外为 `document_id` |
| `knowledge_base_id` | UUID，外键 → `knowledge_bases.id` |
| `title`、`source` | VARCHAR(200)；`source` 是来源标签，不触发 URL 抓取或文件读取 |
| `content` | TEXT，保存导入原文；首版不支持在线编辑 |
| `status` | TEXT，`indexing / ready / failed / deleting / delete_failed / deleted` |
| `index_version` | INTEGER，固定到本次入库使用的知识库配置版本 |
| `error_code`、`error_message` | TEXT，可空；只保存脱敏错误码和说明，重试成功后清空 |
| `created_at`、`updated_at` | TIMESTAMPTZ，服务端维护 |

主要转换为 `indexing → ready / failed`、`failed → indexing`，以及可删除状态到 `deleting → deleted / delete_failed`；`delete_failed` 可再次进入 `deleting`。同文档索引和删除互斥，活动操作期间冲突返回 409。启动时将遗留 `indexing` 改为 `failed`，将遗留 `deleting` 改为 `delete_failed`。

只有 PG 中 `ready` 且索引版本匹配的文档可参与搜索或原文补读。标记 `deleting` 后立即停止提供知识；只有 Milvus 清理成功才改为 `deleted`。保留 PG 原文和 chunks 符合当前逻辑删除契约，不额外增加一套 `deleted_at` 可见性规则。

**`chunks`：可回查的检索片段（M3）**

| 字段 | 类型与规则 |
| --- | --- |
| `id` | UUID，主键，首次分块时生成，失败重试复用；字符串形式作为 Milvus 向量主键 |
| `document_id` | UUID，外键 → `documents.id` |
| `chunk_index` | INTEGER，从 0 递增；`UNIQUE(document_id, chunk_index)` |
| `content` | TEXT，分块正文，用于召回后回填和邻近片段读取 |
| `index_version` | INTEGER，与所属文档的索引版本一致，由 Service 校验、Repo 写入 |

知识库归属通过 `documents` 获取，PG 不额外冗余 `knowledge_base_id`。检索有效状态以文档为准，首版不增加分块独立启用、编辑或重试状态。分块保存后内容、顺序、ID 和版本固定，重试读取已有 chunks；不同导入请求创建不同文档，不做内容去重。

### 查询、约束与双库存储

- 基础关系为 `sessions 1:N turns`、`knowledge_bases 1:N documents`、`documents 1:N chunks`。状态值、非空和正整数/非负序号使用 `NOT NULL`、`CHECK` 等约束；JSONB 限定预期的对象/数组形状。业务状态转换和跨表版本一致性由 Service 在调用 Repo 写入前校验。
- 历史查询使用 `turns(session_id, turn_no)` 唯一索引，按 `completed` 筛选后排序；同文档分块查询和邻近补读使用 `chunks(document_id, chunk_index)` 唯一索引。首版不再增加仅 `session_id` 或 `document_id` 的重复索引。
- `documents(knowledge_base_id)` 建立普通索引，用于知识库范围查询。启动扫描遗留状态先用现有表查询，不提前建立只有状态列的索引；新增索引须对应实际查询和数据量。
- Milvus 保存 chunk ID、向量、`knowledge_base_id`、`document_id`、`index_version`。召回后按稳定 ID 从 PG 取 chunks，关联文档校验知识库范围、`ready` 与版本，再回填原文。PG 不建立 embedding 向量表或 pgvector 索引。
- PG 保存文档/chunks 与状态，Milvus 是可重建索引；跨库失败按既有索引重试与删除状态处理，不引入任务队列、CDC、分布式事务或自动补偿平台。

### 官方 checkpoint 与迁移安排

完整 Agent 状态采用 `AsyncPostgresSaver`。[已核对的官方迁移定义](https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint-postgres/langgraph/checkpoint/postgres/base.py)包含 `checkpoints`、`checkpoint_blobs`、`checkpoint_writes`、`checkpoint_migrations`；用途分别是状态快照、通道数据、中间写入及迁移版本。使用[官方初始化机制](https://reference.langchain.com/python/langgraph.checkpoint.postgres/aio/AsyncPostgresSaver/setup)，M1 已核对锁定版本；业务迁移不复制其 DDL，也不对其字段自行加业务外键。

| 阶段 | 存储交付与验收 |
| --- | --- |
| M1 | Alembic 独立迁移环境、异步 PG 连接、官方 checkpoint 初始化与隔离存储基线已验证；业务表版本仍为空 |
| M2 | 迁移 `sessions`、`turns` 并初始化官方 checkpoint；验证唯一/外键/状态约束、已完成历史查询、重启续聊和遗留运行中轮次阻断 |
| M3 | 迁移 `knowledge_bases`、`documents`、`chunks`；验证稳定 ID 重试、配置/版本一致性、PG 原文回填、逻辑删除和 Milvus 清理失败后的显式重试 |
| M4 | 使用现有表启用固定知识库范围和引用保存；验证范围不被工具参数扩大、历史引用与原响应一致，无需增加业务表 |

业务迁移版本由 Alembic 的 `alembic_version` 管理，其元数据表不计入五张业务表，也不复用 `checkpoint_migrations`。已接入 `alembic.ini`、`migrations/env.py`、revision 模板、独立 `migration` 依赖组及 M2 的 `0001`；具体操作见[数据库迁移流程](development.md#数据库迁移)。M2 的两张会话表已在隔离 PG 建表与验收，M3 三张知识表已由 `0002` 创建。

## M0：项目初始化与规划（已完成）

- [x] 安装并阅读 `avoid-overkill`，静态梳理 LangChain 教程。
- [x] 建立 `AGENTS.md`、开发规范、MVC 空目录、项目元数据、忽略规则与编辑器约定。
- [x] 初始化本地 Git 仓库，不创建提交或远程仓库。
- [x] 形成规格、架构与阶段规划，并检查初始化目录和文档。
- [x] 静态阅读 WeKnora 的 Agent 执行、工具登记、历史、知识搜索、原文读取、引用事件及 Milvus 实现。
- [x] 将 PostgreSQL、Milvus 和 Agentic RAG 纳入规格、架构及主线阶段，同步 README 与验证要求。
- [x] 参考 WeKnora 的 PG 迁移、当前实体及查询，完成五张业务表的字段、约束、状态和分阶段迁移规划。
- [x] 将高内聚、低耦合纳入强制约定；早期 MVC 内的业务划分已由最新分层规则替代。
- [x] 按最新要求明确 Router、Controller、Service、Agent、Repo、Model 的边界；同步文档、项目描述与各层占位目录，所有新增逻辑必须遵守。
- [x] 将 SSE 问答确认为 M2 必选需求，定义事件、错误、断连与持久化后完成契约，并同步架构与验收计划；尚未实现接口。

交付范围：规范与规划。没有应用或测试代码，应用依赖未安装，HTTP、数据库和真实模型未联调。

## M1：HTTP 与存储基线（已完成）

目标：建立遵守最新分层规则的最小应用，确认后续 PostgreSQL 和 Milvus 接入方式。

任务：

- [x] 按用户确认采用可配置的 OpenAI 兼容聊天接口，embedding 模型、地址和维度独立配置；实际模型由部署方选择，不预设供应商或模型名。Reranker 保留候选。
- [x] 核对 Python 3.12+ 与 FastAPI、Uvicorn、Pydantic Settings、LangChain、LangGraph、模型适配包的兼容版本，用 uv 锁定依赖；FastAPI 版本须支持原生 SSE，聊天模型适配包须支持异步文本流。
- [x] 接入 Alembic + psycopg 3 迁移组件，建立配置、迁移环境、upgrade/downgrade 模板及独立依赖组；业务表 revision 仍为空，版本表使用 `alembic_version`。
- [x] 接入异步 PostgreSQL 业务连接与 `langgraph-checkpoint-postgres`，验证官方初始化；业务表迁移与 checkpoint 的初始化分开管理。
- [x] 采用 PyMilvus 官方 `AsyncMilvusClient`，验证与 Milvus 2.6.11 的连接、过滤、Strong 写入可见性和删除；已用异步 SDK，无需引入 `langchain-milvus` 或线程池。
- [x] 以生命周期管理连接，提供脱敏 `.env.example` 和本地单 worker 启动说明；明确外部数据库地址或本地部署方式，不硬编码真实凭据。
- [x] 实现 `/health` 与 `/health/ready`，建立 pytest / HTTPX / pytest-asyncio / Ruff 基线。

验收：

- `/health` 无需模型密钥即可返回进程存活；`/health/ready` 对当前启用能力所需的存储执行有界检查，缺失时返回 503，不调用收费模型。
- PG 连接及迁移、Milvus 连接及最小 collection 操作在隔离数据中分别验证；不把替身测试称为数据库联调。
- 导入模块不请求网络；Controller 只校验请求参数，Router 只适配 HTTP；Service 编排 Agent/Repo，Repo 保持简单，Model 只定义数据结构，View 只做响应表达。Service、Agent、Repo、Model 均不依赖 HTTP 层。
- 未选择的依赖、Milvus 版本和实际数据库连接结果如实记录，不提前宣称就绪。

## M2：持久化 Agent 会话闭环（已完成）

目标：完成跨重启保留的多轮会话、受限只读工具与 SSE 流式问答，保留 JSON 完整结果接口。

任务：

- [x] 使用 `create_agent`、`@tool` 与官方异步执行/流接口（`ainvoke` / `astream`）；提示词、工具选择与执行封装在独立 Agent 模块，由会话 Service 调用，复用官方调用预算机制。
- [x] 实现创建会话、发送消息与查询公开历史，保存服务器生成的 session/thread 映射。
- [x] 实现 `POST /api/v1/sessions/{session_id}/messages/stream`；复用官方异步流和 FastAPI 原生 SSE，提供 `start`、`delta`、`tool`、`done`、`error` 事件，与 JSON 接口共享会话业务流程。
- [x] 实现开流前 HTTP 错误、开流后错误事件、断连取消、有界资源清理及持久化后唯一完成事件；首版不提供自动重连或事件重放。
- [x] 用 PostgreSQL 保存会话、轮次状态与公开结果，用 `AsyncPostgresSaver` 保存完整 Agent 状态；每轮只提交新增消息。
- [x] 按上述 PostgreSQL 表设计迁移 `sessions`、`turns`，验证 session/thread 唯一映射、轮次序号唯一与失败状态；查询公开历史只读取 `completed` 轮次。
- [x] 保留工作区 `read_file`、`glob` 的受限只读能力；为 M4 的知识库范围留出明确领域字段，不提前实现检索工具。
- [x] 实现同会话执行冲突、输入/调用预算、总超时及失败会话阻断；启动时识别上次进程遗留的运行中轮次。
- [x] 以脚本化模型驱动真实 Agent 图，再单独验证 PG 持久化与进程重建后的会话续聊。

验收：

- 同会话多轮保留上下文，不同会话隔离；同会话并发返回 409。
- SSE 在模型尚未完成时即可收到公开文本增量或真实工具进度，不能等待整轮结束后拆分最终回答模拟流式；JSON/SSE 共用同会话锁与执行限制。
- 协议符合 UTF-8 SSE 分帧与 JSON 转义；多次模型/工具往返不把中间文本混为最终回答，流中不泄露 reasoning、工具参数或工具全文。
- 已完成会话在服务重建后仍能查询并继续对话；初版仍限定单进程、单 worker。
- 失败、取消或进程中断留下的未完成轮次不显示为成功，相关会话标记为 `needs_recovery`，拒绝继续发送并提示创建新会话。
- checkpoint 保存和公开结果提交全部成功后才返回 JSON 成功或 SSE `done`；连接可写时只发送一个终止事件，流中错误发送 `error` 后不再发送 `done`。不自动重发用户消息，也不承诺未完成任务自动恢复。
- 预检失败保留标准 HTTP 错误，开流后不靠 HTTP 200 表示成功；提交前断连取消未完成执行并清理资源，提交后 `done` 未送达保留已完成结果。无终止事件的 EOF 视为结果未知，客户端可查询公开历史。
- 文件工具权限、预算与错误映射符合规格；错误路径释放进程内执行锁。

## M3：知识入库与 Milvus 检索

目标：通过 HTTP 导入文本，建立可独立验证的 RAG 数据链路。

任务：

- [x] 实现知识库创建、文本/Markdown 内容导入、文档状态查询、失败索引重试与文档删除；初版不处理 PDF、OCR、网页抓取或任意服务器文件路径。
- [x] PG 保存知识库、文档原文、chunk、embedding 配置与索引状态；分块优先使用官方 splitter。
- [x] 按上述 PostgreSQL 表设计迁移 `knowledge_bases`、`documents`、`chunks`，验证外键、分块顺序唯一、固定配置和索引/删除状态；与 Milvus 主键及版本保持一致。
- [x] 计算 embedding，以稳定 chunk ID 写入 Milvus；保存知识库/文档/索引版本字段，服务端构造检索过滤条件。
- [x] 实现直接检索接口：query embedding → Milvus 召回 → PG 校验状态并回填原文与来源。
- [x] 明确 PG/Milvus 分步写入的状态转换、超时、失败重试、删除可见性和残留向量清理。
- [x] 使用隔离 PG/Milvus 和确定性 embedding 验证真实存储链路；真实 embedding 的检索质量单独记录。

验收：

- 导入后只有索引成功且通过可见性检查的文档进入 `ready`；索引失败可查询原因并显式重试。
- 同一文档重试不产生重复 chunk/向量；维度或模型不兼容时明确失败，不混用 embedding 空间。
- 检索只返回指定知识库内的可用文档，结果包含可回查的 document/chunk ID、原文与来源。
- 删除在 PG 标记后立即停止召回；Milvus 清理失败保持可重试状态，不能返回删除完成。
- 存储不可用、索引失败与成功但无命中可以区分；超时和进程中断不会遗留永久 `indexing` 状态。

## M4：Agentic RAG 与可追溯引用（已完成）

目标：借鉴 WeKnora，形成“模型选择搜索 → 读取证据 → 必要时补读 → 生成带引用回答”的闭环。

任务：

- [x] 会话创建时验证并固定知识库范围，将可用知识库摘要通过可信运行时上下文提供给 Agent。
- [x] 在 Agent 模块登记 `search_knowledge` 和 `read_document` 只读工具，通过注入的可调用对象复用 M3 知识 Service，避免 Agent 反向导入 Service；禁止模型扩展知识库权限或自行执行写入。
- [x] 由 `create_agent` 完成模型/工具往返和自然结束，不移植 Go 的手写 ReAct 引擎或自建 EventBus。
- [x] 收集本轮工具实际提供的证据，校验回答中的引用标识，生成 JSON 响应及 SSE `done.citations`，保存公开回答及引用；不将未校验的增量文本视为成功结果。
- [x] 启用 `sessions.knowledge_base_ids` 与 `turns.citations` 的持久化行为，验证固定范围及历史引用；沿用五张业务表。
- [x] 用确定性模型与检索替身验证搜索、补读、引用和多轮行为；在真实 PG/Milvus 上执行集成验证，真实模型另记。

验收：

- Agent 能调用知识检索并基于返回片段回答，必要时通过 `read_document` 补读邻近 chunk；原文补读仍受会话范围限制。
- `citations` 只能来自本轮实际读取且范围有效的证据；未知或伪造引用不作为成功的引用结果返回。
- SSE 增量中的引用标记属于预览，只有校验并持久化后的 `done` 携带最终回答与有效引用；无效引用在开流后产生 `error`，不发送 `done` 或写入成功历史。
- 无命中时明确证据不足，不伪造来源；工具失败、预算耗尽和超时按失败处理。
- PG 中保存的公开历史与响应一致，不泄露内部推理、工具参数、完整工具输出或凭据。

M1–M4 完成后才验收建议的 Agent / RAG 首版；完成某个前置阶段不代表后续能力已经交付。

## M5：技能与上下文能力（已完成）

用户已明确授权两项均实现：

- [x] 运行时技能：可信目录、摘要与 `load_skill`，与开发助手 skill 分开管理。
- [x] 上下文压缩：采用官方适用 middleware，明确阈值、保留窗口和工具调用配对；压缩 checkpoint 不改变已保存的公开对话。

验收：选定能力可通过 HTTP 观察；压缩后保留任务约束与必要证据。

## M6：权限扩展、审批与高级 Agent（M6.1–M6.7 已完成，其余候选）

- [x] M6.1：调用者认证、会话归属和知识库访问控制；固定身份与资源所有者隔离，不包含文件系统隔离、共享角色或多实例。
- [x] M6.2：Agent 文本知识入库采用官方 HITL 与 HTTP resume，定义所有者审批、15 分钟过期、重复/并发决定和待审批重建恢复。
- [x] M6.3：隔离文本文件创建、覆盖与追加，复用所有者审批和 HTTP 恢复。
- [x] M6.4：经审批在一次性 Docker 中运行 Python，处理本人文本文件副本。
- [x] M6.7：经审批的隔离 Shell，支持本人文本输入副本与命令输出，沿用一次性禁网容器。
- [ ] 宿主项目命令、更多文件管理能力按具体用途另行确认。
- [x] M6.5：知识研究子 Agent，通过 research_knowledge 委派只读检索与资料整理，共享本轮预算。
- [x] M6.6：明确偏好/事实记忆，经审批写入、本人跨会话读取、HTTP 查询/删除；区分 checkpoint、历史、RAG 及副本保留边界。
- [ ] 有扩容需求后再设计跨进程并发控制与中断恢复，验证后才支持多 worker/多实例。
- [ ] 检索增强按 M9 推进：先建立评测基线，再分别验收混合检索与 reranker；query rewrite 继续按评测结果决定，不静默回退。

## 待决策事项

| 问题 | 当前规划选择 | 最迟确定时间 |
| --- | --- | --- |
| 聊天与 embedding 模型、地址、维度？ | 分别明确配置，先各一个；不限定必须使用 Anthropic | M1 |
| PG/Milvus 版本、连接与本地部署方式？ | 使用外部服务或本地隔离实例，具体版本在实现时锁定 | M1 |
| 首个知识业务及数据样例？ | 建议文本知识库问答；具体内容不影响当前存储分工 | M3 |
| 导入限制、分块、top-k、距离度量？ | 规格给出初始边界，M3 结合 embedding 与小样本固定参数 | M3 |
| 技能与压缩是否必需？ | 在包含 SSE 的问答闭环后逐项选择 | M5 |
| 对外访问、写入、Shell、长期记忆和扩容？ | 保留候选状态 | M6 |

## 验证记录

初始化记录：已检查 TOML、文档链接、MVC 占位目录、Git 忽略规则；未安装应用依赖，未运行 HTTP 或模型。仓库为无提交的 `main`，初始化文件未暂存。

此前规划修订：静态阅读 WeKnora，未修改或运行参考项目；查阅官方 PostgreSQL checkpointer 与 Milvus 集成文档。实际检查：

- `python3 - <<'PY'` 内联只读检查：通过 Markdown 代码围栏、JSON 示例、本地链接与行尾空白检查；M1–M6 均无已完成的实现任务；五份文档的存储选择一致。
- 同一内联检查解析 `pyproject.toml`，确认没有应用依赖、`.py` 应用/测试文件、`uv.lock` 或 `.venv`，符合仅规划授权。
- `git diff --check`：通过。当前文件均未跟踪，此命令不能覆盖文档内容，因此另外逐文件检查空白与修改前快照差异。
- `git status --short --branch`：仍为无提交的 `main`，初始化文件未暂存；该次只修改 README 与四份 docs 文档。

本次数据库表规划补充（2026-11-29）：只静态阅读本地 WeKnora 的 PG 初始化/相关后续迁移、实体与查询；修改 `docs/plan.md`，并在 `docs/architecture.md` 链接表设计。实际检查：

- `python3 - <<'PY'` 内联只读检查：5 份 Markdown 的围栏、行尾空白、27 个本地链接/锚点及 5 个 JSON 示例通过；与修改前快照核对两份文档的差异。
- 同次检查确认业务表设计恰为五张，M1–M6 实现任务仍全部未勾选；`pyproject.toml` 无应用/开发依赖，未创建应用/测试 Python 文件、迁移目录、锁文件或虚拟环境。
- `git diff --check`：通过；文件仍未跟踪，内容检查以逐文件校验为准。本次只修改规划和架构两份文档，未修改或运行 WeKnora。

迁移组件交付（2026-11-29）：用户单独授权添加迁移组件，已接入 Alembic 配置、迁移环境与模板、`.env.example` 和独立 `migration` 依赖组，并同步项目约定与文档。应用目录保持占位，`migrations/versions/` 没有业务 revision。实际检查：

- `uv sync --group migration --cache-dir /private/tmp/myagent-uv-cache`：成功，实际使用 Python 3.13.3；锁定并安装 Alembic 1.20.1、SQLAlchemy 2.1.9、psycopg 3.3.9。仅安装迁移依赖组。
- `uv lock --check --offline --cache-dir /private/tmp/myagent-uv-cache`：通过，锁文件与依赖声明一致。
- `uv run --locked --group migration --cache-dir /private/tmp/myagent-uv-cache alembic history --verbose` 与 `alembic upgrade head --sql`：通过；空版本链没有业务 DDL，离线输出事务边界，不连接 PG。
- `.venv/bin/python - <<'PY'` 临时目录验证：通过实际模板生成 revision，解析 Python 语法，生成测试表的 PostgreSQL 升级和降级 SQL，检查版本记录及 checkpoint 表未被涉及；临时文件随后清理，仓库没有测试表 revision。
- 同类 CLI 检查：缺少 URL、错误协议、无效 URL、无效端口及缺少数据库名均返回简短错误，不输出堆栈或测试凭据；使用绝对配置路径可从其他目录运行，离线模式不读取连接设置。
- `python3 - <<'PY'` 文档与范围检查：6 份 Markdown、30 个本地链接/锚点、5 个 JSON 示例及 TOML/锁文件解析通过；无应用/测试 Python 文件，M1 仅迁移组件勾选完成，M2–M6 均未实现。
- `git diff --check`：通过；文件仍未跟踪，另逐文件检查空白并核对修改前快照。没有提交、推送或改动参考项目。

迁移组件未验证项：真实 PostgreSQL 上的连接、升级、降级及事务回滚；这些离线检查不能称为数据库联调。未初始化 LangGraph checkpoint，未执行五张业务表的 DDL。

早期代码组织约定补充（2026-11-29，职责定义已由下文最新分层规则替代）：更新 `AGENTS.md` 和架构文档，明确按业务职责聚合、通过公共接口调用、依赖注入与禁止循环依赖；Model 的预期布局改为 `chat/`、`knowledge/`、`tools/`，仅调整规划，未创建应用模块。实际检查：

- `python3 - <<'PY'` 内联只读检查：核对三份文档相对修改前快照的差异，检查围栏、行尾空白及相对链接/锚点；确认 MVC 方向与业务模块依赖一致。
- 同次检查确认 `app/`、`tests/` 仍仅有占位文件，业务迁移版本仍为空，M1–M6 的实现勾选状态未改变。
- `git diff --check`：通过；文档尚未跟踪，内容检查另以逐文件检查与修改前快照为准。未执行应用行为测试。

最新分层规则调整（2026-11-29）：用户明确要求独立 Agent，由 Service 调用 Agent 与 Repo；Model 只保留数据结构，Repo 只做简单存储操作，业务逻辑归 Service，Router 管路由与 HTTP 适配，Controller 只校验请求参数。已替代旧 MVC 职责定义，并同步六份规范文档、项目描述与 `routers/`、`services/`、`repos/`、`agent/` 占位目录。View 继续负责响应表达，core 继续负责装配；Agent 知识工具通过注入的 Service 方法复用业务逻辑，禁止反向导入。实际检查：

- `python3 - <<'PY'` 内联只读检查：六份 Markdown 的围栏、空白、本地链接/锚点与 JSON 示例，TOML/锁文件解析及变更范围通过；对照修改前快照核对文档差异与分层约定一致性。
- 同次检查确认各应用层和 `tests/` 仅有占位文件，业务迁移版本为空；M1–M6 的实现勾选状态未改变，迁移配置、环境、模板与依赖声明未改动。
- `uv lock --check --offline --cache-dir /private/tmp/myagent-uv-cache`：通过；仅更新项目描述，没有增加或变更依赖。
- `git diff --check`：通过；文件仍未跟踪，另逐文件检查空白并核对修改前快照。未执行 HTTP/Agent 或数据库行为测试。

SSE 需求调整（2026-11-29）：按用户要求将流式问答从 M5 候选移至 M2 必选，定义 `start/delta/tool/done/error`、引用预览与最终结果、开流前后错误及断连提交边界，同步六份规范文档；未新增应用代码或依赖。实际检查：

- `python3 - <<'PY'` 内联文档检查：6 份 Markdown 的围栏、行尾空白、32 个本地链接/锚点、5 个 JSON 示例与 1 组 SSE 示例分帧/载荷解析通过；对照修改前快照核对范围，M1–M6 已完成实现项未变，应用/测试和业务迁移版本仍仅占位，无应用依赖。
- `git diff --check`：通过；文件仍未跟踪，另逐文件检查内容与空白。本次未运行 HTTP/SSE、Agent、数据库或真实模型测试，流式到达、取消清理及持久化顺序仍待 M2/M4 实现验证。

未验证：HTTP/SSE/Agent 运行、PG 迁移与持久化、Milvus 索引与召回、真实聊天/embedding 模型。数据库版本、供应商和连接配置仍待实现阶段确定。

后续每完成一个阶段，更新任务状态、实际检查命令、结果和未验证项，不提前勾选实现任务。

## M1 实现与验收记录（2026-11-29）

用户“开始执行计划”后推进 M1，并确认 LLM 遵循 OpenAI 接口且可配置，embedding 也可配置。已完成健康 Router / Service / Repo / Model / View、配置与应用工厂、异步连接生命周期、官方 checkpoint 独立初始化及模型客户端工厂。未实现 M2–M4 业务接口或五张业务表，不提交或推送。

依赖锁定：Python 验证环境 3.13.3；FastAPI 0.165.0（原生 SSE 导入通过）、Uvicorn 0.55.0、Pydantic Settings 2.16.3、LangChain 1.5.2、LangGraph 1.2.24、langchain-openai 1.8.5、langgraph-checkpoint-postgres 3.2.1、psycopg 3.3.9、PyMilvus 2.6.18；完整依赖以 `uv.lock` 为准。真实模型名、地址、embedding 维度由部署方填写，客户端不隐式回退或重试。

实际验证：

- `uv sync --locked --all-groups --offline --cache-dir /private/tmp/myagent-uv-cache`：通过；安装后仅使用当前项目虚拟环境执行检查。
- `.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`：通过。
- `.venv/bin/pytest -q -m 'not integration'`：8 项通过；覆盖无配置存活、503/200 与 OpenAPI、异常脱敏、超时及取消、存储断开时存活、配置优先级、独立模型设置、OpenAI 兼容异步文本流与 embedding 请求。模型 HTTP 传输为替身，没有真实模型调用。
- 设置 `MYAGENT_TEST_DATABASE_URL`、`MYAGENT_TEST_MILVUS_URI` 指向本次临时容器后执行 `.venv/bin/pytest -q`：11 项通过，包含 3 项真实存储测试。PostgreSQL 16 验证官方 setup 可重复、checkpoint 跨连接读取；Milvus 2.6.11 验证随机 collection 创建、Strong 可见性、范围过滤、删除和 collection 清理；真实存储就绪接口返回 200。
- 隔离 PG 中运行 `.venv/bin/python -m scripts.init_checkpoint`、`.venv/bin/alembic upgrade head`、`.venv/bin/alembic current`：通过；当前业务 revision 为空，未执行业务表升级/降级。
- `.venv/bin/alembic history`、`.venv/bin/alembic upgrade head --sql`、`uv lock --check --offline --cache-dir /private/tmp/myagent-uv-cache`：通过。
- 内联 Python 阻止 socket 连接后导入 `app.main` 并调用应用工厂：通过，未在导入或构建时联网。
- `git diff --check`：通过；仓库原有文件尚未跟踪，另做逐文件空白与文档链接检查。未提交、推送或修改参考项目。

边界：M1 的健康就绪只证明存储基线，不证明业务迁移、模型配置或 RAG 可用。未执行真实模型调用、Python 3.12 运行验证、M2 会话/Agent/SSE 行为或 M3 语义检索质量验证。隔离测试容器在验收后删除，应用不会自动部署数据库；部署方需配置实际 PostgreSQL 和 Milvus。下一阶段为 M2 的持久化会话与 SSE 闭环。


## M2 实现与验收记录（2026-11-29）

用户“继续执行计划”后推进并完成 M2。按既有分层新增会话 Controller/Router/Service/Repo/Model/View，独立 Agent 工厂、官方流适配和受限文件工具。业务迁移 `0001` 创建 sessions/turns；core 装配官方 PostgreSQL saver、Agent、会话 Service 并触发遗留轮次恢复。新增 AnyIO 显式应用依赖，更新锁文件，没有提交或推送。

实际验证：

- `.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`：通过。
- `uv lock --check --offline --cache-dir /private/tmp/myagent-uv-cache`：通过。
- 先对本次独立 PostgreSQL 16 临时容器执行 `DATABASE_URL=<独立测试库> .venv/bin/alembic upgrade head` 和 `.venv/bin/python -m scripts.init_checkpoint`；再以同一 DATABASE_URL 执行 `alembic downgrade base`、`alembic upgrade head`、`alembic current`，均通过，当前为 `0001 (head)`。升降级仅作用于临时测试库。
- `.venv/bin/alembic upgrade head --sql`、`.venv/bin/alembic downgrade 0001:base --sql`：通过，显式生成双向 SQL。
- 设置 `MYAGENT_TEST_DATABASE_URL=<独立测试库>` 后执行 `.venv/bin/pytest -q`：23 项通过、3 项 M1 存储用例因未配置 Milvus 跳过。M2 的 3 项 PostgreSQL 测试全部执行：新池/新图/新 saver 重建后续聊与隔离、历史与恢复阻断、唯一/外键/状态/JSONB/终态约束、公开结果事务失败回滚、真实 HTTP 断连后的失败记录与锁释放。
- 默认脚本化 ChatModel 驱动真实 `create_agent` 图，验证多轮与隔离、工具调用、20 次机制的低阈值同构验证（2 次真实模型调用后预算失败）、文件权限和输出上限、checkpoint 写入失败、50 轮预检、依赖缺失、开流前状态码与 OpenAPI、失败历史排除。模型调用预算按调用次数验证，不使用图步数代替。
- 本机 Uvicorn + HTTPX 真实流验证首段在等待模型完成前到达、同会话冲突、UTF-8/换行、工具进度、工具后最终结果、部分输出后错误/超时、断连取消和锁释放；另在 ASGI send 边界注入 done 发送失败，确认已提交历史不撤销。

修复实测断连取消问题：AnyIO 重复取消曾打断官方图的 asyncio 清理，单次 anext 改为独立 task 并单次取消、屏蔽重复取消等待清理后，模型等待终止和锁释放测试通过。文件工具不区分大小写地拒绝凭据名称，避免 macOS 文件名大小写绕过。

边界：测试使用 Python 3.13.3 和模型替身，未调用真实聊天/embedding 模型、未验证 Python 3.12 或语义检索质量。隔离容器在验收后删除；部署方仍须对其目标库显式迁移和初始化 checkpoint。MVP 仍为本机单用户、单进程、单 worker；未实现 M3 知识表/入库/搜索与 M4 引用。下一阶段为 M3。

## M3 实现与验收记录（2026-12-01）

用户再次“继续执行计划”后推进并完成 M3。新增知识 Controller/Router/Service/Repo/Model/View，原生异步 Milvus Repo；`0002` 创建 knowledge_bases/documents/chunks。core 装配独立 embedding 与知识 Service，并恢复遗留索引/删除状态。官方 `langchain-text-splitters==1.2.0` 固定使用递归字符分块，800 字符、120 重叠；每库独立 collection，FLAT / COSINE / Strong，端点摘要、模型名、维度和配置持久化。Agent 知识工具与引用仍留到 M4。

实际验证：

- `.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`：通过，42 个 Python 文件格式一致。
- `uv lock --check --offline --cache-dir /private/tmp/myagent-uv-cache`：通过。
- 对本次独立 PostgreSQL 16 容器执行 `DATABASE_URL=<独立测试库> .venv/bin/alembic upgrade head`：通过；随后 `alembic downgrade 0001`、`alembic upgrade head`、`alembic current` 均通过，当前 `0002 (head)`；没有连接部署方业务库。
- `.venv/bin/alembic upgrade head --sql`、`.venv/bin/alembic downgrade 0002:0001 --sql`：通过，双向离线 SQL 已生成并检查；M3 不涉及 checkpoint 表。
- 设置 `MYAGENT_TEST_DATABASE_URL=<本次独立 PG>` 与 `MYAGENT_TEST_MILVUS_URI=<本次独立 Milvus 2.6.11>`，执行 `.venv/bin/pytest -q`：31 项通过，无跳过；包含原有实时 SSE、会话/checkpoint 与健康测试。
- M3 的 4 项真实存储用例覆盖 HTTP 创建/导入/查询/重试/搜索/删除、真实 PG 外键/唯一/状态/JSONB 约束、部分向量写入后稳定 ID 重试、删除失败与显式重试、遗留状态恢复、维度错误、超时/取消与锁释放。另注入真实 PG 事务错误，确认 ready 写入回滚且残留向量不可用；范围字段错误或版本不符的向量命中由 PG 回查丢弃，正文从 PG 返回。
- 默认无存储用例验证缺配置 503、原生参数 422、未知字段拒绝、100000 字符上限及无 Content-Length 的分块请求超过 1 MiB 时返回 413；OpenAPI 包含知识路由。
- Markdown 围栏、行尾空白与本地文件链接检查通过；`git diff --check` 通过。仓库文件仍未跟踪，另按文件检查内容；未提交、推送或修改参考教程。

初次在受限沙箱运行原有实时 SSE 用例时，本机端口绑定被系统拒绝；获得工具执行权限后重跑完整测试通过。Milvus 临时容器首次缺少 standalone 环境变量而退出，修正后完成全部集成验收；临时 PG/Milvus 容器与容器卷在验收后清理。

边界：验证环境为 Python 3.13.3，embedding 使用确定性替身，未调用真实聊天/embedding 模型，未验证真实语义召回质量或 Python 3.12。服务仍要求本机单用户、单进程、单 worker。部署方需对自己的 PostgreSQL 显式迁移至 `0002` 并配置 Milvus/embedding；模型身份、维度或配置不匹配返回 409，当前没有在线重建接口。逻辑删除保留 PG 原文、历史与 checkpoint，PG 状态过滤后的返回数可能少于 top_k。下一阶段为 M4。

## M4 实现与验收记录（2026-12-01）

用户“继续执行计划”后推进并完成 M4。会话创建接收最多 20 个知识库 ID，去重、核对存在性和索引配置后固定保存；每轮开流前重新核对。core 向 Agent 注入知识 Service 的公开方法，官方 `context_schema` / `ToolRuntime` 与 `dynamic_prompt` 传递每轮独立的范围摘要和证据映射。`search_knowledge` 在范围内选择知识库搜索；`read_document` 用 PG 单次联表查询校验锚点、文档归属、ready 状态和版本，补读前后各一个 chunk。范围判断集中在知识 Service，Agent 不导入 Service 或 Repo 实现。

工具输出含元数据最多 20000 字符，超限失败；同一 chunk 在本轮复用证据编号。会话 Service 校验最终回答的 `[n]`，只保存本轮实际读取且被引用的条目；未知编号或直接沿用历史编号返回 `invalid_citation`，不保存成功历史。JSON、SSE `done` 与历史使用相同引用数据，checkpoint/公开结果提交后才发送 `done`。复用现有 `sessions.knowledge_base_ids` 和 `turns.citations` 字段，没有新增或改写迁移。

实际验证：

- `.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`：通过，44 个 Python 文件格式一致。
- `uv lock --check --offline --cache-dir /private/tmp/myagent-uv-cache`：通过，无依赖变更。
- 在本次可丢弃 PostgreSQL 16 容器执行 `DATABASE_URL=<本次独立测试库> .venv/bin/alembic upgrade head`：通过，执行 `0001` 与 `0002`。没有连接部署方业务库；本次无新迁移，不重复升降级验收。
- 设置 `MYAGENT_TEST_DATABASE_URL=<本次独立 PG>` 与 `MYAGENT_TEST_MILVUS_URI=<本次独立 Milvus 2.6.11>` 后执行 `.venv/bin/pytest -q`：**38 项通过，无跳过**。
- 新增 `tests/test_rag.py` 的 7 项用例：脚本模型驱动真实官方图，覆盖搜索、邻近补读、同 chunk 去重、只返回实际引用的证据、公开历史一致、多轮历史编号复用拒绝、范围越权和通用空范围阻断；本机真实 HTTP SSE 覆盖成功、无命中、伪造引用、存储错误和工具输出超限，失败仅发送 error 且没有成功历史。
- 真实 PG/Milvus 验证导入后工具检索/补读、范围及引用持久化、新连接池/图/saver 重建后续聊；检查跨库访问、文档与锚点归属不符、版本不符和删除后禁止补读。原有会话事务回滚、断连取消、存储与知识测试全部回归通过。
- `git diff --check`、Markdown 围栏与行尾空白检查通过。仓库原有文件仍未跟踪，未提交或推送，未修改参考项目。

环境说明：初次沙箱回归因本机端口绑定被拒而有 4 项 SSE 用例失败，使用所需执行权限后完整测试通过。临时 Milvus 初次因缺少内嵌 etcd 配置退出，补充配置后完成集成验证。验收后删除本次临时 PG/Milvus 容器及其匿名卷。

边界：Python 3.13.3，聊天模型及 embedding 均为确定性替身；未调用真实模型或验证 Python 3.12，未评估真实语义召回/回答质量。引用校验证明来源来自本轮证据，不证明每句话的语义支持程度；证据型问题先搜索、无命中说明不足由提示词约束和样例验证。仍限本机单用户、单进程、单 worker，知识范围不是多租户认证。M1–M4 首版实现完成；M5/M6 保持候选，等待具体需求授权。

## M5 实现与验收记录（2026-12-01）

用户明确要求运行时技能、上下文压缩“两项都做”。验收行为：通过现有 HTTP 问答按需加载可信技能；历史压缩后仍可续聊，保留必要任务信息及完整工具配对；公开历史与引用不变；摘要/工具正文不投影至 SSE；失败、取消及模型预算仍受原边界约束。

实现：`RUNTIME_SKILLS_ROOT` 配置产品运行时技能，与开发助手技能隔离。core 在线程中读取一级 `<name>/SKILL.md` 快照，校验 YAML frontmatter 和名称/描述/正文预算；Agent 只发布名称与摘要，`load_skill` 只加载登记项，不增加路径/工具权限。新增 `runtime_skills/chinese-report/SKILL.md` 为可选示例，默认不自动启用。无效目录配置启动失败，更新后重启生效。

使用官方 `SummarizationMiddleware`，默认历史估算 8000 token、保留最近 6 条消息并保护工具调用配对。使用同一模型的异步非流式摘要 callable，无自动重试，关闭摘要前预截断。官方 `wrap_model_call` 与摘要调用通过每轮注入 context 共用 20 次预算，仍受 Service 的 120 秒总时限控制。官方 checkpoint 持久化压缩消息，公开问答和引用继续由原 Service/Repo 保存；无业务迁移。显式声明 PyYAML 依赖，并将 LangChain 下限设为已验证提供 summarizer callable 的 1.5.2，锁文件版本未升级。

实际验证：

- `.venv/bin/ruff check . --fix`：通过，仅修正导入排序；`.venv/bin/ruff format --check .`：49 个 Python 文件通过。最终另外执行只读 `ruff check .` 确认。
- `uv lock --check --offline --cache-dir /private/tmp/myagent-uv-cache`：通过。
- 对本次独立可丢弃 PostgreSQL 16 执行 `DATABASE_URL=<本次独立 PG> .venv/bin/alembic upgrade head`：通过 `0001`、`0002`。未访问部署方业务库；M5 无新迁移，不重复升降级验收。
- `MYAGENT_TEST_DATABASE_URL=<本次独立 PG> .venv/bin/pytest -q`：**44 项通过，8 项因未配置 Milvus 跳过**。包含 M5 新增 14 项、原有会话/PG checkpoint、HTTP/SSE、健康和知识参数测试。
- M5 覆盖目录/文件符号链接、非法 YAML、名称不匹配、文件超限、未知技能/路径拒绝、名称摘要与正文按需加载；HTTP 压缩续聊、完整公开历史、会话隔离、新图续聊；工具消息配对、摘要共享调用预算、摘要异常/空结果/取消；真实本机 HTTP SSE 的技能进度、唯一终态及摘要/正文不泄露；压缩后的知识搜索/补读与本轮引用。
- 真实 PG 用例验证压缩 checkpoint 和公开历史持久化。用真实应用生命周期重建连接池、官方 saver、图，并从 Settings 装配技能及压缩参数后，通过 HTTP 续聊成功。全部模型均为脚本替身。
- `git diff --check` 与逐文件 Markdown 围栏、行尾空白及本地链接检查通过。仓库文件仍未跟踪，未提交、推送或修改参考项目。

环境及边界：Python 3.13.3，真实 PostgreSQL 16；未调用收费或真实聊天/embedding 模型，未验证 Python 3.12。本次未运行 Milvus 集成，原有依赖它的 8 项跳过。技能遵循、摘要语义保真及真实检索质量需配置模型后另行评估；阈值为历史估算，不保证完整请求一定落在供应商上下文窗口内。初次沙箱执行因本机端口权限拒绝产生 SSE 测试失败，使用所需执行权限后完整回归通过；M5 早期测试修正了脚本模型摘要调用模式、现有预算 HTTP 429 契约和 RAG 用例的压缩触发范围，未放宽产品断言。验收后清理本次测试容器及匿名卷。M6 仍待具体需求授权。

## M6.1 实现与验收记录（2026-12-01）

用户“按推荐执行”授权调用者认证、会话归属及知识库访问控制。本阶段验收：所有业务接口认证；新会话/知识库绑定可信主体；A/B 调用者不能访问、修改或执行对方资源；HTTP 与 Agent 知识工具使用相同归属检查；SSE 未授权在开流前拒绝；旧资源不被隐式认领；持久化重建后权限与续聊一致。

实现：FastAPI HTTPBearer 接入 Authorization，AuthService 匹配服务端 `AUTH_TOKENS` 的 SHA-256 摘要 → UUID 映射。未配置业务接口返回 503，缺少/无效凭据返回 401 和 WWW-Authenticate。没有注册/登录/共享/管理员旁路，token 配置更新重启生效。Controller 不接收 owner；Router 把主体显式传入 Service。Service 在副作用、busy/状态观察及 checkpoint 访问前验证归属，跨 owner/NULL/未知资源统一 404。

`0003_resource_owners.py` 增加 sessions、knowledge_bases 的 owner_id，旧数据保留 NULL；文档/片段继承库权限。原始 token 不落业务表或 checkpoint。每轮 context 注入可信 owner，知识 search/read 同时检查 owner 和会话范围。MVP 仍一个 worker，服务端只读工作区/技能是所有已认证调用者共享能力，不宣称文件或容器隔离。README 提供凭据生成、请求 Header、显式旧数据分配模板和降级丢失归属的说明。

实际验证：

- `.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`：通过，54 个 Python 文件格式一致。
- `uv lock --check --offline --cache-dir /private/tmp/myagent-uv-cache`：通过，无依赖变更。
- `.venv/bin/alembic upgrade head --sql`、`.venv/bin/alembic downgrade 0003:0002 --sql`：通过，双向离线 SQL 已检查。
- 在本次独立 PostgreSQL 16 容器执行 `alembic upgrade 0002`，插入临时旧会话/知识库，再 `upgrade head` → `downgrade 0002` → `upgrade head`：通过。验证升级旧行 owner 为 NULL、降级保留业务数据但删除 owner 列、重升重新隔离；删除本次临时行后运行回归。没有连接部署方业务库，没有自动迁移应用启动。
- `MYAGENT_TEST_DATABASE_URL=<本次独立 PG> MYAGENT_TEST_MILVUS_URI=<本次独立 Milvus> .venv/bin/pytest -q`：**62 项通过，无跳过**。新增 `tests/test_auth.py` 的 10 项用例，其余 52 项完整回归。
- 所有业务路由验证缺少、Basic、错误/畸形 Bearer 拒绝；伪造 Header/查询参数不能取得身份，未配置返回 503，OpenAPI 认证声明与公开健康一致。双身份会话创建、JSON/SSE、历史、checkpoint 独立、未知/NULL/跨主体资源拒绝、busy 状态隐藏与不释放他人锁、轮换主体身份保持均通过。
- 真实应用生命周期用服务端 AUTH_TOKENS、新连接池/saver/图验证重建后 owner 持久化与原会话多轮续聊。真实 PG/Milvus 验证知识库创建归属、跨主体导入/查询/重试/删除/搜索拒绝、正常工具检索/邻近补读引用、伪造工具范围仍被 owner 校验拒绝、旧库 NULL 使已保存会话范围在开流前失败。未授权不产生运行记录或成功历史。
- `git diff --check`、逐文件 Markdown 围栏/行尾空白/本地链接检查通过。文件仍未跟踪，未提交或推送，未改动参考项目。

环境：Python 3.13.3、PostgreSQL 16、Milvus 2.6.11；聊天和 embedding 均为确定性替身，未调用真实模型或验证 Python 3.12。初次临时 Milvus 因缺少 DEPLOY_MODE=STANDALONE 退出，补充配置并确认就绪后完成上述回归；本次临时 PG/Milvus 容器及匿名卷在验收后删除。

部署前仍需对目标库显式迁移至 0003、配置 token 映射并人工分配旧数据；本次未配置部署方凭据或变更其资源。认证不涵盖注册/OAuth、共享角色、配额、在途实时撤权或独立用户文件系统。M6 的审批/写工具、子 Agent、长期记忆、跨进程运行和检索增强保持候选，未自动实现。

## M6.2 实现与验收记录（2026-12-01）

用户确认实现 Agent 文本知识入库审批。验收行为：模型提出原样文本入库提案后暂停、未批准不写入；会话所有者可查看完整内容、批准或拒绝；到期和重复/并发决定不能写入；待决定审批跨重建恢复；HTTP JSON/SSE 与公开历史保持可观察的状态；恢复共享原轮预算和证据，复用现有知识入库流程。

实现：官方 HumanInTheLoopMiddleware 的 per_call 模式只对 import_knowledge 暂停，决策限定 approve/reject；原生 after_model 限定一轮一次独立提案。Runtime 处理官方 interrupt/Command，拒绝通知采用官方 metadata 识别；不自建工具循环。Model 保存纯提案/审批数据，ApprovalRepo 保存快照与条件更新，SessionService 执行业务校验、状态、事务和时间/调用预算。Agent 只调用 core 注入的知识 Service 方法。

0004 增加 knowledge_approvals，turn/session 支持 awaiting_approval。JSON 暂停为 202，SSE 终态为 interrupt；公开事件只返回 approval_id/expires_at，受认证的查看接口展示完整待写参数。审批有效期固定 15 分钟，所有者限定、checkpoint 中断/工具调用/参数绑定、重复决定消费及过期失败均在 Service 中处理。恢复沿用原 turn 与本轮 evidence、model_calls、remaining_seconds，等待不计执行时间。core 为真实应用注入审批 Repo 和经审批写工具。

知识 Service 复用原分块/embedding/Milvus/PG 状态流程，为审批使用服务端固定 document_id；同内容 ready 文档复用，未完成数据需显式查询/索引重试，不自动另建。知识写入与最终回答不是分布式原子事务，已写成功但问答失败仍能通过审批 document_id 查询。已消费决定在执行失败或应用重建后不自动重放，pending 状态则允许恢复。

实际验证：

- `.venv/bin/ruff check .`、`.venv/bin/ruff format --check .`：通过，60 个 Python 文件格式一致。
- `uv lock --check --offline --cache-dir /private/tmp/myagent-uv-cache`：通过，无依赖变更。
- `.venv/bin/alembic upgrade head --sql`、`.venv/bin/alembic downgrade 0004:0003 --sql`：通过，双向 SQL 已生成并检查。
- 对本次独立 PostgreSQL 16 执行 `DATABASE_URL=<独立 PG> .venv/bin/alembic upgrade head`：通过 0001–0004。另插入临时 awaiting_approval 会话/轮次/审批，再 `downgrade 0003` → `upgrade head`，验证审批表撤销、暂停轮次安全失败、知识/原始消息及归属保留；删除临时行后数据库保持 0004。没有连接部署方数据库。
- `MYAGENT_TEST_DATABASE_URL=<独立 PG> MYAGENT_TEST_MILVUS_URI=<独立 Milvus> .venv/bin/pytest -q`：**83 项通过，无跳过**。新增 tests/test_approvals.py 21 项，原有 62 项完整回归。
- 最后对登记工具条件/类型整理执行同环境 `.venv/bin/pytest -q tests/test_approvals.py tests/test_sessions.py tests/test_rag.py tests/test_context_skills.py`：54 项通过；补充 OpenAPI 错误响应声明后执行 `.venv/bin/pytest -q tests/test_auth.py::test_auth_unconfigured_and_openapi`：通过。包括 202 暂停及 resume SSE 的 410 JSON 声明。
- 默认模型替身验证 JSON/SSE 提案与批准/拒绝、查看权限、未知/无效/批量提案、范围越界、过期、重复/并发决定、伪造中断绑定拒绝、同轮调用/时间预算、取消与锁释放、拒绝后继续回答、暂停与恢复之间引用保留。SSE 不投影提案正文，interrupt/done/error 是互斥终态。暂停响应发送失败后审批保留可查询，真实 HTTP resume 断连取消未完成写入。
- 真实 PG/Milvus + 新应用生命周期验证 pending 审批在新连接池/saver/图中仍可批准/拒绝，固定 document_id 入库后可检索且复用不重复。审批提交主体为原所有者、越权拒绝；过期持久化；入库 ready 后注入最终公开事务失败，文档保留可查、历史不成功、重复决定不重写。另在审批创建事务中注入 PG 错误，确认快照回滚且不返回 202/interrupt 成功。
- `git diff --check`、逐文件 Markdown 围栏、行尾空白和本地链接检查通过。仓库文件仍未跟踪，未提交或推送，未修改参考项目。

环境：Python 3.13.3、PostgreSQL 16、Milvus 2.6.11；聊天与 embedding 均为确定性替身，未调用真实模型、未验证 Python 3.12 或真实提案/摘要质量。本次独立 PG/Milvus 容器及匿名卷在验收后清理。

部署前显式迁移至 0004，沿用 AUTH_TOKENS 与知识配置。仍限单进程/单 worker；等待审批重建恢复不代表 running 任务可自动重放，更不代表跨存储恰好一次。Shell、其他写工具、子 Agent、长期记忆、跨进程扩容和检索增强均保持候选。
