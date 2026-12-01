# myAgent

基于 FastAPI + LangChain 的 Agent / RAG HTTP 服务。按 Router、Controller、Service、Agent、Repo、Model、View 分层；PostgreSQL 保存业务数据和官方 checkpoint，Milvus 负责向量检索。

**当前阶段：M1–M5、M6.1 认证/归属及 M6.2 知识入库审批已完成。支持持久化会话、Agent/SSE、文本知识入库与检索、可追溯引用，以及运行时技能、上下文压缩和按调用者隔离的会话/知识访问。**

## 本地启动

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
