# vibe coding 开发规范

## 工作方式

每次工作围绕一个可验收结果展开：

1. 阅读 `AGENTS.md` 和相关规格，查看当前 Git 状态，保留已有改动。
2. 用简短文字说明本次目标、涉及的模块层次和验收方法。能从仓库查到的信息先查；只有影响结果的缺失信息才询问。
3. 在已经授权的阶段内，完成最小实现；不顺带接入候选功能。
4. 使用适当的自动检查和行为测试验证结果，失败时修复根因。
5. 更新规划状态与相关规格，交付实际完成情况、验证结果和下一步。

M1–M5、M6.1 认证/归属和 M6.2 知识入库审批已完成应用实现与行为验证，后续按用户要求继续相应阶段。阶段授权是工作范围，不是每次编辑都需要重复审批。

## 数据库迁移

已接入 Alembic + psycopg 3，依赖独立放在 `migration` 组。当前 `0001` 已创建 M2 的 sessions/turns，`0002` 已创建 M3 的三张知识表，`0003` 增加会话/知识库归属，`0004` 增加知识审批及暂停状态。

在仓库根目录执行：

```sh
uv sync --locked --group migration

# 创建一个待编辑的业务版本；不会连接数据库。
uv run --locked --group migration alembic revision -m "create sessions and turns"

# 编辑生成的 upgrade()/downgrade() 后检查版本链、生成待审查 SQL。
uv run --locked --group migration alembic heads
uv run --locked --group migration alembic history --verbose
uv run --locked --group migration alembic upgrade head --sql
```

按阶段编写显式 DDL，当前不使用 `--autogenerate`。迁移要同时描述升级和降级，降级涉及的数据丢失需要在对应 revision 说明。已经应用的版本不改写，后续变更增加新 revision。使用 `op.create_table()`、`op.create_index()`、`op.execute()` 等官方接口，不建立自定义迁移框架。

连接数据库的操作要求进程环境中有 `DATABASE_URL`，格式参照根目录 `.env.example`；工具不会自动读取 `.env`。密码保留字符需要 URL 编码；URL 直接作为 SQLAlchemy 对象使用，不写入 INI，避免 `%` 被 ConfigParser 插值。不把连接凭据提交到仓库。

设置好实际目标库的环境变量后，可执行：

```sh
uv run --locked --group migration alembic current
uv run --locked --group migration alembic upgrade head
```

隔离测试库中验证降级再升级；以下降级会撤销最近一个 revision，应先检查相应 `downgrade()`：

```sh
uv run --locked --group migration alembic downgrade -1
uv run --locked --group migration alembic upgrade head
```

离线降级使用明确的版本范围，例如 `alembic downgrade <from_revision>:<to_revision> --sql`，不连接数据库。`alembic_version` 只跟踪业务迁移，LangGraph 的 `checkpoint_migrations` 和其他 checkpoint 表由官方初始化管理。迁移命令独立于 HTTP 服务运行，不能在每次应用启动时自动升级结构。

## 代码约定（进入实现阶段后适用）

- Python 3.12+；使用 uv 管理依赖和虚拟环境，应用依赖确定后生成并提交 `uv.lock`。
- Python 使用 4 空格缩进、UTF-8、LF，类型标注覆盖公共函数与边界数据。
- 所有新增逻辑遵守 `AGENTS.md` 的分层边界，各层内按业务职责组织；函数名说明行为，不为每个操作创建一层空转的类。
- Router 负责路由、依赖接入、调用顺序与 HTTP 状态映射；Controller 仅定义请求 schema 和纯参数校验，不调用 Service、Agent 或 Repo。
- Service 负责业务校验、状态转换、并发控制、事务边界及 Agent/Repo 调用；Agent 独立封装构建与执行，不混入 Service 的业务规则。
- Repo 只提供简单明确的存储操作，必要的联表、过滤和批量查询可以保留；复杂业务和 PG/Milvus 协调由 Service 完成，不引入泛型 Repository 基类。
- Model 只定义数据结构、字段与枚举；请求 schema 放在 Controller，响应 schema 与纯转换放在 View，内部状态不直接作为外部响应返回。
- Agent 知识工具通过注入的知识 Service 方法复用业务能力；Agent 不反向导入 Service 或 Repo，避免循环依赖。
- 优先使用明确类型和官方公开 API，不复制教程中的终端循环。
- 提示词先与对应 Agent 模块就近维护，出现独立管理需求时再拆文件。
- 配置集中读取；环境变量优先于本地 `.env`。模块导入不读取密钥、不请求模型、不执行工具。
- 业务数据库固定 PostgreSQL，RAG 向量检索固定 Milvus；存储访问属于 Repo，索引状态转换属于 Service，状态数据结构属于 Model，连接生命周期与依赖装配属于 core。
- 完整 Agent 状态由官方 PG checkpointer 管理；公开消息投影不用于手工重建 Agent 历史，不静默回退到内存或其他向量库。
- 业务表迁移与 checkpointer 官方初始化分开管理；知识写入/删除必须验证 PG 状态和 Milvus 索引之间的失败边界。
- 日志包含请求/会话关联信息，默认不记录完整提示词、工具文件内容或凭据。
- 只在能够恢复、转换边界语义或补充必要上下文的位置捕获异常；禁止宽泛捕获后静默成功。

## 验证约定

M1 已建立 pytest、HTTPX、pytest-asyncio 和 Ruff 的开发依赖与配置。执行以下检查：

```text
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

按功能选择验证，避免重复检查和无行为价值的测试：

| 变更 | 主要证据 |
| --- | --- |
| HTTP 接口 | 状态码、请求校验、返回字段、OpenAPI 描述 |
| SSE 问答（M2 必选） | 真实流式连接验证逐段到达、事件顺序、JSON 转义、无内部推理/工具参数/全文泄露；开流前 HTTP 错误、开流后 `error`、持久化后唯一 `done`、断连取消及锁释放 |
| Agent/工具 | 脚本化 ChatModel 驱动真实 Agent 图；验证工具调用与最终结果 |
| 会话 | 同会话多轮历史、不同会话隔离、同会话并发冲突 |
| PG 持久化 | 隔离数据库迁移、checkpoint 与公开结果提交；服务重建后续聊、遗留运行中轮次阻断 |
| 知识索引 | 隔离 PG/Milvus 中导入、写入可见性、稳定 ID 重试、删除及中断失败状态 |
| RAG 与引用 | 知识库范围过滤、PG 原文回填、原文补读、无命中和伪造引用拒绝 |
| 文件工具 | 允许路径、路径/符号链接越界拒绝、敏感文件拒绝、输出上限 |
| 可选真实模型联调 | 单独运行并记录供应商/模型与结果，不写入密钥或完整会话 |

不以“所有测试绿色”替代 HTTP 行为验收。不要通过放宽有效断言、增加测试专用分支或绕开 Agent 图修补失败。

SSE 使用脚本化流式模型驱动真实 Agent 图，并通过本机 ASGI 服务与流式 HTTP 客户端验证首段在模型完成前到达；仅检查内存中已收齐的响应不能证明实时流式。覆盖 UTF-8/换行、工具后继续回答、超时和部分输出后失败，以及公开结果提交前断连、提交后完成事件未送达两种边界。RAG 阶段补测无效引用只能产生失败终止事件；存储提交顺序另在隔离 PG 中验证。OpenAPI 声明 `text/event-stream`、事件契约与开流前 JSON 错误；Swagger 展示完整响应不作为流式到达证据。

存储集成测试必须使用独立测试数据库和 Milvus collection，不清理或修改参考项目数据。默认无需真实模型密钥：可用确定性 embedding 验证索引流程，但不能据此宣称真实语义检索质量通过。分别记录离线行为测试、真实存储集成、真实聊天/embedding 模型验证；未执行的层次明确列出。

## 需求和决策记录

`docs/specification.md` 保存行为契约，`docs/architecture.md` 保存技术决策，`docs/plan.md` 保存阶段状态和证据。暂不增加另一套重复的任务或进度文件。

新增功能先标明是已确认需求还是候选建议。规划中的功能不代表已获得实现授权。需要改动技术路线时，在架构文档记录原因、影响与验证结果。

## Git 与交付

当前只初始化本地 Git 仓库，不创建提交或远程仓库。后续只有收到相应指令才提交、推送或发布。

交付应能回答：完成了什么、如何验证、哪些内容仍未实现。文档初始化不能描述成服务已运行；离线模型测试不能描述成真实供应商调用成功。

## M1 运行与存储验证

应用入口为 `uv run --locked uvicorn app.main:create_app --factory --host 127.0.0.1 --workers 1`。应用与 `uv run --locked python -m scripts.init_checkpoint` 读取根目录 `.env`，环境优先；Alembic 保持只读取进程环境的行为。checkpoint 初始化为显式运维操作，不放入 HTTP 生命周期。

默认 `uv run --locked pytest` 执行离线测试并跳过未配置的真实存储测试。显式设置 `MYAGENT_TEST_DATABASE_URL` 与 `MYAGENT_TEST_MILVUS_URI` 后执行 `uv run --locked pytest -m integration`；只能指向隔离测试存储，测试会运行官方 setup、写入/删除测试 checkpoint、创建/删除随机 collection。不自动寻找或清理参考项目存储。

聊天与 embedding 使用独立的 OpenAI 兼容配置；示例见 `.env.example`。SDK 异步请求测试使用 HTTP 传输替身，不消耗真实模型额度。真实向量维度和语义质量属于 M3 验收。

## M2 验证入口

默认 `.venv/bin/pytest -q` 无需真实模型，包含本机临时 HTTP 端口的实时 SSE 用例。独立 PG 测试库先设置 `DATABASE_URL` 执行 `alembic upgrade head`，再设置 `MYAGENT_TEST_DATABASE_URL` 执行 `pytest -q tests/test_session_postgres.py`；测试运行官方 checkpoint setup，只清理本测试生成的 session/thread，不需要 Milvus。升降级验收必须在可丢弃测试库中进行，不能直接对已有会话降级。

## M3 验证入口

先对可丢弃测试库执行 `DATABASE_URL=<独立测试库> .venv/bin/alembic upgrade head`，再设置 `MYAGENT_TEST_DATABASE_URL` 与 `MYAGENT_TEST_MILVUS_URI`，执行 `.venv/bin/pytest -q tests/test_knowledge_storage.py`。测试创建随机知识库及 collection，结束后清理本测试数据；无需真实模型密钥。默认测试另外覆盖知识请求校验与流式请求体字节上限。

M3 使用确定性 embedding 驱动真实 PG/Milvus，只证明存储与业务行为。真实 embedding 的语义召回质量需部署方配置模型后单独验证，不自动消费模型额度。M3 降级仅在可丢弃测试库执行 `alembic downgrade 0001`，再 `alembic upgrade head`；此降级删除 PG 知识数据，Milvus 派生 collection 不由迁移自动清理。


## M4 验证入口

默认 `pytest -q tests/test_rag.py` 使用脚本模型与检索替身驱动官方图，实时 SSE 测试需允许本机临时端口。先对独立测试库迁移至 head，再设置 `MYAGENT_TEST_DATABASE_URL` 与 `MYAGENT_TEST_MILVUS_URI`，同一命令会额外执行真实存储用例，验证固定范围与引用在新连接池/图/saver 下仍一致、跨库/跨文档/索引版本检查及删除后不可补读。M4 复用现有字段，没有新增迁移；真实模型评估仍需单独配置和记录。

## M5 验证入口

`.venv/bin/pytest -q tests/test_context_skills.py` 覆盖技能目录和路径边界、按需加载、压缩后 HTTP 问答与公开历史、工具配对、摘要共享预算、失败与取消、真实 HTTP SSE 隐私和压缩后的 RAG 引用。实时 SSE 用例需允许本机临时端口。配置已迁移至 head 的独立 `MYAGENT_TEST_DATABASE_URL` 后，还会验证真实 PostgreSQL 上压缩 checkpoint 在新连接池/图/saver 中续聊。M5 无新迁移，不要求 Milvus；未配置的其他存储用例仍跳过。脚本模型验证流程，真实摘要质量和技能遵循质量单独评估。

## M6.1 验证与部署入口

`.venv/bin/pytest -q tests/test_auth.py` 默认覆盖全部业务路由的认证拒绝、OpenAPI、双调用者会话/历史/JSON/SSE 隔离、忙碌状态隐藏、token 轮换和未归属会话拒绝。真实 HTTP SSE 仍需本机端口权限。配置独立 `MYAGENT_TEST_DATABASE_URL` 后，执行新增应用重建的 PG 所有者/checkpoint 用例；同时配置 `MYAGENT_TEST_MILVUS_URI` 后，执行知识库/文档/检索/Agent 的归属与范围双重检查。

旧功能回归在测试装配处显式注入测试主体，服务方法也传入 owner_id；M6 专项用例运行真实 HTTPBearer 和 AuthService，不能全局关闭认证或添加生产测试分支。测试清理按随机生成的资源 ID 操作 Repo，不依赖测试数据的所有者身份。

部署方需显式迁移至 `0003`，配置 AUTH_TOKENS 并向调用方安全发放原始 token。不能在迁移中自动将旧数据授予某身份；NULL 旧资源须经运维审核显式分配，模板见 README。0003 的降级删除权限归属信息，验证仅在可丢弃库执行。仍限一个 worker，文件/技能为服务端共享能力。迁移、认证与真实模型质量分别记录，不把脚本模型或测试容器结果称为部署环境已配置成功。

## M6.2 验证与部署入口

`.venv/bin/pytest -q tests/test_approvals.py` 通过脚本 ChatModel 驱动真实官方 HITL 图，覆盖 JSON/SSE 暂停、提案查看、批准/拒绝、到期、重复/并发决定、跨用户隔离、checkpoint 绑定、本轮预算与引用保留、超时/断连和暂停响应发送失败。默认不需要真实密钥；实时 SSE 需本机临时端口权限。

独立 PG 迁移到 head 后设置 MYAGENT_TEST_DATABASE_URL，额外验证暂停公开事务失败回滚；同时配置独立 MYAGENT_TEST_MILVUS_URI 后，运行真实应用生命周期重建、批准/拒绝/过期、真实入库/检索/稳定 document_id，以及入库成功但问答提交失败的边界。测试使用确定性聊天与 embedding，不评估真实模型的提案质量。

部署显式迁移至 0004。pending 审批可以跨进程重建恢复，running 仍在启动时失败；只支持一个 worker，不并行运行迁移或多个应用进程。0004 降级删除审批，并将暂停轮次转为失败，升降级验证只能使用可丢弃测试库。实际文档状态与审批决定状态分别查询，不能把 approved 当成问答/索引完成，也不能对失败请求盲目重发写入。

## M6.4 验证入口

默认 pytest 验证官方图 HTTP/SSE 审批与输入文件规则，不需要 Docker 或模型密钥。显式设置 `MYAGENT_TEST_PYTHON_IMAGE=sha256:<可信本地镜像完整ID>` 后运行 `.venv/bin/pytest -q tests/test_python_execution.py`，额外创建一次性、无挂载容器验证实际隔离与异常清理；需要 Docker daemon 权限，不自动拉取镜像。全量 SSE 回归需本机临时监听端口。不要并发运行该 Docker 专项测试，其最终按 myagent-python- 前缀断言无遗留测试容器。

## M6.6 验证入口

`.venv/bin/pytest -q tests/test_memories.py` 使用脚本模型驱动官方 HITL 与本机 HTTP SSE，验证手动 CRUD、参数/归属、审批批准/拒绝/到期、重复决定、持久化替身重建与跨会话读取/删除。配置已迁移至 0005 的独立 `MYAGENT_TEST_DATABASE_URL` 后额外运行真实 PG 记忆持久化、固定 ID 复用和 pending 审批在新连接池/saver/图/Service 中恢复。无需真实模型或 Milvus，实时 HTTP 用例需要临时本机端口权限。

部署显式升级至 0005。降级会删除全部记忆，必须只在可丢弃测试库验收。不要把删除记忆行当成清除审批、历史和 checkpoint；涉及这些副本的清理需要单独需求。

## M6.7 验证入口

`.venv/bin/pytest -q tests/test_shell_execution.py` 验证真实官方图的 HTTP/SSE 审批批准/拒绝、重复决定、输入归属和摘要。显式设置 `MYAGENT_TEST_SHELL_IMAGE=sha256:<可信本地镜像完整ID>` 后额外验证 Docker 执行、失败、输出超量、超时与取消；需 Docker daemon 权限，镜像应含 python3、/bin/sh 和测试所用 POSIX 命令，不自动拉取。测试复用 PythonRunner 容器前缀 myagent-python-，不要与 Python Docker 专项并发执行。默认无需模型密钥。

配置已迁移至 0005 的独立 `MYAGENT_TEST_DATABASE_URL` 后，还验证 Shell pending 审批在新连接池、官方 saver、图和 Service 中恢复后的批准/拒绝/过期，以及消费决定后再次重建不可重复执行。PG 用例使用计数执行替身，实际 Docker 隔离由上述显式镜像专项独立验证。可用 `.venv/bin/pytest -q tests/test_memories.py tests/test_shell_execution.py` 同时验收长期记忆与 Shell 持久化。

曾观察到 macOS 中 Milvus gRPC 初始化后启动 Docker 的 fork 诊断混入工具输出。Runner 已将脚本 stderr 的合并移至容器内部，宿主 stderr 留在服务日志；保留 close_fds 默认行为和原输出断言。配置独立 PG/Milvus 及两种可信镜像后，直接用 `.venv/bin/pytest -q` 验证同进程组合。新增 `tests/test_storage_integration.py::test_docker_output_with_active_milvus` 验证活跃 Milvus 客户端下 Python/Shell 的 stdout 与 stderr 均正确返回，执行后 Milvus 仍可查询。宿主仍可能输出 gRPC 诊断，但该文本不作为工具结果交给模型。

## M7 验证与部署入口

`.venv/bin/pytest -q tests/test_management.py` 默认验证分页/编辑参数、认证、会话逻辑删除后 JSON/SSE 拒绝与 pending/running 冲突。配置已迁移至 0006 的独立 MYAGENT_TEST_DATABASE_URL 后，额外验证真实会话执行后的 checkpoint/历史保留与新连接池恢复；同时设置独立 MYAGENT_TEST_MILVUS_URI 后验收知识列表/元数据、双用户隔离、引用与在途冲突、真实 collection 删除、失败可见与显式重试。

部署需显式升级至 0006，不自动迁移。测试不使用业务存储；升降级仅在可丢弃数据库执行。0006 降级删除名称与逻辑删除标记，可能重新暴露已删除资源，不能用于生产恢复。未配置 Docker 执行镜像的原 Python/Shell 专项仍会跳过；M7 不调用真实模型。

## M8 验证与使用入口

`uv sync --locked --all-groups` 安装已锁定的 pypdf、python-docx、python-multipart 及传递依赖 lxml。`.venv/bin/pytest -q tests/test_uploads.py` 默认使用固定生成的 PDF/DOCX，覆盖实际解析、段落/表格顺序、来源、认证/所有者、参数、损坏/加密/空正文、正文/页数/ZIP/文件/无长度请求体超限，以及解析线程取消、超时和删除冲突。无真实模型或存储时，解析后入库交接使用替身。

配置已迁移至 0006 的独立 MYAGENT_TEST_DATABASE_URL 与 MYAGENT_TEST_MILVUS_URI 后，同一命令额外验证真实 PG/Milvus 上传、索引、检索与官方 Agent 图引用，并验证上传索引超时后的 failed/document_id 和稳定 chunk ID 显式重试。M8 没有新迁移，不保存原文件，不引入新模型配置；全量回归沿用显式 Docker 镜像和临时本机端口要求。

## M9.1 验证与评测入口

`.venv/bin/pytest -q tests/test_retrieval_evaluation.py` 默认覆盖证据计分、样例校验、报告分类/预热/重复和 HTTP 失败清理。设置已迁移至 0006 的独立 MYAGENT_TEST_DATABASE_URL 与 MYAGENT_TEST_MILVUS_URI 后，额外用固定字符特征 embedding 验证真实存储入库、搜索、报告与清理；该分数只验证流程。完整报告保存到对应 pytest 临时目录的 `deterministic-storage-smoke.json`。

`.venv/bin/python -m scripts.evaluate_retrieval --describe` 不联网，列出固定样例与预计 embedding 调用量。真实质量评测须显式指向独立评测 HTTP 服务、配置 MYAGENT_TOKEN、声明模型/维度/版本标签和 real_embedding；uv 沿用现有索引的命令及指标口径见[评测说明](../evaluations/retrieval/README.md)。不得把确定性替身分数写成真实质量基线；混合检索、reranker 与查询改写尚未接入。本阶段没有新依赖或迁移。
