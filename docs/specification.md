# 项目规格与 HTTP 草案

更新日期：2026-12-01。状态：M1–M5、M6.1 认证与资源归属、M6.2 知识入库审批已实现，包含 Agent 知识工具、引用、运行时技能与上下文压缩。

## 已确认需求与规划选择

已确认：使用 LangChain + FastAPI，只提供 HTTP；Agent 问答必须支持 SSE 流式返回，纳入 M2；严格按 Router 路由适配、Controller 纯参数校验、Service 业务逻辑、独立 Agent、Repo 简单存储操作、Model 纯数据结构分层，所有新增逻辑必须遵守；业务数据库为 PostgreSQL，RAG 向量数据库为 Milvus；参考本地 WeKnora 的 Agent 实现和原有 LangChain 教程。用户已要求开始执行计划，M4 已完成；用户随后明确授权 M5 两项、M6.1 认证/归属，以及 M6.2 Agent 知识入库审批。运维迁移命令不作为产品交互式 CLI。

本地参考：

- `/Users/chaowei/Desktop/Projects/coding/golang/WeKnora`：会话装配、模型/工具交互、知识搜索、原文补读与引用处理。
- `/Users/chaowei/Desktop/Projects/coding/python/learn-claude-code/langchainStudy`：LangChain 原生 Agent、工具、middleware 与 checkpoint 用法。

建议首版目标为**持久化会话 + Agent 工具调用 + 文本知识入库 + Milvus 检索 + 带引用的 RAG 问答**，按 M1–M4 分阶段验收。以下具体接口、默认限制和业务方向属于规划选择；用户确认聊天模型采用可配置的 OpenAI 兼容接口，embedding 也可配置；实际模型名、地址及维度由部署方填写。

| 范围 | 建议行为 |
| --- | --- |
| 部署 | 单体 FastAPI，本机登记调用者、单进程、单 worker |
| Agent | `create_agent` 管理执行循环，工具采用 `@tool`，HTTP 链路异步执行 |
| 模型 | 分别配置一个聊天模型和一个 embedding 模型；不要求二者同供应商，不静默切换模型 |
| 会话 | PG 保存会话/轮次与公开结果，官方 PG checkpointer 保存完整 Agent 状态 |
| RAG | PG 保存原文/chunk/状态；Milvus 保存向量及过滤字段，原文和业务有效状态以 PG 为准 |
| 工具 | M2 保留受限 `read_file`、`glob`；M4 加入 `search_knowledge`、`read_document`，均只读 |
| 结果 | SSE 增量返回公开文本与工具进度，完成事件携带最终回答及引用；保留 JSON 完整结果接口，均在当前请求执行，不引入后台任务队列 |
| 文档 | FastAPI OpenAPI；Swagger 用于接口调试 |

RAG 主线先支持文本/Markdown 内容；混合检索、重排、写工具、Shell、子 Agent、长期记忆、角色/共享授权及多实例是后续候选。

## M1 健康接口与配置（已实现）

`GET /health` 固定返回 HTTP 200 与 `{"status":"ok"}`，不访问模型或存储。

`GET /health/ready` 检查 PostgreSQL 连接、官方 checkpoint 四张表是否存在及 Milvus collection 列表读取。全部成功返回 HTTP 200：

```json
{"status":"ready","checks":{"postgres":"ok","checkpoint":"ok","milvus":"ok"}}
```

未配置或故障时返回 HTTP 503、`status: not_ready`，对应检查项为 `not_configured` 或 `unavailable`；不附连接串或底层异常文本。三项并发检查，每项受 `STORAGE_TIMEOUT_SECONDS` 约束，默认 3 秒，可配置范围 `(0, 30]`；取消向上传播。就绪不代表模型已配置、业务迁移完成或 RAG 可用，尚未实现的能力不纳入健康证明。

服务端分别配置 `LLM_BASE_URL / LLM_API_KEY / LLM_MODEL` 与 `EMBEDDING_BASE_URL / EMBEDDING_API_KEY / EMBEDDING_MODEL / EMBEDDING_DIMENSION`。两类客户端均通过 OpenAI 兼容接口调用，不隐式选模型或切换供应商。embedding 维度在 M3 与实际输出核对（Milvus 至少为 2），不作为 API 的 `dimensions` 参数发送。完整变量与存储参数见根目录 `.env.example`；环境优先于本地 `.env`，HTTP 不接受模型或存储连接参数。

## 会话接口（M2 已实现）

| 方法 | 路径 | 预期行为 | 阶段 |
| --- | --- | --- | --- |
| GET | `/health` | 进程存活检查，不请求模型 | M1 |
| GET | `/health/ready` | 检查当前启用能力所需存储，未就绪返回 503 | M1 |
| POST | `/api/v1/sessions` | 创建服务器生成的会话 ID | M2；知识库范围在 M4 启用 |
| POST | `/api/v1/sessions/{session_id}/messages` | 提交一条新消息，等待 Agent 完成并返回 JSON | M2 |
| POST | `/api/v1/sessions/{session_id}/messages/stream` | 提交一条新消息，通过 SSE 返回增量文本、工具进度及最终结果 | M2 必选；知识引用在 M4 启用 |
| GET | `/api/v1/sessions/{session_id}/messages` | 查询已完成轮次的公开消息 | M2 |

### 创建会话

创建请求接收可选 `knowledge_base_ids`（最多 20 个 UUID，去重后保存），默认 `[]` 表示通用对话。请求示例：

```json
{"knowledge_base_ids": ["<kb-id>"]}
```

Service 检查知识库存在、允许访问且索引配置可用，将范围固定到会话；不能把客户端提供的 ID 当作权限证明。会话不接受任意模型配置、system prompt、工作目录、工具列表或内部 thread/checkpoint 标识。范围不随模型的工具参数扩大，首版不提供范围修改接口。只能选择归当前调用者所有、已存在且配置兼容的知识库；归属由可信认证依赖传入 Service。每轮开流前重新检查已保存范围的配置，失败不创建运行中轮次。

创建成功返回 HTTP 201：

```json
{"session_id": "<server-generated-id>"}
```

### 发送消息与引用

请求体：

```json
{"message": "根据知识库说明如何接入这个服务，并标明来源"}
```

`message` 为非空白文本，初始上限 20000 字符；客户端不提交完整历史。M2 完成后返回 HTTP 200，`citations` 为空；M4 可返回知识引用：

```json
{
  "session_id": "<server-generated-id>",
  "status": "completed",
  "answer": "服务提供 HTTP 接口，按文档配置连接后启动。[1]",
  "citations": [
    {
      "id": "1",
      "knowledge_base_id": "<kb-id>",
      "document_id": "<document-id>",
      "chunk_id": "<chunk-id>",
      "title": "接入说明",
      "source": "接入文档"
    }
  ]
}
```

引用对应本轮 `search_knowledge` 或 `read_document` 实际返回的片段。Service 校验回答中 `[n]` 与证据映射，只返回被回答引用的有效条目；不信任模型自行生成的文档 ID。`[n]` 中 n 为十进制数字，编号仅对本轮有效，重复标记只返回一项；历史证据需本轮重新读取。未知引用标识返回 `invalid_citation`（JSON 为 502，开流后为 SSE error）并失败，不自动删除伪造标识后返回成功。引用有效性校验不等于已验证回答每句话的语义正确性，后者通过样例评估。

指定知识库的证据型问题需要使用检索工具；未获得证据时明确说明不足，不编造知识来源。通用对话或文件工具回答允许 `citations: []`。无命中是正常工具结果，embedding/Milvus/PG 失败属于执行错误，不能统一转为空结果。

Agent 将 LangChain 结果转换为 Model 中定义的执行结果，Service 完成引用校验；View 从 Service 返回的公开数据生成 JSON/SSE，不直接返回 LangChain 对象、内部推理或工具全文。知识内容是数据，不得成为扩大工具权限的指令。

### SSE 流式问答（M2 必选）

`POST /api/v1/sessions/{session_id}/messages/stream` 与 JSON 发送接口使用相同请求体和参数限制，客户端发送 `Content-Type: application/json`、`Accept: text/event-stream`。两种接口共享会话锁、执行预算、checkpoint、结果提交与失败规则；每次 POST 都提交一个新轮次，不能为获取同一回答再调用另一个发送接口。

请求通过校验并由 Service 占用本轮执行后，返回 HTTP 200、`Content-Type: text/event-stream`，按 UTF-8 编码。每个业务事件包含 `event:` 与单行 JSON `data:`，以空行分隔；文本换行由 JSON 转义。响应禁用缓存及代理缓冲，允许框架发送注释心跳；心跳不代表进度或成功，也不重置单轮 120 秒总时限。

| `event` | `data` 字段与语义 |
| --- | --- |
| `start` | `session_id`；连接建立后的首个业务事件，表示本轮已受理 |
| `delta` | `message_id`、`text`；公开助手文本增量，按同一公开消息 ID 顺序追加 |
| `tool` | `tool_call_id`、`name`、`status`（`started` / `completed`）；仅报告已登记工具的执行进度，不包含参数、原始结果或文件内容 |
| `done` | 与 JSON 成功响应相同的 `session_id`、`status: completed`、`answer`、`citations`；引用校验、checkpoint 写入和公开结果提交成功后的唯一成功终止事件；M2 的 `citations` 为 `[]` |
| `error` | `detail: {code, message}`；沿用业务错误码与脱敏说明，是失败终止事件，不再发送 `done` |

工具调用前后可能存在多条助手消息，`delta.message_id` 用于区分这些公开消息；客户端展示增量预览，收到 `done` 后以其中的完整 `answer` 与 `citations` 替换预览。只转发公开文本内容块，排除 reasoning、工具调用参数及工具结果块；不将各次模型输出直接拼接成已完成回答。M4 的引用只在 `done.citations` 中返回校验后的结果，已发出的引用标记仍属预览；校验失败发送 `error`，不把部分内容保存为成功历史。

通用对话成功流示例（各事件之间的空行为协议分隔符）：

```text
event: start
data: {"session_id":"<session-id>"}

event: delta
data: {"message_id":"<public-message-id>","text":"你好"}

event: delta
data: {"message_id":"<public-message-id>","text":"，有什么可以帮助你？"}

event: done
data: {"session_id":"<session-id>","status":"completed","answer":"你好，有什么可以帮助你？","citations":[]}

```

错误和断连契约：

- 发送响应头前完成参数、会话状态、并发及预先可判定的预算校验；失败仍返回标准 HTTP 错误与 JSON，422 保留 FastAPI 默认结构。开流后出现模型、工具、存储、预算或超时错误，HTTP 状态已无法改写；连接可写时发送 `error` 后结束流，不能以 HTTP 200 判断问答成功。
- 正常可写连接以一个 `done` 或 `error` 终止，此后不再发送业务事件。客户端在没有终止事件时遇到 EOF，应视为结果未知；先查询公开历史核对已完成结果，不能自动重发。服务端可能已经提交结果，但终止事件未送达。
- 断连发生在公开结果提交前时，取消本轮异步执行、关闭 Agent 流，由 Service 记录失败/取消并标记会话 `needs_recovery`；完成取消清理后释放执行锁。若提交已成功，保留完成结果，不因发送 `done` 失败而将其改为失败。数据库不可用时沿用遗留 `running` 轮次的恢复规则。
- 首版不提供事件重放、`Last-Event-ID` 续传或自动重连。浏览器客户端使用能提交 POST JSON 并消费响应流的 `fetch`，原生 `EventSource` 不适用于该 POST 请求；调试可使用 `curl -N`。不为 SSE 另建事件表或后台任务。

### 查询公开历史与恢复边界

成功返回 HTTP 200：

```json
{
  "session_id": "<server-generated-id>",
  "messages": [
    {"role": "user", "content": "你好"},
    {"role": "assistant", "content": "你好，有什么可以帮助你？", "citations": []}
  ]
}
```

上例为通用对话；知识问答的助手消息应带与原回答一致的 `citations`。仅查询 PG 中 `completed` 轮次的公开投影；system、工具协议与运行中/失败轮次不作为成功消息展示。首版最多 50 轮，分页按实际需要加入。

已完成会话在服务重启后仍可查询并续聊。中断、失败或取消的轮次可能已经写入部分 checkpoint，首版不承诺回滚或自动恢复：会话标记 `needs_recovery`，后续发送返回 409，已完成历史仍可读，客户端创建新会话继续。启动时识别遗留 `running` 轮次，不静默当作空历史。HTTP 超时后客户端不应自动重发。

## 知识管理与直接检索接口（M3 已实现）

知识管理是调用者显式执行的 HTTP 用例，不作为 Agent 可自行调用的写工具。

| 方法 | 路径 | 预期行为 |
| --- | --- | --- |
| POST | `/api/v1/knowledge-bases` | 创建知识库，返回 201 与 `knowledge_base_id` |
| POST | `/api/v1/knowledge-bases/{kb_id}/documents` | 导入文本并等待索引；成功返回 201 与 `document_id`、`status: ready` |
| GET | `/api/v1/knowledge-bases/{kb_id}/documents/{document_id}` | 查询文档元数据、状态和脱敏失败原因，返回 200 |
| POST | `/api/v1/knowledge-bases/{kb_id}/documents/{document_id}/index` | 显式重试失败的索引；成功返回 200 与 `status: ready` |
| DELETE | `/api/v1/knowledge-bases/{kb_id}/documents/{document_id}` | 排除检索并清理向量；全部完成返回 204 |
| POST | `/api/v1/knowledge-bases/{kb_id}/search` | 直接验证 RAG 检索链路，不调用聊天模型，返回 200 |

创建知识库接收 `{"name": "接入文档"}`；embedding 配置由服务端选定并记录，客户端不指定任意 embedding 地址或 collection。导入接收 `{"title": "接入说明", "content": "文档正文", "source": "接入文档"}`；`source` 是来源标签，不触发 URL 抓取或文件读取。

文本接口边界：单文档 `content` 最多 100000 字符，请求体最多 1 MiB，title/name/source 各最多 200 字符；分块使用 `RecursiveCharacterTextSplitter`，按字符计长，块长 800、重叠 120，使用默认分隔符并保留于块首、去除块首尾空白；配置保存到知识库。知识接口读取请求体时累计字节数，包含无 Content-Length 的分块请求。PDF/DOCX 文件入口见 M8；OCR、网页抓取和原文在线编辑尚未接入，不能传服务器任意路径。

导入/重试在当前请求中等待完成，初始总时限 120 秒。PG 先保存原文/chunk 并标记 `indexing`，向量写入且可检索后才标记 `ready`。失败为 `failed`，业务错误的 `detail` 附 `document_id`，便于后续查询和重试；超时或崩溃留下的向量不视为可用知识。启动时将遗留 `indexing` 标记失败。

显式重试只对 `failed` 文档执行，复用稳定 chunk ID 和索引配置；`ready` 文档返回原状态，不重复插入，正在索引或删除时返回 409。同一文档的索引/删除互斥。重复 POST 导入会创建新文档，不提供内容自动去重或消息自动重试保证。

删除先标记 `deleting`，立即从搜索及原文补读中排除；清理 Milvus 成功后标记 `deleted`。清理失败返回 503 并标记 `delete_failed`，可重复 DELETE；已删除的文档重复删除返回 204，未知 ID 返回 404。启动时遗留 `deleting` 转为 `delete_failed`。首版删除语义是逻辑不可检索和向量清理，不承诺物理擦除 PG 原文、既有回答/引用或 checkpoint 中的片段。

直接搜索请求 `{"query": "如何接入服务？", "top_k": 5}`，query 为非空文本且不超过 20000 字符，top_k 初始默认 5、上限 20。返回 `results`，每项包含知识库/文档/chunk ID、正文、title、source 与 score；score 为 COSINE 余弦相似度，不表示置信概率；索引固定 FLAT，读写可见性使用 Strong。每库独立 collection，由服务端生成名称；首次入库/检索时创建。无命中返回空列表；存储故障返回错误。首版结果只做向量召回、去重、范围/状态校验及 PG 原文回填，混合检索与重排另行验收。 PG 校验可使返回条数少于 top_k，不自动补召回。Embedding 返回数量不符、维度不符、非有限或全零向量均返回 502。身份按服务端 embedding 端点摘要与模型名固定；不同身份/维度不复用向量，返回 409，在线重建接口留待后续。

## Agent 知识工具（M4）

- `search_knowledge(knowledge_base_id, query, top_k=5)`：从会话固定范围中选择一个知识库，返回有界原文和证据标识；query 为非空白文本，最多 20000 字符，top_k 为 1–20。通过注入的可调用对象复用直接搜索的知识 Service。
- `read_document(knowledge_base_id, document_id, chunk_id)`：按检索返回的锚点读取同文档前后各 1 个 chunk；PG 单次联表查询核对知识库、文档/锚点归属、ready 状态与索引版本。

知识 Service 使用工具传入的可信运行时范围校验访问；模型无法提交或扩大该范围。越界操作失败且不查询目标库。每次工具返回 JSON 字符串最多 20000 字符（含元数据），超限使本轮失败，不静默截断。动态提示词要求证据型问题先检索、无命中说明不足；引用校验只核对本轮来源映射，不自动判断问题类型或回答的语义支持程度。

工具参数不能改变知识库授权范围、embedding 配置、Milvus 过滤表达式或工作区。模型可在预算内再次查询和补读；最大模型调用次数不等于框架图步数，M2 必须按锁定版本验证实际预算机制。

## 错误与执行边界

| HTTP 状态 | 场景 |
| --- | --- |
| 404 | 会话、知识库或文档不存在/不在允许范围；重启本身不使已完成会话失效 |
| 409 | 同会话已有执行、会话 `needs_recovery`、文档索引/删除冲突、状态不允许操作或索引配置不兼容 |
| 413 | 知识导入请求体超过大小限制 |
| 422 | 字段缺失、空白内容、字段超长、top_k 越界等输入错误 |
| 429 | 达到单会话轮数或单次模型调用预算 |
| 502 | 聊天/embedding 上游失败或返回不可用结果，包括无效引用 |
| 503 | PG/Milvus 不可用、向量清理失败或依赖未就绪 |
| 504 | 消息轮次或知识索引超过服务端总时限 |
| 500 | 未预期内部错误，响应不暴露堆栈、连接串或凭据 |

业务错误使用 FastAPI `detail` 外层，内部固定 `code`、`message`，有已创建文档时附 `document_id`；请求 schema 定义在 Controller，使用 FastAPI/Pydantic 校验并保留默认 422 结构，不另建顶层错误协议。资源存在性、访问范围和状态等业务校验归 Service；业务错误由 Service 抛出，在 Router 的 HTTP 边界映射，Controller 不执行查询或业务调用，Model 只定义数据结构。

初始执行限制：单轮 120 秒、最多 20 次模型调用（含摘要）、单会话 50 轮、每次工具输出最多 20000 字符。M6.2 等待审批时间不计入执行时限，恢复共享剩余时长及模型预算。超时、工具/存储失败及预算耗尽不能返回 `completed`；失败的完整 checkpoint 与公开结果不构成一个原子事务。具体异步取消和持久化顺序在 M2/M3 测试。

## 工作区、凭据与访问范围

文件工具只访问服务端指定工作区；路径规范化后拒绝目录越界与越界符号链接，拒绝 `.env`、`.env.*`、私钥和配置的凭据目录。知识文本与工具内容可能发给模型供应商，不能在日志中无条件输出。

数据库、模型与工作区配置由服务端管理。M6.1 已提供调用者身份及会话/知识资源归属检查；会话知识范围与所有者权限同时生效。工作区和运行时技能为所有调用者共享，不具备按用户隔离的文件系统。

## 后续候选能力

| 阶段 | 能力 | 实现前提 |
| --- | --- | --- |
| M6 | 其他写工具与 Shell | 具体业务需求、权限和执行隔离验证；文本知识入库审批已实现 |
| M6 | 子 Agent、长期记忆、混合检索/重排 | 明确任务或检索质量需求，分别定义权限、存储和验收 |
| M6 | 多 worker/多实例及互联网部署 | 跨进程并发、配额、入口/TLS 和故障恢复测试 |

候选接口和能力尚未实现，也不随本次规划修订获得实现授权。

## M2 实现细节与验证边界（2026-11-29）

- 创建会话请求必须为 `{}`；未知字段拒绝为 422。路径会话 ID 使用 UUID 原生校验。请求文本保留原值，拒绝纯空白；响应及公开历史只含最终回答，M2 引用恒为 `[]`。
- 未配置 PostgreSQL 或聊天模型时，对应操作返回 503；缺失业务迁移由 PG 错误映射为 503。启动恢复存储失败只记录异常类别，存活接口保持可用；后续发送仍检查遗留运行中轮次并阻断。
- 执行超时覆盖官方图与公开结果事务；取消时官方流关闭和失败记录各最多等待 5 秒。公开提交阶段屏蔽断连取消，保留已成功提交的结果；提交失败不发送 `done`。JSON 客户端断连时取消本轮，已断连请求在服务端结束为 499，不作为完成结果。
- 文件工具仅在配置 `WORKSPACE_ROOT` 时登记；禁止所有符号链接，拒绝 `.git/.ssh/.aws/.gnupg`、`.env*`、`*.pem/*.key/*.p12/*.pfx`、`id_rsa*/id_dsa*/id_ecdsa*/id_ed25519*` 与配置的凭据目录名称（均不区分大小写）。`read_file` 只读 UTF-8 普通文件，输出超限失败而不截断；glob 对相对路径作 fnmatch 匹配、排序，并限制扫描 2 秒及结果 20000 字符。无命中为空字符串，存储/权限错误失败。线程内 I/O 的取消不代表强制终止系统调用。
- 本次使用脚本化模型驱动真实 `create_agent` 图，经 Uvicorn/HTTPX 验证实时流与断连，并在隔离 PostgreSQL 验证 checkpoint 与业务持久化。未调用真实聊天模型，也未实现知识入库或语义检索。

## M5 运行时技能与上下文压缩（已实现）

- 服务端配置 `RUNTIME_SKILLS_ROOT`，只识别一级 `<name>/SKILL.md`。YAML frontmatter 的 `name` 须与目录相同（1–64 字符小写字母、数字及连字符），`description` 为 1–1024 字符，正文必填。最多 32 项，目录名称与摘要合计最多 20000 字符；沿用文件读取上限（UTF-8、最多 80000 字节且 20000 字符），拒绝符号链接、非普通文件和凭据名称。无效技能或不可读目录使启动失败，不静默跳过。
- 启动时在线程中读取不可变快照，更新须重启。只向模型公布名称与摘要，`load_skill(name)` 仅接受已登记的精确名称；未知名称、路径或超限内容不能成功。未配置/空目录不登记技能工具。不执行附件、脚本，不自动读取开发助手技能，无上传、修改或技能管理 HTTP 接口。
- 通过现有消息接口使用技能；SSE `tool` 可报告 `load_skill` 的 started/completed，不投影工具正文、参数或摘要。技能内容属于服务端维护的可信提示规则，不能覆盖固定工具权限和知识范围；模型遵循效果需实际模型评估。
- 官方 `SummarizationMiddleware` 的异步 before_model 在历史估算 token 达到 `SUMMARY_TRIGGER_TOKENS=8000` 时触发，`SUMMARY_KEEP_MESSAGES=6` 保留近期窗口，并按官方安全切点保留工具调用/结果配对。配置均须为正整数；阈值不含动态系统提示词/目录，不承诺精确上下文窗口限制。不能安全切分时不强制截断。
- 使用同一已配置聊天模型生成任务摘要，保留目标、约束、进展、技能规则和必要来源信息。通过官方 summarizer callable 非流式调用，不重试、不切换模型、不预先截去旧目标。包括摘要在内的模型请求共享每轮 20 次和 120 秒预算；预算耗尽仍为 `budget_exceeded`，空摘要为 `upstream_failed`，其他模型异常沿用现有错误映射，不返回成功。
- 压缩仅替换官方 checkpoint 消息，公开历史及其引用不变。系统规则、可信目录、知识范围在每次模型调用重新注入；引用证据映射仍逐轮新建，摘要及历史编号不能替代本轮工具证据。完成事件仍须等待 checkpoint 与公开结果提交。摘要不作为 `delta` 或历史消息公开；超时/断连沿用取消清理与失败会话阻断语义。

## M6.1 调用者认证与资源归属（已实现）

- 配置 `AUTH_TOKENS`：JSON 对象，键为 64 位小写十六进制 SHA-256 token 摘要，值为调用者 UUID。非合法摘要/UUID 由 Settings 拒绝；空映射表示认证未配置，业务接口返回 503 `auth_not_configured`。通过安全随机 token 供给调用方，原始值不保存在应用配置、业务表或 checkpoint。
- 所有会话/知识业务操作使用 FastAPI `HTTPBearer` 接收 Authorization，经 AuthService 对摘要做 `compare_digest` 匹配，身份只能从该依赖取得。缺少、错误 scheme 或未知 token 返回 401 `unauthenticated`，携带 `WWW-Authenticate: Bearer`。token 不从 URL、Cookie、请求 JSON 或自定义主体 Header 取得。健康检查、Swagger 和 OpenAPI 不认证；就绪仍仅证明存储。
- 不实现注册、登录、角色、共享和管理员绕过。相同 UUID 的多个 token 共享归属，映射变更/撤销在重启后生效；校验在请求开始进行，不对在途执行实时撤权。不得将静态凭据经明文互联网传输，互联网部署须配置 HTTPS。
- `0003` 给 sessions 和 knowledge_bases 增加可空 `owner_id UUID`。新 HTTP 创建由 Service 写入可信主体 UUID，请求 schema 仍拒绝 `owner_id` 等未知字段。旧资源保留 NULL、对任何主体不可见，不自动认领；人工分配方式见 README。降级删除归属字段，重升后需重新分配。没有 owner 修改或资源转让 HTTP 接口。
- Service 在读历史、发送消息（JSON/SSE）前验证会话所有者，之后才能观察 busy/状态/轮数、创建 running 或访问 checkpoint。其他所有者、未归属与未知会话统一 404 `session_not_found`。拒绝请求不写历史、不执行图、不取消其他请求或释放其锁。
- 知识创建写入主体；导入、查询、索引重试、删除、搜索和原文补读均验证知识库 owner，文档/chunk 继承库权限。其他所有者、未归属与未知库统一 404 `knowledge_base_not_found`，不附 document_id；只有已授权库中的错误文档才返回 `document_not_found`。认证和归属检查位于业务副作用之前。
- 会话范围在创建及每轮执行前按 owner 再校验。注入的 `KnowledgeContext.owner_id` 不可由工具参数提供；知识工具通过显式关键字传给知识 Service，每次 search/read 均同时核对 owner、会话范围及 PG 可见性。即便范围错误地包含其他主体的库，也不能检索。动态 context 不用模型消息或历史身份恢复。
- SSE 的认证/资源预检失败在开流前返回 HTTP JSON 的 401/404/503，不发 start/done，也不创建运行轮次；开流后知识工具权限失败沿用 SSE error。已认证成功执行的公开事件、引用、checkpoint 提交及取消语义保持不变。
- WORKSPACE_ROOT 与运行时技能仍为服务端统一的共享只读能力；本阶段隔离会话、知识与 checkpoint 入口，不宣称容器、文件系统、租户配额或跨进程安全隔离。仍为单进程、单 worker。

## M6.2 Agent 知识入库审批（已实现）

### 提案与暂停

`import_knowledge(proposal)` 是本阶段唯一 Agent 写工具。proposal 为 `{knowledge_base_id, title, content, source}`；title 非空且最多 200 字符，content 非空白且最多 100000 字符，source 最多 200 字符、默认空字符串，未知字段拒绝。每轮最多一次写提案，必须独立调用，不能与其他工具批量调用。模型重提或一批多次写入使本轮失败，防止同一轮产生不可审查的多次写入。

官方 `HumanInTheLoopMiddleware(interrupt_mode="per_call")` 在工具执行前暂停，Service 验证提案类型、目标 owner/会话范围，再将已完成的 checkpoint 中断与 PG 审批记录、turn/session awaiting_approval 状态一起对外确认。checkpoint 提交失败或审批事务失败不能返回可审批成功。JSON 返回 202 `ApprovalRequiredResponse`；SSE 以 `interrupt` 终止，payload 包含 session_id、status=awaiting_approval、approval_id、expires_at，不含提案正文、工具参数或内部 interrupt ID。未完成问答不进入公开历史，普通新消息返回 409 `approval_pending`。

### 查看与决定

| 方法 | 路径 | 行为 |
| --- | --- | --- |
| GET | `/api/v1/sessions/{session_id}/approval` | 查询最近一项审批 |
| GET | `/api/v1/sessions/{session_id}/approvals/{approval_id}` | 查询指定审批 |
| POST | `/api/v1/sessions/{session_id}/approvals/{approval_id}/resume` | 决定并恢复同一轮，返回最终 JSON |
| POST | `/api/v1/sessions/{session_id}/approvals/{approval_id}/resume/stream` | 决定并使用 SSE 恢复同一轮 |

查看仅限会话所有者，返回 approval_id、session_id、status、expires_at、action、document_id。action 显式包含完整待写参数，供用户审查；不是公开历史或 SSE 进度。status 为 pending/approved/rejected/expired，approved/rejected 仅表示决定已接受，不能单独证明文档 ready 或问答成功。document_id 是服务端预分配的稳定 UUID。

决定 schema 仅接受 `{"decision":"approve"}` 或 `{"decision":"reject"}`，不接受编辑参数、内部 Command 或客户端线程标识。Service 检查归属、15 分钟有效期、会话等待状态及官方 checkpoint 的 interrupt ID、工具调用 ID 和提案参数；不匹配返回 409 `approval_checkpoint_mismatch`。`Command(resume={interrupt_id: decision})` 由 Agent Runtime 内部构造，HTTP 不直接透传原生对象。写工具还校验注入的批准参数及 tool_call_id，并由知识 Service 在实际写入前再次检查 owner 和范围。

重复/矛盾决定统一 409 `approval_consumed`，执行中同会话冲突为 409 `session_busy`；审批不存在或属于其他会话为 404 `approval_not_found`，他人会话为 404 `session_not_found`。过期在查看或决定时落库为 expired，同时将暂停轮次 failed、会话 needs_recovery；决定返回 410 `approval_expired`，不执行工具。原生输入校验保持 422。批准/拒绝恢复后使用原轮次与用户消息，不创建新的 turn，不额外消耗 50 轮额度。

### 执行、失败与恢复

拒绝由官方 middleware 跳过工具、返回带拒绝通知的 ToolMessage，模型继续回答；这类可识别的用户拒绝不当作工具故障。其他工具错误仍失败，不能静默当作成功。

暂停快照保存当前轮 evidence、model_calls 和 remaining_seconds。恢复重新构造可信 owner/知识范围，同时保留本轮证据与调用数；等待审批不占用 120 秒，恢复的 Agent/摘要调用继续共享每轮最多 20 次预算。系统提示词/技能目录仍重新注入。只有完成 checkpoint 和公开结果事务才发送 done。

待决定的暂停在应用重建后保持可恢复，启动仅将 running 轮次标为失败，不重放已经接受的决定。决定在执行工具前持久化并消费；断连、超时、模型错误或存储错误使当前执行失败，后续不能重复批准。审批和知识写入/向量/checkpoint/公开回答不是一个分布式事务：批准后文档可能已经 ready 而问答失败，用户须用固定 document_id 查询状态，不能自动重发。

审批对应唯一 document_id，知识 Service 复用现有入库流程；已有相同内容的 ready 文档直接返回，已有未完成或不同内容记录返回冲突，不重新分块或另建文档。失败索引使用已存在的显式重试 API。其余跨资源自动恢复、客户端决定重放、自动重试和执行恰好一次保证均未引入。

`0004` 增加 knowledge_approvals 表与 awaiting_approval 状态；降级删除审批记录，将暂停轮次安全转换为 failed、会话 needs_recovery，保留知识内容和公开历史。应用启动不自动迁移。本阶段未开放 Shell、文件写入、删除/覆盖知识工具或通用审批流程。

## 经审批的隔离文件写入（M6.3）

设置 `FILE_OUTPUT_ROOT` 为服务专用的本地输出目录后，Agent 增加 `write_sandbox_file(proposal)`；未配置时不登记。输出位置为 `<FILE_OUTPUT_ROOT>/<owner UUID>/<文件名>`，不同会话同所有者共享文件，其他调用者不可通过工具访问。目录应仅由本服务管理，不得指向源码、WORKSPACE_ROOT、凭据或其他应用数据目录；外部程序同时修改该目录不在并发保证内。

proposal 包含 `path`（单层普通文件名）、`content`（UTF-8 文本最多 20000 字符）、`mode`（overwrite/append，默认 overwrite）与 `expected_sha256`。摘要为 null 时仅允许创建新文件；覆盖或追加已有文件必须携带原文件 SHA-256。`read_sandbox_file(path)` 读取本人输出文件，返回正文与摘要，供下一轮提案使用。拒绝路径穿越、符号链接、隐藏文件和私钥名称；不创建任意子目录，不执行文件。

复用会话审批查询与 JSON/SSE resume：批准前不写文件，原样批准或拒绝；每轮最多一个写提案（知识入库和文件写入合计）。审批仍为 15 分钟、所有者限定、一次消费，绑定工具名、参数与 checkpoint。批准时再次检查摘要，文件变化则本轮失败且不覆盖。使用临时文件和原子替换，写入结果只含文件名、字节数和新摘要；SSE 工具进度不输出正文。文件写入成功后若模型回答或公开提交失败，文件可能已保存，应先读取确认，禁止自动重放。

本阶段实现文件创建、覆盖、追加和读取；Shell、脚本执行及文件删除未启用。运行仍限单进程单 worker。审批存储沿用现有 `knowledge_approvals.action` JSONB，无新迁移；文件审批中的 `document_id` 是沿用表结构的预留标识，不表示知识文档。

## 经审批的隔离 Python 与文件处理（M6.4）

Python 与 Shell 工具仅将容器内脚本的 stdout/stderr 合并为执行结果；宿主 gRPC 和 Docker CLI 的 stderr 诊断留在服务日志，不交给模型。脚本 stderr 仍纳入原有输出字节上限。

用户确认用途为运行 Python 脚本和文件处理。配置 `PYTHON_SANDBOX_IMAGE` 为已安装可信镜像的完整 `sha256:<64位摘要>` 后登记 `run_python(proposal)`；不配置则不登记，不回退宿主执行。镜像须提供 python3，禁止内置凭据或自动卷，建议使用专用最小 Python 镜像；服务进程需要 Docker CLI 和 daemon 权限。配置指向服务端受控环境，禁止接收客户端镜像、Docker 参数或任意挂载路径。Docker 参数依据[官方运行文档](https://docs.docker.com/engine/containers/run/)。

proposal 包含 `code`（1–20000 字符）与 `inputs`（最多 10 个“本人输出文件名 → SHA-256”条目，默认空）。先用 read_sandbox_file 获取摘要；审批展示完整代码和输入摘要。沿用原有所有者认证、15 分钟、原样批准/拒绝、一次消费、checkpoint 绑定和本轮剩余预算；与知识/文件写入合计每轮最多一次提案。批准执行前重读本人的文件并核对摘要，变化或不存在则失败；不读取其他所有者文件。

每次执行新建禁网容器，不挂载宿主目录、Docker socket、凭据或工作区；非 root UID/GID 65534、只读根目录、drop ALL capabilities、no-new-privileges，保留 Docker 默认 seccomp。CPU 1 核、内存/交换总限 128 MiB、32 个进程，/work 为 16 MiB noexec/nosuid/nodev 临时文件系统，单文件 1 MiB 限制；只通过 stdin 复制指定文本输入，固定启动 python3 -I -B。脚本总执行限 30 秒（还受本轮剩余时间约束），stdout/stderr 合并最多 20000 字节。超时、取消、输出超限或非零退出使本轮失败，finally 强制删除本次容器；不重试脚本。

脚本可使用镜像中已有 Python 库处理临时文件，结果须 print 返回；仅成功退出才把结果交给模型。工具正文与代码不进入 SSE 工具进度，模型可在最终回答中表达处理结果。容器文件全部丢弃，原始文件不被修改；需要持久化结果时在下一轮通过现有 write_sandbox_file 另行审批。本阶段支持文本文件副本处理，不增加任意 Shell、在线 pip、二进制文件导出、持久化目录挂载或宿主执行。

容器隔离依赖可信 Docker daemon/镜像和宿主内核，不宣称虚拟机级隔离；服务异常退出或 daemon 不可用时无法保证即时清理，运维按 myagent-python- 前缀核查遗留容器。服务仍仅单进程单 worker。无新数据库迁移，pending 快照复用现有审批存储；running 不自动重放。


## M6.5 知识研究子 Agent

通过现有 JSON/SSE 问答请求委派多步知识研究与资料整理，例如“研究当前知识库的部署要求，整理步骤并标注来源”。主 Agent 可调用 research_knowledge(task)，子 Agent 仅能搜索及补读当前会话的知识库。每次只收到委派任务和可信知识范围，独立消息，不保存独立会话，不向其授予写入、Python 或递归委派权限。

复用当前聊天模型与本轮 20 次模型调用、120 秒执行预算，超时或断连取消整个未完成执行。子 Agent 返回最长 20000 字符的研究报告，证据编号并入本轮 evidence，最终回答沿用既有引用校验和公开历史提交。研究失败不返回成功，未知引用拒绝。无命中时明确说明证据不足。

SSE 仅公开委派工具开始/完成；不公开任务参数、子 Agent 文本增量或工具正文。主 Agent 的最终回答可以使用研究结论与引用。现有知识归属及范围校验对每次子 Agent 工具调用同样生效。无需新配置、迁移或 HTTP 接口。

## M6.6 长期记忆（已实现）

确认范围：用户明确要求保存的偏好和事实，按可信 owner_id 隔离、跨会话访问，不自动提取。HTTP POST `/api/v1/memories` 接受 content（非空、含非空白字符、最多 1000 字符、拒绝额外字段），返回 201 与 id/content/created_at。GET 集合支持 query（最多 200 字符，大小写不敏感字面子串）、limit（默认 10、1–20）、offset（默认 0、非负），按 created_at/id 降序分页。GET/DELETE `/{id}` 仅本人可操作，他人/不存在为 404；DELETE 为物理删除，成功 204，重复 404。未认证 401，未配置认证/存储不可用 503。全部沿用 Bearer 身份，无客户端 owner 入口。

Agent remember(proposal.content) 走官方 HITL，复用现有审批查询/resume、一次写提案/轮、15 分钟到期、原样绑定、所有者决定、拒绝不写、重复决定 409、pending 跨重建恢复与同轮预算。审批 document_id 充当固定 memory_id，重复同 ID/同内容存储不另建项，冲突拒绝；写成功后问答失败仍可能保留记忆。HTTP 直接保存是用户明确请求，不经过 Agent 审批。首版不提供 Agent 删除或覆盖工具，用户通过 HTTP 删除再新增。

recall_memories(query) 只读本人最近十条匹配记忆，使用注入的同一 MemoryService，空 query 列表，不进行语义排序。模型根据任务决定是否读取，个性化问题提示先查询；提示词约束不等于真实模型质量保证。记忆不用 [n] 知识证据编号。研究子 Agent 不获此工具。工具正文及参数不投影到 SSE，最终回答可表达记忆信息。

删除停止新查询，不清除已存在的公开历史、checkpoint、审批快照、备份及在途模型输入。记忆正文属于不可信数据，不作为系统指令或授权。无自动采集、后台整理、embedding、TTL 或共享策略。部署需显式迁移至 0005；降级删除 memories，保留上述会话/审批副本。运行仍单进程单 worker。

## 经审批的隔离 Shell（M6.7）

配置 `SHELL_SANDBOX_IMAGE=sha256:<可信本地镜像完整ID>` 后登记 `run_shell(proposal)`，镜像必须含 `python3` 和 `/bin/sh`，未配置时不登记。proposal 为 `command`（1–20000 字符）和可选 `inputs`（最多 10 项本人输出文件名到 SHA-256 的映射）。例如 `{"command":"cat data.txt | tr a-z A-Z","inputs":{"data.txt":"<文件摘要>"}}`。文件副本在 `/work`，批准时重新核对归属与摘要。

复用现有审批查看与 JSON/SSE resume，原样批准前不执行；每轮与其他写工具合计最多一次，15 分钟过期、所有者限定、重复决定不再执行。恢复继续使用本轮剩余模型/时间预算。SSE 工具事件不包含命令、输入正文或原始输出；最终回答可表达处理结果。

命令通过容器 `/bin/sh -c` 执行，支持管道和重定向。沿用 PythonRunner 的一次性 Docker：禁网、非 root、只读根目录、无宿主挂载或环境透传、128 MiB 内存、1 CPU、32 PID、16 MiB 工作区；最长 30 秒且受本轮剩余时间约束，合并 stdout/stderr 最多 20000 字节。非零退出、超时、超量或取消使本轮失败并清理容器，无宿主执行回退。仅镜像预装命令可用，不在线安装依赖。

容器文件全部丢弃，输入原件不变；持久化结果需下一轮单独申请文件写审批。本阶段不提供宿主项目构建、网络访问、目录挂载、文件删除或二进制导出，不修改部署配置。审批沿用现有 action JSONB，无新增迁移；部署仍需现有 0005，并只运行一个 worker。

## M7：资源管理接口（2026-12-02）

所有接口继续使用可信 Bearer 身份；只列出本人的资源，越权与不存在统一 404，不接受 owner、thread_id 或索引配置。部署需显式升级业务迁移至 `0006`。

| 方法与路径 | 行为 |
| --- | --- |
| `GET /api/v1/knowledge-bases` | 本人知识库列表；每项 knowledge_base_id、name、status |
| `PATCH /api/v1/knowledge-bases/{kb_id}` | 请求 `{name}`，返回更新后的列表项 |
| `DELETE /api/v1/knowledge-bases/{kb_id}` | 逻辑删除库和文档，清理该库 Milvus collection；成功 204 |
| `GET /api/v1/knowledge-bases/{kb_id}/documents` | 库内文档列表，字段与已有 DocumentResponse 一致，不返回正文 |
| `PATCH /api/v1/knowledge-bases/{kb_id}/documents/{document_id}` | 请求 `{title,source}`，两字段必填，返回更新后的文档元数据；不允许修改正文 |
| `GET /api/v1/sessions` | 本人会话列表；每项 session_id、name、status、knowledge_base_ids |
| `PATCH /api/v1/sessions/{session_id}` | 请求 `{name}`，成功 204；已有及新建会话默认空名称 |
| `DELETE /api/v1/sessions/{session_id}` | 逻辑删除会话，成功 204 |

三种列表均使用 `limit`（默认 20，1–100）、`offset`（默认 0，非负）、`query`（最多 200 字符），返回 `{items,limit,offset,has_more}`。按创建时间降序、UUID 降序稳定排序；编辑不改变排序。query 为不区分大小写的字面子串，知识库匹配 name、会话匹配 name、文档匹配 title 或 source，`%`/`_` 不作为通配符。未知查询参数拒绝为 422；offset 分页期间新增/删除资源可能使页位置变化，不提供快照分页或总数。

文档可额外按 status 精确筛选（indexing、ready、failed、deleting、delete_failed、deleted），默认排除 deleted。知识库列表保留 deleting/delete_failed 用于运维观察与重试，排除 deleted；会话列表排除 deleted。名称/title 去除两端空白后为 1–200 字符，source 最多 200 字符，可以为空。

冲突与删除契约：

- 会话执行中或存在 running 轮次时，改名/删除返回 409 session_busy；待审批返回 409 approval_pending，需先批准、拒绝或处理到期。删除后历史、审批查看、JSON/SSE 新消息与恢复均返回 404；重复本人 DELETE 返回 204，其他人仍为 404。
- 文档仅 ready/failed 可编辑元数据，索引、删除中或已删除返回 409 document_busy；不触发 embedding 或重新索引，后续检索从 PG 回填新 title/source。已保存的历史引用仍保留原快照。
- 知识库改名允许与问答并行，不改变范围或索引；文档编辑/删除沿用文档级互斥。知识库删除遇到在途导入/检索/清理/编辑/会话创建返回 409 knowledge_base_busy；仍被任意未删除会话引用时返回 409 knowledge_base_in_use，须先删除关联会话。单 worker 内会话创建持有知识 Service 的公共访问租约直到事务提交，避免删除与新引用竞态。
- 知识库删除先将库标记 deleting、文档标记 deleted，使后续使用立即失败，再清理 Milvus collection，最后标记库 deleted。清理失败不返回成功，库进入 delete_failed（存储错误 503，时限耗尽 504）；deleting/delete_failed 状态禁止导入、检索与新会话引用，返回 409 knowledge_base_busy。可重复 DELETE 重试；进程中断可能留下 deleting，重建后同样显式 DELETE 恢复。成功后普通访问 404，重复本人 DELETE 为 204。
- 逻辑删除保留 PG 原文/分块、公开历史、官方 checkpoint、审批快照及审计；不清理独立文件、长期记忆或备份。知识库删除清理的是派生向量。此接口不提供彻底擦除或恢复；迁移降级会撤销删除标记，已删除资源可能重新可见，不能作为生产回滚方法。

仍仅支持单进程单 worker；未增加文档正文版本编辑、批量删除、账号共享或后台任务。

## M8：PDF、DOCX 上传与解析（2026-12-02）

`POST /api/v1/knowledge-bases/{kb_id}/documents/upload` 使用 `multipart/form-data`，字段为必填 `file`、必填 `title`（去首尾空白后 1–200 字符）及可选 `source`（最多 200 字符），额外字段返回 422。需 Bearer 认证；Service 在解析前验证知识库归属，越权与不存在均返回 404。客户端文件名去掉目录后须为 1–200 字符且不含控制字符，只作格式判断和默认来源标签，不作为服务器路径；扩展名不区分大小写，MIME 声明不能绕过实际格式解析。

单文件最多 **10 MiB**，含 multipart 的整个请求体最多 **11 MiB**；读取时累计字节数，无 Content-Length 的流式请求也受限。解析结果最多 **100000 字符**（含 PDF 页标记和分隔符），PDF 最多 **200 页**，解码后的 PDF 页面内容流合计最多 **20 MiB**，DOCX ZIP 条目解压大小合计最多 **20 MiB**。文件、请求体、页数、展开大小或正文超限均为 413，拒绝截断后假装完整入库。

PDF 使用 pypdf 提取文本，每个有正文的页面添加 `（PDF 第 N 页）` 标记；拒绝加密文件，不做 OCR。DOCX 使用 python-docx，依正文顺序提取段落与普通表格，单元格用制表符分隔。旧 `.doc`、`.docm` 及其他格式返回 415；复杂版式、嵌套表格、页眉页脚、批注和修订内容不作完整提取保证。引用继续使用原 document/chunk ID、title/source，页标记保留在提取正文中，没有新增页坐标引用字段。

| 情况 | HTTP | detail.code |
| --- | --- | --- |
| 文件或请求体超限 | 413 | payload_too_large |
| 页数、展开大小或解析正文超限 | 413 | document_too_large |
| 不支持的扩展名 | 415 | unsupported_file_type |
| 零字节文件 | 422 | empty_file |
| 损坏、格式与内容不符、无法解析 | 422 | invalid_file |
| 加密 PDF | 422 | encrypted_file |
| 空白文档或扫描图片无可提取正文 | 422 | empty_document |
| 解析与索引超过共同期限 | 504 | execution_timeout |

解析失败不创建文档/chunk 或向量。解析成功后复用知识 Service 的文本分块、embedding、索引可见性确认及 ready/failed 状态；成功返回 201 和已有 DocumentResponse。未传 source 时使用去目录后的文件名，用户指定的 source 仍只作标签，不抓取 URL。仅持久化提取正文与元数据，不保存上传二进制原件或提供原文件下载。

解析与入库共用原 120 秒执行期限；解析在线程中执行，取消或超时后迟到的解析结果不会进入索引。线程取消不等于强制终止第三方解析器，展开大小检查也不构成解析进程的硬内存隔离。开始入库后失败沿用原 document_id 查询和显式索引重试，不重新解析原件；重复上传会新建文档。整个解析/入库期间持有知识库在途访问，整库删除返回 409。没有新增 Agent 写工具或扩大审批范围。

## M9.1：检索评测工具（2026-12-02）

固定样例与 `scripts.evaluate_retrieval` 通过现有知识 HTTP 接口评测，不新增业务接口。Recall@K 按预期证据原文和所属文档去重计数；MRR@K 按首个相关片段计分；无答案问题的两项排名指标为 null，单独记录非空返回率。多轮原始追问与人工补全查询分组，补全组不进入主汇总，不表示已实现查询改写。耗时计客户端搜索请求，包含 embedding、向量查询、PG 回填和实际所用传输，排除预热/导入/清理。

执行必须显式声明模型标签与 real_embedding / deterministic_smoke 证据类型；使用认证主体新建独立评测库。结束或失败时尝试清理本次已取得 ID 的库，清理失败使评测失败，不删除已有库。沿用 M7 逻辑删除和向量清理，原文仍在 PG；默认输出到 Git 忽略目录，不记录凭据或返回片段全文。语料、运行参数与可重复对照规则见[评测说明](../evaluations/retrieval/README.md)。真实模型基线待单独执行。
