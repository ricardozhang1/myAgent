# myAgent

基于 FastAPI + LangChain 的 Agent / RAG HTTP 服务。按 Router、Controller、Service、Agent、Repo、Model、View 分层；PostgreSQL 保存业务数据和官方 checkpoint，Milvus 负责向量检索。

**当前阶段：M1–M5、M6.1–M6.7、M7 管理接口与 M8 文件上传解析已完成。支持持久化会话、Agent/SSE、文本/PDF/DOCX 知识入库检索和引用，以及认证隔离、审批工具、知识研究子 Agent 与明确长期记忆。**

## 本地启动

本机已有镜像时，可用 `docker compose up -d --wait` 启动项目独立的 PostgreSQL 17 与 Milvus 2.6.11。先在 `.env` 设置 `POSTGRES_PASSWORD`，并让 `DATABASE_URL` 使用相同密码、用户/数据库 `myagent` 与 `127.0.0.1:55432`；Milvus 地址为 `http://127.0.0.1:19530`。Compose 禁止自动拉取镜像，数据保存在 `myagent_postgres_data`、`myagent_milvus_data` 命名卷；端口仅绑定本机。Milvus 采用内嵌 etcd 和本地存储，配置参考[官方 standalone 脚本](https://github.com/milvus-io/milvus/blob/v2.6.11/scripts/standalone_embed.sh)。`docker compose stop` 停止存储，`docker compose up -d --wait` 恢复；不要使用 `down -v`，它会删除数据卷。

本地客户端 token 保存在被忽略的 `.env.client`，可执行 `set -a; source .env.client; set +a` 加载 `MYAGENT_TOKEN`。服务端 `.env` 与该客户端文件均需保密。

Python 3.12+，使用 uv 管理依赖；本机部署，支持服务端登记的多个调用者身份；仍为单进程、单 worker。

```sh
uv sync --locked --all-groups
cp .env.example .env
uv run --locked uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --workers 1
```

- `GET /health`：返回 `200 {"status":"ok"}`，不访问模型或存储。
- `GET /health/ready`：并行探测 PostgreSQL、官方 checkpoint 表与 Milvus；全部可用返回 200，否则返回 503，检查项为 `ok / not_configured / unavailable`。单项默认 3 秒超时，不调用模型、不执行 DDL。
- [Swagger](http://127.0.0.1:8000/docs)：健康检查、创建会话、JSON/SSE 问答与公开历史。

不配置数据库和模型也能启动进程；存储未配置时就绪返回 503。`.env.example` 的连接参数均为注释示例，需要按部署填写。应用在工厂调用时读取配置，环境变量优先于 `.env`，模块导入不读取密钥或联网。

## 调用者认证与资源归属

所有 `/api/v1/` 业务接口必须携带 `Authorization: Bearer <token>`。`/health`、`/health/ready`、`/docs` 和 OpenAPI 保持公开。未配置认证时业务接口返回 503 `auth_not_configured`；缺少/无效 token 返回 401 `unauthenticated` 和 `WWW-Authenticate: Bearer`。不从查询参数、请求体或用户 ID Header 读取身份。

服务端 `AUTH_TOKENS` 为“token 的 SHA-256 小写十六进制摘要 → 调用者 UUID”的 JSON 对象。使用标准库生成一个调用者身份及高熵 token（输出的原始 token 仅交给调用方保管）：

```sh
python3 - <<'PYTOKEN'
import hashlib, json, secrets, uuid
token = secrets.token_urlsafe(32)
print("客户端 token:", token)
print("服务端 AUTH_TOKENS:", json.dumps({hashlib.sha256(token.encode()).hexdigest(): str(uuid.uuid4())}))
PYTOKEN
```

把第二行的 JSON 值配置到服务端环境或本地 `.env` 的 `AUTH_TOKENS`，不要提交凭据。客户端设置 `MYAGENT_TOKEN` 后，以下 curl 示例携带该原始 token。UUID 是稳定身份；轮换 token 时保留相同 UUID，撤销时移除对应摘要，配置更新后重启生效。认证在每次请求开始验证，在途请求不会因配置修改立即取消。

新会话和知识库自动归创建者所有；文档与片段继承知识库归属，没有共享/管理员旁路接口。访问他人的资源与不存在的资源统一返回 404；会话创建、执行前和每次 Agent 知识工具调用都会验证知识库归属。请求不能自行指定 owner、thread_id 或工具权限。

已有数据库先显式迁移至最新 head（包含 `0003` 归属和 `0004` 审批）。旧会话/知识库的 `owner_id` 为 NULL，任何调用者均无法访问；经运维确认后在同一事务中分配给正确的调用者。下面是**整库旧数据确属同一调用者**时的模板，执行前替换 UUID 并核对数据；多用户数据须逐项分配：

```sql
BEGIN;
UPDATE knowledge_bases SET owner_id = '<owner-uuid>'::uuid WHERE owner_id IS NULL;
UPDATE sessions SET owner_id = '<owner-uuid>'::uuid WHERE owner_id IS NULL;
COMMIT;
```

分配后服务仍会核对会话知识范围，跨所有者关联不能使用。`0003` 降级会丢弃归属信息，再次升级后全部变为未归属，不能用于保留权限的生产回滚。

当前是会话和知识资源的所有者隔离，不含账号注册、OAuth/JWT、角色/共享授权、配额或多实例支持。`WORKSPACE_ROOT` 和运行时技能由服务端统一维护，属于所有已认证调用者可用的共享能力，不提供个人文件目录隔离。扩大到互联网访问时需部署 HTTPS 与相应入口访问控制。

## 模型与存储配置

聊天模型使用 OpenAI 兼容接口，通过 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL` 配置。Embedding 独立通过 `EMBEDDING_BASE_URL`、`EMBEDDING_API_KEY`、`EMBEDDING_MODEL`、`EMBEDDING_DIMENSION` 配置。不会隐式选择模型或自动重试请求。客户端工厂已验证异步文本流与 embedding 请求映射，健康检查不构建或调用模型。

Embedding 维度记录为服务端配置，必须匹配模型实际输出；为兼容不接收 `dimensions` 的服务，当前不将该字段发送给模型。M3 校验实际返回的向量数量、维度与有限非零数值，Milvus 向量维度至少为 2。

外部存储使用 `DATABASE_URL`、`MILVUS_URI`、可选 `MILVUS_TOKEN` 和 `MILVUS_DATABASE`。已在隔离 PostgreSQL 16、Milvus 2.6.11 中验证基线；应用采用 psycopg 异步连接池、官方 `AsyncPostgresSaver` 和原生 `AsyncMilvusClient`。没有自动创建本地数据库或驻留数据库容器。

在已配置的目标 PostgreSQL 上，由运维显式初始化官方 checkpoint：

```sh
uv run --locked python -m scripts.init_checkpoint
```

此命令会创建/更新官方 checkpoint 表。业务表由独立 Alembic 迁移管理，`0001` 创建 `sessions` 和 `turns`，`0002` 创建三张知识表，`0003` 为会话/知识库添加归属字段，`0004` 增加审批表和暂停状态；应用启动不自动执行结构升级。Alembic 只读进程环境中的 `DATABASE_URL`，不会读取 `.env`：

```sh
uv run --locked --group migration alembic history
uv run --locked --group migration alembic upgrade head --sql
```

真实服务的地址、模型名和密钥由部署方配置，当前没有进行收费模型调用。

## 会话与流式问答

部署前给进程设置 `DATABASE_URL`，执行 `uv run --locked --group migration alembic upgrade head`，再运行上述 checkpoint 初始化命令；两者都不会在应用启动时自动迁移。配置聊天模型后即可问答，不要求 embedding 或 Milvus 用于通用对话。健康就绪仍为 M1 的存储基线探测，不代表会话或知识能力全部就绪。

```sh
curl -s http://127.0.0.1:8000/api/v1/sessions -H "Authorization: Bearer $MYAGENT_TOKEN" -H 'Content-Type: application/json' -d '{}'
# 用返回的 session_id 替换 <session-id>，每次发送只提交新消息。
curl -N http://127.0.0.1:8000/api/v1/sessions/<session-id>/messages/stream \
  -H "Authorization: Bearer $MYAGENT_TOKEN" -H 'Content-Type: application/json' -H 'Accept: text/event-stream' -d '{"message":"你好"}'
curl -s http://127.0.0.1:8000/api/v1/sessions/<session-id>/messages -H "Authorization: Bearer $MYAGENT_TOKEN"
```

JSON 问答使用同一路径去掉 `/stream`。SSE 的 `delta`/`tool` 是进度，`done` 表示 checkpoint 与公开问答都已提交，`interrupt` 表示已持久化、等待知识入库审批；`error` 表示失败。未收到终止事件时先查询历史，不自动重发。失败/取消会话返回 409，创建新会话继续；已完成会话可在应用重建后续聊。

可选配置 `WORKSPACE_ROOT` 启用 `read_file`、`glob`，未配置时不登记文件工具。工具仅允许工作区相对路径，拒绝符号链接、`.env*`、常见私钥及凭据目录；`CREDENTIAL_DIRECTORIES` 为额外拒绝的目录名称 JSON 数组。每次输出最多 20000 字符，glob 扫描最多 2 秒；文件 I/O 在线程中执行，取消等待不强制终止底层线程。服务只运行一个 worker，单轮 120 秒、最多 20 次模型调用、每会话最多 50 轮。

## 文本知识库与直接检索

配置 PostgreSQL、Milvus 和独立 embedding 客户端，显式迁移到最新 head 后可使用知识接口，无需配置聊天模型：

```sh
curl -s http://127.0.0.1:8000/api/v1/knowledge-bases \
  -H "Authorization: Bearer $MYAGENT_TOKEN" -H 'Content-Type: application/json' -d '{"name":"接入文档"}'
# 将 <kb-id> 替换为返回的 knowledge_base_id。
curl -s http://127.0.0.1:8000/api/v1/knowledge-bases/<kb-id>/documents \
  -H "Authorization: Bearer $MYAGENT_TOKEN" -H 'Content-Type: application/json' \
  -d '{"title":"接入说明","content":"服务提供 HTTP API，部署前须配置存储并执行迁移。","source":"部署手册"}'
curl -s http://127.0.0.1:8000/api/v1/knowledge-bases/<kb-id>/search \
  -H "Authorization: Bearer $MYAGENT_TOKEN" -H 'Content-Type: application/json' -d '{"query":"如何接入服务？","top_k":5}'
```

只接收文本/Markdown，source 是标签；正文最多 100000 字符，知识接口请求体最多 1 MiB。采用官方递归字符分块器，块长 800、重叠 120；每库固定 embedding 身份、维度和索引配置，首次入库/检索按需创建独立 Milvus collection，采用 FLAT / COSINE / Strong。score 是余弦相似度，不是置信概率。检索只回填 PG 中 ready 且版本匹配的原文。

导入和索引重试在当前请求内执行，总时限 120 秒。失败响应附 document_id，可 GET `/api/v1/knowledge-bases/<kb-id>/documents/<document-id>` 查询，再 POST 同一路径的 `/index` 显式重试；复用原 chunk ID。DELETE 同一文档路径完成逻辑删除与向量清理；清理失败可重复 DELETE，原文仍保留在 PG。应用启动将遗留活动状态改为可重试失败。更改 embedding 端点、模型或维度会拒绝使用旧索引，当前没有在线重建接口。

## Agent 知识问答与引用

知识导入后，创建会话时指定范围，再通过现有 JSON 或 SSE 消息接口问答：

```sh
curl -s http://127.0.0.1:8000/api/v1/sessions \
  -H "Authorization: Bearer $MYAGENT_TOKEN" -H 'Content-Type: application/json' -d '{"knowledge_base_ids":["<kb-id>"]}'
curl -N http://127.0.0.1:8000/api/v1/sessions/<session-id>/messages/stream \
  -H "Authorization: Bearer $MYAGENT_TOKEN" -H 'Content-Type: application/json' -H 'Accept: text/event-stream' \
  -d '{"message":"根据接入文档说明部署步骤，并标注来源"}'
```

创建请求最多 20 个知识库 ID，去重后固定到会话；默认空范围用于通用对话。Service 在创建和每轮执行前核对知识库及索引配置。Agent 使用官方 `ToolRuntime` 上下文与动态提示词获取范围摘要，通过 `search_knowledge` 搜索，必要时用 `read_document` 补读锚点及前后各一个片段；范围检查和 PG 可见性校验均由知识 Service 执行。工具输出最多 20000 字符，超限使本轮失败。

回答使用 `[n]` 引用本轮实际返回的证据；Service 拒绝未知或历史沿用编号，只保存回答实际引用的来源。JSON、SSE `done.citations` 与公开历史中的引用一致。SSE 增量为预览，无效引用以 `error` 结束且不进入成功历史。来源校验不证明每句话的语义正确性；真实模型的检索与回答质量需另行评估。

## Agent 知识入库审批

Agent 可调用 `import_knowledge(proposal)` 提出文本入库请求，proposal 包含 knowledge_base_id、title、content、source。范围限定为当前会话的知识库，每轮最多一次独立提案；目标必须归当前调用者所有。工具使用官方 HITL 暂停，审批前不会创建文档。

JSON 问答暂停时返回 202，例如 `{"session_id":"…","status":"awaiting_approval","approval_id":"…","expires_at":"…"}`；SSE 以同字段的 `interrupt` 结束，不发 done。此时请求已结束，执行锁已释放，普通新消息返回 409。只有最终完成问答才进入公开历史。

会话所有者通过以下接口查看、处理审批，均要求原有 Bearer Token：

- `GET /api/v1/sessions/<session-id>/approval`：最近一项审批。
- `GET /api/v1/sessions/<session-id>/approvals/<approval-id>`：指定审批；返回完整待写 action、有效期、决定状态及预分配 document_id，供用户核对。此处显式展示待审批正文，SSE 不自动输出正文。
- `POST /api/v1/sessions/<session-id>/approvals/<approval-id>/resume`：提交 `{"decision":"approve"}` 或 `{"decision":"reject"}`，恢复同一轮并返回最终 JSON。
- 同一路径增加 `/stream`：使用 SSE 恢复。

```sh
curl -s http://127.0.0.1:8000/api/v1/sessions/<session-id>/approvals/<approval-id> \
  -H "Authorization: Bearer $MYAGENT_TOKEN"
curl -N http://127.0.0.1:8000/api/v1/sessions/<session-id>/approvals/<approval-id>/resume/stream \
  -H "Authorization: Bearer $MYAGENT_TOKEN" -H 'Content-Type: application/json' \
  -d '{"decision":"approve"}'
```

提案快照不可由客户端编辑，只可原样批准或拒绝；15 分钟后过期（查看/决定时检查），过期返回 410 并将该轮失败、阻断会话续聊。重复决定返回 409；他人查询/决定返回 404。决定会核对持久化中断、工具调用及原始参数，写入时再次验证 owner 与范围。拒绝由官方 middleware 跳过工具并通知模型继续回答。

等待审批不占用 120 秒执行时间；剩余时长、模型调用次数（含摘要）和本轮证据在暂停时持久化，恢复后继续共用每轮 20 次预算。应用重启可恢复尚未决定的审批。已经接受的决定不会被重复执行；恢复执行中断后转 needs_recovery，不自动重放。

批准表示允许写入，最终问答与知识写入不是跨 PG/Milvus/checkpoint 的单一事务：入库可能成功而后续回答或公开提交失败。通过审批中的固定 document_id 查询文档；失败索引沿用现有 `/index` 显式重试接口。相同审批复用同一 document_id，已有相同 ready 文档直接返回，未完成记录不自动另建一份。不能因没收到 done 就重新发送入库请求。

部署前显式迁移至 `0004`。降级会删除审批记录，并把暂停轮次转换为失败；此后不能恢复其 checkpoint。当前支持的写操作为文本知识入库，其他写工具、Shell 与通用任务恢复仍待具体需求。


## 经审批的隔离文件写入（M6.3）

设置 `FILE_OUTPUT_ROOT` 为服务专用的本地输出目录后，Agent 增加 `write_sandbox_file(proposal)`；未配置时不登记。输出位置为 `<FILE_OUTPUT_ROOT>/<owner UUID>/<文件名>`，不同会话同所有者共享文件，其他调用者不可通过工具访问。目录应仅由本服务管理，不得指向源码、WORKSPACE_ROOT、凭据或其他应用数据目录；外部程序同时修改该目录不在并发保证内。

proposal 包含 `path`（单层普通文件名）、`content`（UTF-8 文本最多 20000 字符）、`mode`（overwrite/append，默认 overwrite）与 `expected_sha256`。摘要为 null 时仅允许创建新文件；覆盖或追加已有文件必须携带原文件 SHA-256。`read_sandbox_file(path)` 读取本人输出文件，返回正文与摘要，供下一轮提案使用。拒绝路径穿越、符号链接、隐藏文件和私钥名称；不创建任意子目录，不执行文件。

复用会话审批查询与 JSON/SSE resume：批准前不写文件，原样批准或拒绝；每轮最多一个写提案（知识入库和文件写入合计）。审批仍为 15 分钟、所有者限定、一次消费，绑定工具名、参数与 checkpoint。批准时再次检查摘要，文件变化则本轮失败且不覆盖。使用临时文件和原子替换，写入结果只含文件名、字节数和新摘要；SSE 工具进度不输出正文。文件写入成功后若模型回答或公开提交失败，文件可能已保存，应先读取确认，禁止自动重放。

本阶段实现文件创建、覆盖、追加和读取；Shell、脚本执行及文件删除未启用。运行仍限单进程单 worker。审批存储沿用现有 `knowledge_approvals.action` JSONB，无新迁移；文件审批中的 `document_id` 是沿用表结构的预留标识，不表示知识文档。

## 运行时技能与上下文压缩

设置 `RUNTIME_SKILLS_ROOT` 指向服务端维护的可信目录，例如仓库内 `runtime_skills` 的绝对路径。每项技能位于 `<name>/SKILL.md`，YAML frontmatter 包含与目录名相同的 `name` 和非空 `description`，正文为技能规则；示例见 [中文报告技能](runtime_skills/chinese-report/SKILL.md)。目录名为不超过 64 字符的小写字母、数字及连字符，摘要最多 1024 字符，单文件最多 20000 字符，最多 32 项，目录摘要总长最多 20000 字符。拒绝子目录/文件符号链接与非普通文本；无效配置使启动失败。

启动在线程中读取只读快照，变更后重启生效。动态提示词只公布名称与摘要，模型按需调用 `load_skill(name)` 读取正文；未配置或目录为空时不登记工具。技能仅提供指令，不执行附件或脚本、不增加文件/知识访问权限。开发助手的 `.agents/skills` 不自动接入产品。

现有 JSON/SSE 消息接口直接使用这些能力，例如发送“请按 chinese-report 技能整理本轮资料”。SSE 只公布 `load_skill` 的开始/完成进度，工具正文不作为事件返回；无额外技能管理接口。技能选择和规则遵循由模型完成。

官方 `SummarizationMiddleware` 默认在历史达到约 8000 token 时压缩，保留最近 6 条消息，并由官方算法保护工具调用/结果配对。可通过 `SUMMARY_TRIGGER_TOKENS`、`SUMMARY_KEEP_MESSAGES` 调整（均为正整数）。阈值是历史估算量，不是完整请求的精确 token 上限；近期消息或单条大消息可能无法压缩。摘要使用同一个聊天模型、异步非流式调用，无自动重试；与 Agent 调用共用每轮 20 次及 120 秒预算。摘要失败或为空时本轮失败。

压缩结果由原 checkpointer 持久化，公开历史保留原问答及引用。每轮的知识范围、系统规则和技能目录重新注入；历史摘要中的引用仍须本轮重新检索。摘要不进入 SSE 文本或公开历史。压缩质量依赖实际模型，当前以模型替身验证行为。

## 验证

```sh
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest
```

默认无需密钥，包含本机临时端口的真实 SSE 验证，存储集成测试未配置时跳过。M2 PG 测试先对独立测试库执行 Alembic upgrade head，再只设置 `MYAGENT_TEST_DATABASE_URL` 运行 `pytest -m integration`；不需要 Milvus。对独立测试库和独立 Milvus 实例设置 `MYAGENT_TEST_DATABASE_URL`、`MYAGENT_TEST_MILVUS_URI` 后，执行 `uv run --locked pytest -m integration`。该测试会运行官方 checkpoint 初始化、写入与清理测试 thread，以及创建/删除随机测试 collection；不可指向业务存储。M3 另覆盖知识导入、范围/版本校验、索引提交失败回滚、重试与删除；所有真实 PG 测试均需先迁移至 head。M4 的 `tests/test_rag.py` 覆盖官方图的工具往返、范围、引用、实时 SSE 及 PG/Milvus 重建验证。

## 文档与目录

- [AGENTS.md](AGENTS.md)：编程约定与分层边界。
- [项目规格](docs/specification.md)：接口与错误契约。
- [分层架构](docs/architecture.md)：依赖方向、持久化和异步边界。
- [项目规划](docs/plan.md)：阶段任务与实际验收记录。
- [开发规范](docs/development.md)：工作流、迁移和验证要求。

`app/main.py` 组装应用，`app/core/` 管理配置、客户端与生命周期；健康功能分别位于 `routers/health_router.py`、`services/health_service.py`、`repos/health_repo.py`、`models/health.py`、`views/health_view.py`。无请求参数的健康接口无需空 Controller。会话功能按相同分层组织，`app/agent/` 负责官方图与只读工具；`migrations/` 管理业务迁移，`scripts/init_checkpoint.py` 是独立运维入口。

参考本地 WeKnora 的业务流程与 `learn-claude-code/langchainStudy` 的官方框架用法，不修改或运行参考项目。开发使用 [avoid-overkill](https://github.com/6Kmfi6HP/avoid-overkill/tree/main/skills/avoid-overkill)，本机安装于 `~/.codex/skills/avoid-overkill`；它约束开发助手，未接入产品 Agent 运行时。

## 经审批的隔离 Python 与文件处理（M6.4）

用户确认用途为运行 Python 脚本和文件处理。配置 `PYTHON_SANDBOX_IMAGE` 为已安装可信镜像的完整 `sha256:<64位摘要>` 后登记 `run_python(proposal)`；不配置则不登记，不回退宿主执行。镜像须提供 python3，禁止内置凭据或自动卷，建议使用专用最小 Python 镜像；服务进程需要 Docker CLI 和 daemon 权限。配置指向服务端受控环境，禁止接收客户端镜像、Docker 参数或任意挂载路径。Docker 参数依据[官方运行文档](https://docs.docker.com/engine/containers/run/)。

proposal 包含 `code`（1–20000 字符）与 `inputs`（最多 10 个“本人输出文件名 → SHA-256”条目，默认空）。先用 read_sandbox_file 获取摘要；审批展示完整代码和输入摘要。沿用原有所有者认证、15 分钟、原样批准/拒绝、一次消费、checkpoint 绑定和本轮剩余预算；与知识/文件写入合计每轮最多一次提案。批准执行前重读本人的文件并核对摘要，变化或不存在则失败；不读取其他所有者文件。

每次执行新建禁网容器，不挂载宿主目录、Docker socket、凭据或工作区；非 root UID/GID 65534、只读根目录、drop ALL capabilities、no-new-privileges，保留 Docker 默认 seccomp。CPU 1 核、内存/交换总限 128 MiB、32 个进程，/work 为 16 MiB noexec/nosuid/nodev 临时文件系统，单文件 1 MiB 限制；只通过 stdin 复制指定文本输入，固定启动 python3 -I -B。脚本总执行限 30 秒（还受本轮剩余时间约束），stdout/stderr 合并最多 20000 字节。超时、取消、输出超限或非零退出使本轮失败，finally 强制删除本次容器；不重试脚本。

脚本可使用镜像中已有 Python 库处理临时文件，结果须 print 返回；仅成功退出才把结果交给模型。工具正文与代码不进入 SSE 工具进度，模型可在最终回答中表达处理结果。容器文件全部丢弃，原始文件不被修改；需要持久化结果时在下一轮通过现有 write_sandbox_file 另行审批。本阶段支持文本文件副本处理，不增加任意 Shell、在线 pip、二进制文件导出、持久化目录挂载或宿主执行。

容器隔离依赖可信 Docker daemon/镜像和宿主内核，不宣称虚拟机级隔离；服务异常退出或 daemon 不可用时无法保证即时清理，运维按 myagent-python- 前缀核查遗留容器。服务仍仅单进程单 worker。无新数据库迁移，pending 快照复用现有审批存储；running 不自动重放。


## M6.5 知识研究子 Agent

通过现有 JSON/SSE 问答请求委派多步知识研究与资料整理，例如“研究当前知识库的部署要求，整理步骤并标注来源”。主 Agent 可调用 research_knowledge(task)，子 Agent 仅能搜索及补读当前会话的知识库。每次只收到委派任务和可信知识范围，独立消息，不保存独立会话，不向其授予写入、Python 或递归委派权限。

复用当前聊天模型与本轮 20 次模型调用、120 秒执行预算，超时或断连取消整个未完成执行。子 Agent 返回最长 20000 字符的研究报告，证据编号并入本轮 evidence，最终回答沿用既有引用校验和公开历史提交。研究失败不返回成功，未知引用拒绝。无命中时明确说明证据不足。

SSE 仅公开委派工具开始/完成；不公开任务参数、子 Agent 文本增量或工具正文。主 Agent 的最终回答可以使用研究结论与引用。现有知识归属及范围校验对每次子 Agent 工具调用同样生效。无需新配置、迁移或 HTTP 接口。

## 长期记忆（M6.6）

保存用户明确要求记住的偏好与事实，按认证所有者跨会话共享，与会话 checkpoint、公开历史及 RAG 知识分开。部署前显式执行业务迁移到 `0005`；不需要 embedding 或 Milvus。

- `POST /api/v1/memories`：用户直接保存 `{"content":"回答优先使用中文"}`，返回 201。
- `GET /api/v1/memories?query=中文&limit=10&offset=0`：查询本人记忆；query 是不区分大小写的字面子串，空串按最近创建顺序列出，limit 为 1–20。
- `GET /api/v1/memories/{id}`：查看本人单项记忆；他人和不存在统一 404。
- `DELETE /api/v1/memories/{id}`：物理删除该记忆，返回 204；再次删除返回 404。

所有接口使用原有 Bearer Token；正文不接受 owner 字段，每条 1–1000 字符。修改记忆使用删除旧项后新增。直接 HTTP 保存是用户明确操作，不进入 Agent 审批。

在问答中要求“请记住我偏好中文回答”，Agent 可通过 `remember(proposal)` 提案，沿原有审批查看和 JSON/SSE resume 接口原样批准/拒绝。批准前不保存，一轮与其他写入合计最多一个提案，15 分钟到期，重复决定不重复保存。审批的 `document_id` 为记忆预分配 ID，不表示知识文档。`recall_memories(query)` 最多读取本人最近十项，模型按需调用；知识研究子 Agent 没有记忆工具。没有自动从每轮对话提取记忆。

删除后后续记忆查询不可见；已出现在历史、checkpoint、审批快照及在途模型上下文中的内容仍保留，删除接口不提供全链路遗忘。审批快照会保存提案正文，模型读取的记忆会进入当前会话 checkpoint，最终回答也可能引用其内容。记忆是用户数据，不能授予新权限。SSE 不自动输出记忆正文或工具参数，最终回答可以表达相关偏好。保存与问答完成不是单一事务，恢复失败后先查询记忆，不盲目重发。

## 经审批的隔离 Shell（M6.7）

配置 `SHELL_SANDBOX_IMAGE=sha256:<可信本地镜像完整ID>` 后登记 `run_shell(proposal)`，镜像必须含 `python3` 和 `/bin/sh`，未配置时不登记。proposal 为 `command`（1–20000 字符）和可选 `inputs`（最多 10 项本人输出文件名到 SHA-256 的映射）。例如 `{"command":"cat data.txt | tr a-z A-Z","inputs":{"data.txt":"<文件摘要>"}}`。文件副本在 `/work`，批准时重新核对归属与摘要。

复用现有审批查看与 JSON/SSE resume，原样批准前不执行；每轮与其他写工具合计最多一次，15 分钟过期、所有者限定、重复决定不再执行。恢复继续使用本轮剩余模型/时间预算。SSE 工具事件不包含命令、输入正文或原始输出；最终回答可表达处理结果。

命令通过容器 `/bin/sh -c` 执行，支持管道和重定向。沿用 PythonRunner 的一次性 Docker：禁网、非 root、只读根目录、无宿主挂载或环境透传、128 MiB 内存、1 CPU、32 PID、16 MiB 工作区；最长 30 秒且受本轮剩余时间约束，合并 stdout/stderr 最多 20000 字节。非零退出、超时、超量或取消使本轮失败并清理容器，无宿主执行回退。仅镜像预装命令可用，不在线安装依赖。

容器文件全部丢弃，输入原件不变；持久化结果需下一轮单独申请文件写审批。本阶段不提供宿主项目构建、网络访问、目录挂载、文件删除或二进制导出，不修改部署配置。审批沿用现有 action JSONB，无新增迁移；部署仍需现有 0005，并只运行一个 worker。

## 资源管理（M7）

显式迁移到 `0006` 后，知识库、库内文档、会话均提供 GET 分页列表；支持 PATCH 修改知识库名称、文档 title/source、会话名称，以及 DELETE 删除知识库或会话。列表参数 `limit=20&offset=0&query=`，返回 items、limit、offset、has_more；文档可按 status 筛选。所有接口继续验证所有者。

删除采用逻辑删除，保留 PG 原文、历史、checkpoint 和审批；整库删除同时清理 Milvus collection，失败可重试。会话运行中或待审批不可删除；知识库仍被未删除会话引用时须先删除会话。详细接口、冲突码及保留边界见 [规格](docs/specification.md#m7资源管理接口2026-12-02)。

## PDF、Word 上传（M8）

上传可提取正文的 PDF 或 `.docx`，必填 title，可选 source；未传 source 时使用去目录后的文件名：

```sh
curl -X POST 'http://127.0.0.1:8000/api/v1/knowledge-bases/<kb-id>/documents/upload' \
  -H "Authorization: Bearer $MYAGENT_TOKEN" \
  -F 'title=接入手册' \
  -F 'file=@/本机路径/manual.pdf'
```

单文件最多 10 MiB、正文最多 100000 字符，解析和索引共用 120 秒；成功返回 201 与 ready 文档，可继续直接搜索或在会话中引用。PDF 保留页标记，DOCX 提取正文段落与普通表格；原二进制不持久化。扫描件 OCR、加密 PDF、旧 `.doc` 和复杂版式完整提取不在本阶段范围。错误码、页数/展开上限及取消边界见 [M8 规格](docs/specification.md#m8pdfdocx上传与解析2026-12-02)。

## 检索评测（M9.1）

已提供 12 篇固定文档、23 个问题及 HTTP 评测脚本，记录证据 Recall@K、MRR@K、分类结果与客户端搜索耗时。已有虚拟环境中运行 `.venv/bin/python -m scripts.evaluate_retrieval --describe` 可离线检查样例与预计调用量；实际评测使用独立环境的现有知识接口。

参数、指标、清理语义与真实模型调用量见[评测说明](evaluations/retrieval/README.md)。本轮验证使用确定性 embedding，真实语义基线待单独执行；尚未引入混合检索、reranker 或查询改写。
