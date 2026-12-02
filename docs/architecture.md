# 分层架构与参考实现映射

更新日期：2026-12-01。状态：M1–M5 与 M6.1 认证/归属及 M6.2 知识入库审批已实现，包含 Agent 知识工具、引用、运行时技能与上下文压缩。技术路线为 FastAPI + LangChain + PostgreSQL + Milvus。以下分层规则替代原有 MVC 职责定义，所有新增逻辑必须遵守。

## 分层职责与调用方向

| 层 | 本项目含义 | 典型内容 |
| --- | --- | --- |
| Router | 路由与 HTTP 适配 | APIRouter、路径/方法、依赖接入、参数校验接入、Service 调用、响应与状态码映射 |
| Controller | 只校验请求参数 | 请求 schema、类型/必填/长度/格式及不涉及业务状态的字段组合校验 |
| Service | 业务相关逻辑 | 会话用例、业务校验、状态转换、并发控制、事务边界、知识入库/检索/引用、调用 Agent 和 Repo |
| Agent | 独立的 Agent 能力 | `create_agent` 构建与异步执行、提示词、工具适配、middleware、注入的官方 checkpointer |
| Repo | 简单存储操作 | PostgreSQL 查询/写入、Milvus 向量操作、记录到 Model 的映射 |
| Model | 与数据对应的数据结构 | 会话、轮次、知识库、文档、chunk、执行结果、字段与状态枚举 |
| View | 响应表达 | 响应 schema、公开结果与事件到 JSON/SSE 的纯转换 |
| core | 配置、生命周期与依赖装配 | 模型与数据库连接的创建/关闭、服务注入；不承担业务编排 |

请求链路：Router 使用 Controller 的 schema/校验 → Router 调用 Service → Service 调用 Agent 与 Repo → Router 使用 View 表达。Controller 不调用 Service，也不查询数据库。请求校验复用 FastAPI/Pydantic 原生能力；知识库存在性、访问范围、文档状态等业务校验归 Service。

下图表示应用模块的导入方向，所有业务数据结构归 Model。Service、Agent、Repo、Model 不依赖 HTTP 层；Model 不反向依赖其他业务层。`main` 只组装应用与注册 Router。

```mermaid
flowchart LR
    R[Router] --> C[Controller：参数校验]
    R --> S[Service：业务逻辑]
    R --> V[View：响应表达]
    S --> A[Agent：构建与执行]
    S --> P[Repo：简单存储操作]
    S --> M[Model：数据结构]
    A --> M
    P --> M
    V --> M
```

Agent 工具需要知识检索时，调用注入的知识 Service 方法；不导入 Service 实现或自行调用 Repo。该运行时回调不构成反向导入；知识 Service 只做检索/读取，不再次调用聊天 Agent。官方 checkpointer 由 core 初始化并注入 Agent，沿用框架持久化机制，不复制到业务 Repo。

## 高内聚、低耦合的组织规则

- 各层内按会话、知识等业务职责划分，同一业务在 Router、Controller、Service、Repo 和 Model 中保持对应；数据结构、业务规则、存储操作分别集中在所属层。
- 跨业务调用使用公共 Service 方法与明确的数据类型，不访问对方私有成员、内部可变状态或绕过其 Service 执行业务。HTTP 与 Agent 知识工具复用同一知识 Service。
- `core/dependencies.py` 创建资源、Repo、Agent 和 Service，并向使用方注入。业务模块不反向导入装配入口，不在业务流程中寻找全局服务或创建数据库连接。
- Repo 的每个操作语义明确，可以使用必要的联表、过滤和批量语句；业务状态判断、索引重试流程、删除流程和 PG/Milvus 协调留在 Service。Service 决定业务事务边界，Repo 使用传入的连接/事务执行操作，不擅自提交外层事务。
- Model 只定义纯数据结构，不承载状态转换方法、Agent、存储或业务异常处理。业务错误随 Service 定义，Agent 的执行错误随 Agent 定义，HTTP 映射只出现在 Router 边界。
- 依赖保持单向，禁止循环依赖、通配符导入和全局可变业务状态。包的 `__init__.py` 保持轻量，不通过批量导出隐式加载所有实现。
- 按实际职责和变化原因拆模块；只有出现明确复用才提取公共代码。评审以规则是否集中、接口是否明确、调用是否越界为依据，不以目录层数或类数量衡量解耦。

## WeKnora 的参考边界

参考根目录：`/Users/chaowei/Desktop/Projects/coding/golang/WeKnora`。本次按本地源码静态阅读，不以设计文档或测试文件的存在代替运行证据，也不修改参考项目。

| 观察到的机制与源码 | 本项目采用方式 |
| --- | --- |
| [session_agent_qa.go](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/application/service/session_agent_qa.go)：装配会话、有效配置、知识范围、模型与历史，再执行引擎 | Service 准备可信运行上下文并调用独立 Agent；HTTP 客户端不配置任意模型、路径或工具 |
| [engine.go](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/agent/engine.go)：逐轮模型/工具交互、迭代边界、上下文管理与完成事件 | 借鉴执行语义，循环、消息配对和 checkpoint 交给 `create_agent`；不移植 Go 引擎 |
| [agent_service.go](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/application/service/agent_service.go) 与 [registry.go](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/agent/tools/registry.go)：按有效工具范围登记、限制工具和输出 | 用显式 `@tool` 列表与可信 context；不自建插件框架或通用工具注册总线 |
| [search_knowledge.go](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/agent/tools/search_knowledge.go)：范围内知识搜索、去重及可选重排；[read_document.go](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/agent/tools/read_document.go)：读取原文及相邻片段 | M3 先做 Milvus 向量召回和 PG 原文回填，M4 提供搜索/补读工具；混合检索和重排留作候选 |
| [agent_history.go](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/application/service/agent_history.go)：从数据库重建含工具交互的历史，结合上下文预算 | 采用持久化历史思路；本项目用官方 PG checkpointer 管理完整 Agent 状态，避免手工重放协议 |
| [agent_stream_handler.go](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/handler/session/agent_stream_handler.go)：处理回答、步骤与知识引用，完成事件等待最终结果持久化 | M2 必须提供 SSE，M4 在完成事件中加入有效引用；映射官方异步流，Service 决定状态转换并调用 Repo 写入 |
| [Milvus repository.go](/Users/chaowei/Desktop/Projects/coding/golang/WeKnora/internal/application/repository/retriever/milvus/repository.go)：向量字段、chunk/文档/知识库标识和查询过滤 | 参考关联标识与过滤边界；本项目固定 Milvus，不复制多后端检索框架 |

以上是本项目的取舍，不表示 WeKnora 采用 LangChain，也不表示两者有相同的失败或恢复行为。其技能、MCP、沙箱、写工具、子 Agent 和多租户功能不随本次参考自动进入首版。

原有参考 `/Users/chaowei/Desktop/Projects/coding/python/learn-claude-code/langchainStudy` 继续用于 `create_agent`、`@tool`、原生 middleware、运行时 context 和 checkpointer 用法。教程中的终端输入、权限询问及 Markdown 会话文件不迁入 HTTP 服务。参考项目版本不作为本项目已安装版本，M1 另行锁定。

## 预期文件布局

以下展示分阶段布局；M1 已实现健康、配置、生命周期与模型客户端工厂，M2 会话与 Agent 模块、M3 知识模块也已实现，M4 知识工具也已实现。按阶段增加实际使用的模块，不提前创建通用基类。

```text
app/
├── main.py                          # 组装应用与路由
├── routers/
│   ├── health_router.py              # M1：存活/就绪路由
│   ├── session_router.py             # M2：会话路由与 HTTP 适配
│   └── knowledge_router.py           # M3：知识路由与 HTTP 适配
├── controllers/
│   ├── session_controller.py         # M2：会话请求 schema 与参数校验
│   └── knowledge_controller.py       # M3：知识请求 schema 与参数校验
├── services/
│   ├── health_service.py             # M1：依赖就绪检查
│   ├── session_service.py            # M2：会话用例、并发与结果提交
│   └── knowledge_service.py          # M3：入库、检索、原文补读与删除
├── agent/
│   ├── factory.py                    # M2：LangChain Agent 构建
│   ├── runtime.py                    # M2：异步执行、流式公开事件与结果提取
│   └── tools/
│       ├── files.py                  # M2：受限只读文件工具
│       └── knowledge.py              # M4：注入知识 Service 方法的工具
├── repos/
│   ├── health_repo.py                # M1：存储探测操作
│   ├── session_repo.py               # M2：PG 会话、轮次与公开结果操作
│   ├── knowledge_repo.py             # M3：PG 知识库、文档与 chunk 操作
│   └── vector_repo.py                # M3：Milvus 查询、写入与清理
├── models/
│   ├── session.py                    # M2：会话、轮次、状态枚举
│   ├── agent.py                      # M2：Agent 输入、公开事件与执行结果数据结构
│   └── knowledge.py                  # M3：知识库、文档、chunk、检索结果
├── views/
│   ├── health_view.py
│   ├── session_view.py               # M2：JSON/SSE 响应表达
│   └── knowledge_view.py
└── core/
    ├── config.py
    └── dependencies.py               # 生命周期与装配
```

`services/session_service.py` 是会话业务入口，调用 `agent/runtime.py` 与 `repos/session_repo.py`；`services/knowledge_service.py` 同时供 HTTP 与知识工具使用，并协调 PG、embedding 和 Milvus。Model 中的数据结构独立于 LangChain 与数据库客户端。没有参数的健康接口无需创建空 Controller；提示词随 Agent 模块维护，按实际管理需求拆分。

业务迁移采用 Alembic，目录为 `migrations/`，配置为根目录 `alembic.ini`，版本记录为 `alembic_version`。已建立环境与模板，`0001` 创建 sessions/turns；`0002` 创建三张知识表，`0003` 增加会话与知识库的可空 owner_id；`0004` 增加 knowledge_approvals 和 awaiting_approval 状态。迁移依赖位于 `migration` 组；SQLAlchemy 只用于迁移连接和 DDL，业务数据访问仍优先使用 psycopg 异步 SQL，不引入泛型 Repository 基类。

迁移是独立运维命令，通过 psycopg 3 同步连接 PG，不在 FastAPI 启动或请求事件循环中执行。连接串只从进程环境 `DATABASE_URL` 读取，格式为 `postgresql://`，转换为 SQLAlchemy 的 `postgresql+psycopg` 方言；离线 `--sql` 不读取凭据或连接数据库。行为依据为 [Alembic 教程](https://alembic.sqlalchemy.org/en/latest/tutorial.html)、[离线 SQL 生成](https://alembic.sqlalchemy.org/en/latest/offline.html)及 [SQLAlchemy psycopg 方言](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#module-sqlalchemy.dialects.postgresql.psycopg)。

当前没有 ORM metadata，`target_metadata = None`，显式编写 `upgrade()` / `downgrade()`，不使用 `--autogenerate`。LangGraph checkpointer 的表结构和初始化仍使用官方机制，不写进业务迁移、不参与自动结构对比。

## PostgreSQL 与 Milvus 的分工

| 数据 | 存储与职责 |
| --- | --- |
| `sessions` | PG：session/thread 映射、状态、固定知识库范围、创建时间 |
| `turns` | PG：轮次状态、公开用户文本/最终回答/引用、错误码与时间；作为用户历史的查询投影 |
| 完整 Agent 状态 | PG：官方 `AsyncPostgresSaver` 管理 messages、工具交互与图状态；唯一的执行历史来源 |
| `knowledge_bases` | PG：知识库元数据、服务端选定的 embedding 身份/维度、索引配置版本 |
| `documents` / `chunks` | PG：原始文本、来源标签、chunk 正文与顺序、索引/删除状态 |
| 知识向量 | Milvus：chunk ID 主键、embedding、knowledge_base_id、document_id、index_version 等过滤字段 |

`turns` 只保存面向用户的结果，不保存第二份完整工具历史，也不用于重建 Agent 上下文。Agent 从 checkpoint 继续执行，Service 通过 Repo 查询公开投影，不能在两种来源间静默切换。checkpoint 不写入 Milvus；PG 不承担向量检索，不默认引入 pgvector。

五张业务表的具体字段、WeKnora 表结构映射、约束、状态与阶段验收统一记录在[项目规划的 PostgreSQL 表设计](plan.md#postgresql-表设计规划)。会话范围先使用 `sessions.knowledge_base_ids` UUID 数组，引用使用 `turns.citations` JSONB；`chunks` 通过 `documents` 关联知识库，邻近片段按分块序号查询。官方 checkpoint 表及其迁移由官方机制独立维护。

Milvus 是可重建的派生索引，原文与业务有效状态以 PG 为准。召回后按 ID 从 PG 回填正文并检查范围、文档 `ready` 状态和索引版本。客户端或模型不提交 Milvus 表达式、collection 名或数据库连接。

M3 先采用一个服务端选定的 embedding 模型；每个知识库使用独立 collection，配置中固定 embedding 身份、维度与索引版本。不同模型即使维度相同也不能混用；切换模型需显式重建索引，不自动切换或复用旧向量。M3 固定 FLAT / COSINE / Strong，top_k 默认 5、上限 20。官方递归字符分块器按 800 字符、120 重叠切分；服务端保存配置，重试读取已有 chunks。首次入库/检索时由 Repo 创建并加载 collection，创建过程由 Service 的进程内锁串行化；同文档操作由 Service 互斥，仍要求单 worker。端点仅保存 SHA-256 摘要，连同模型名作为 embedding 身份，不保存连接凭据。

实现参考：[官方递归字符分块器](https://reference.langchain.com/python/langchain-text-splitters/character/RecursiveCharacterTextSplitter)、[Milvus 2.6 collection 接口](https://milvus.io/api-reference/pymilvus/v2.6.x/MilvusClient/Collections/create_collection.md)。

## Agent 执行、会话与失败

1. Router 使用 Controller 的请求 schema 完成纯参数校验，再调用会话 Service；Router 不直接调用 Agent 或 Repo。
2. Service 通过 Repo 查询会话、校验业务状态并获取同会话执行锁；冲突抛出业务错误，由 Router 映射为 409。`max_concurrency=1` 不能替代该控制。
3. Service 调用 Repo 创建 `running` 轮次，将 session 映射到 thread，只向 Agent 提交本轮新消息。
4. 独立 Agent 模块通过 `create_agent` 和官方异步执行/流接口完成模型/工具交互；SSE 使用 `astream` 的公开文本增量与步骤更新。工作区、知识库范围和依赖通过可信 context 注入，模型参数不能扩大权限。
5. 知识工具通过注入的方法调用知识 Service，执行搜索或有界原文补读；范围与状态由知识 Service 复核，查询交给 Repo。Service 每轮创建独立 `KnowledgeContext`，通过官方 `context_schema` / `ToolRuntime` 注入固定范围和可用知识库摘要；`dynamic_prompt` 向模型提供摘要，工具收集本轮实际返回的证据映射。上下文不放入全局对象或 checkpoint。
6. 会话 Service 校验最终回答的数字引用标记，只将已引用证据写入 `turns.citations`；历史从该公开投影读取。Agent 不导入 Service 实现，core 仅注入其绑定方法。
7. 图状态写入结束后，Service 控制 PG 事务，调用 Repo 保存公开结果并将轮次标记为 `completed`，再返回最终结果；Router 交给 View 表达 JSON 成功响应或 SSE `done`。流中的增量事件不表示执行成功。checkpoint 与业务结果的两次持久化不宣称为一个原子事务。
8. 公开结果提交前发生超时、工具/模型错误、持久化失败或取消时，Service 调用 Repo 记录失败并标记会话 `needs_recovery`，清理后释放进程内锁；不自动重试消息。若 PG 不可用导致失败状态也无法写入，保留错误而不返回成功，存储恢复后由 Service 通过 Repo 查询遗留 `running` 轮次识别未完成会话。提交后的响应发送失败不撤销已完成结果。启动恢复规则仍在 Service 中，core 生命周期只触发该用例。

M2 验收已完成会话跨重启查询与续聊。失败会话保留已完成历史，继续发送返回 409，首版引导创建新会话；自动回滚、恢复未完成任务与审批恢复均未承诺。持久化不提供执行恰好一次保证，也不自动解决多实例并发。

M6.1 支持服务端登记的多个调用者身份，仍为本机、单进程、单 worker。进程内锁只负责该部署形态；共享 Agent 依赖不包含全局可变会话历史。认证与资源归属已实现，跨进程执行控制仍待实际扩容需求。

### SSE 的分层与生命周期

SSE 是 M2 必选能力，JSON 接口共享同一会话业务流程，M4 已将引用校验纳入完成结果。公开事件与终止语义以[流式问答规格](specification.md#sse-流式问答m2-必选)为准。

- Router 在返回流响应前 await Service 完成会话预检、执行锁与轮次占用，使可预判错误仍能映射为 HTTP 状态。流开始后，Router 将 Service 的公开数据流交给 View；HTTP 断连/取消信号由 Router 传递给执行任务，Service 不读取 Request。
- Agent 使用官方 `astream`，结合 `messages` 文本增量、`custom` 工具进度与 `values` 最终状态，按锁定版本核对事件形状和流结束时的 checkpoint 写入保证。仅提取公开文本和允许的工具进度，排除 reasoning、工具参数及工具全文；消息与工具调用 ID 只用于本轮公开事件关联，不暴露 thread/checkpoint 标识。
- Service 管理会话锁、超时、预算、证据与最终结果提交；Model 只定义独立于 LangChain/HTTP 的公开事件和结果数据结构。Service 不生成 SSE 文本，View 不执行 Agent、引用校验或存储操作。
- Router/View 优先复用 FastAPI 原生 `EventSourceResponse`、`ServerSentEvent` 的响应与编码能力；View 将公开数据纯转换为事件名和 JSON 载荷，框架负责 SSE 编码、心跳及响应头。M1 锁定支持原生 SSE 的 FastAPI 兼容版本，M2 验证实际响应路径，不自建事件总线或手写通用 SSE 框架。
- 流式执行在当前请求生命周期内异步推进，使用直接消费或有界缓冲，避免为慢客户端无界积压。取消清理和流关闭后再释放锁；异常路径需能在请求取消时完成必要的有界状态写入。仅在本轮结果提交前中断时标记 `needs_recovery`，提交成功后 `done` 发送失败保留已完成状态。

## 知识入库与双库一致性

M3 的管理 HTTP 接口由调用者显式导入知识，不登记为 Agent 写工具。初版接收有界文本/Markdown 内容，同一请求等待索引完成，不引入后台队列或异步任务框架。

以下流程由知识 Service 编排：Model 保存数据形状，PG/Milvus 的具体操作由 Repo 执行；复杂状态转换和跨存储协调不下放给 Repo。

- 入库：PG 保存文档和稳定 chunk ID，状态为 `indexing`；embedding 计算后按这些 ID upsert 到 Milvus。写入及检索可见性确认成功后，PG 才标记 `ready`。
- 失败：记录 `failed` 和脱敏原因；超时或崩溃可能留下部分向量，但检索端只接受 PG 中 `ready` 的当前索引。启动时将遗留 `indexing` 标记失败。
- 重试：显式索引接口重用 PG 已存 chunk、ID 和索引配置，按主键 upsert，不重新创建文档。初版不提供原文在线修改；重新 POST 创建的是新文档，不宣称跨请求内容去重。
- 删除：先在 PG 标记 `deleting` 并排除召回/补读，再清理 Milvus；成功后标记 `deleted`，失败为 `delete_failed`，重复 DELETE 可以继续清理。启动时遗留的 `deleting` 也转为可重试失败状态。
- 重建：以 PG 原文/chunk 为数据源；更换 embedding 或索引配置时显式建立新索引，完成验证后切换。迁移机制按实际升级需求实现，不提前构建 CDC、分布式事务或补偿平台。

## 异步与资源生命周期

- HTTP 执行使用官方受支持的异步模型、工具和 PostgreSQL checkpointer；M2 的 SSE 使用对应版本的官方异步流。
- PG/Milvus 客户端在应用生命周期中创建和关闭；业务代码不在导入时联网。生命周期装配依赖并调用 Service 恢复遗留活动状态，不执行索引或数据库 DDL。
- embedding、向量访问、分块和文件读取都要避免阻塞事件循环；接口只有同步实现时经线程池调用，并设置客户端 I/O 超时。取消线程等待不等于终止底层 I/O，失败状态和稳定 ID 必须能容纳迟到的向量写入。
- PG/Milvus 不可用时明确报告，不静默退回内存、其他向量库或无历史对话；日志不打印密钥、完整提示词、工具内容或数据库连接串。

## 当前技术决策与官方依据

| 决策 | 阶段与依据 |
| --- | --- |
| FastAPI 显式分层，独立 Agent，Service 编排 Agent 与 Repo | 用户最新确认；替代原有 MVC 职责定义，Model 仅保存数据结构，Controller 仅校验参数 |
| PG 业务存储 + 官方异步 PG checkpointer | PG 为用户指定；checkpointer 为规划选型，M2 验证异步链路与失败边界 |
| Milvus 负责 RAG 向量召回 | 用户已确认；M3 建立入库、过滤、删除与重试契约 |
| 原生 Agent + 显式只读工具 | M2/M4；借鉴 WeKnora 的业务流程，复用 LangChain 的执行机制 |
| M2 同时提供 SSE 与 JSON，M4 完成结果包含有效引用 | 用户已确认问答必须支持 SSE；复用官方异步流，持久化成功后才发送完成事件 |
| 混合检索与高级 Agent 为候选 | 按实际需求扩展 |

已核对官方 PostgreSQL checkpointer、Milvus 集成、LangChain 流模式与 FastAPI SSE 说明，其余入口供实现阶段继续核对。M1 依赖已锁定并完成隔离存储基线验证；下列业务流程仍按对应阶段验收：

- [LangChain Agents](https://docs.langchain.com/oss/python/langchain/agents)：Agent 工厂、工具与消息状态。
- [Short-term memory](https://docs.langchain.com/oss/python/langchain/short-term-memory)：checkpointer 与 thread_id。
- [AsyncPostgresSaver](https://reference.langchain.com/python/langgraph.checkpoint.postgres/aio/AsyncPostgresSaver)：官方异步 PostgreSQL checkpointer。
- [Milvus integration](https://docs.langchain.com/oss/python/integrations/vectorstores/milvus)：`langchain-milvus` 集成、向量数据与过滤。
- [Streaming](https://docs.langchain.com/oss/python/langchain/streaming)：官方异步流、文本块与步骤更新；M2 按锁定版本验证。
- [FastAPI SSE](https://fastapi.tiangolo.com/tutorial/server-sent-events/)：原生 SSE 响应、事件编码及 POST 流式请求；M1 锁定支持版本。
- [SSE 协议](https://html.spec.whatwg.org/multipage/server-sent-events.html)：UTF-8、事件字段与空行分隔；本项目首版不实现事件重放。
- [HITL](https://docs.langchain.com/oss/python/langchain/human-in-the-loop)：候选中断恢复。
- [FastAPI Bigger Applications](https://fastapi.tiangolo.com/tutorial/bigger-applications/) 与 [Response Model](https://fastapi.tiangolo.com/tutorial/response-model/)：路由装配与边界表达。

## M1 已落地决策（2026-11-29）

- `main.create_app` 为应用工厂，Router → HealthService → HealthRepo → 存储；结果经 Model / View 表达。健康接口无请求参数，不创建空 Controller。
- `core` 生命周期建立延迟连接的 psycopg 异步池和 `AsyncMilvusClient`，关闭时释放；不在模块导入或应用启动时执行 DDL。存储故障由有界就绪探测报告，进程存活不依赖模型/存储。
- PyMilvus 2.6.18 已提供并验证异步 collection、过滤、查询、删除能力，因此基线直接采用官方异步 SDK；未增加 `langchain-milvus`，后续有实际需求再引入。无需将已支持异步的操作送入线程池。
- `scripts.init_checkpoint` 独立执行 `AsyncPostgresSaver.setup()`。连接池使用官方要求的 `autocommit=True`、`prepare_threshold=0`、`dict_row`；业务事务在 M2/M3 由 Service 显式控制。checkpoint 与 Alembic 迁移独立。
- 模型工厂位于 `core/model_clients.py`，分别使用 `ChatOpenAI`、`OpenAIEmbeddings` 读取服务端配置，不隐式回退或重试。M1 不装配未实现的 Agent；客户端构建不发送网络请求。
- 已验证环境为 Python 3.13.3、PostgreSQL 16、Milvus 2.6.11；具体 Python 包版本见 `uv.lock` 和规划验收记录。健康与 SDK 替身测试不能替代真实模型或 M2 SSE 行为验证。

## M2 已落地决策（2026-11-29）

- `SessionService.prepare()` 在 request scope 依赖中执行预检并提交 running 轮次；进程内会话占用集合覆盖 JSON/SSE，正常结束、失败与断连均在依赖清理后释放。事务连接由 core 注入，Service 确定事务边界，Repo 只执行传入连接上的 SQL。
- Agent 由 `create_agent`、官方 `ModelCallLimitMiddleware(run_limit=20, exit_behavior="error")`、显式文件工具和注入的 checkpointer 构建。`recursion_limit=100` 作为图步数上限，不替代模型调用次数预算。
- `AgentRuntime` 消费官方 `astream(messages/custom/values, durability="sync")`，只投影 text 块、登记工具进度与最终 AI 回答；工具参数和原文留在 checkpoint。图结束后才由 Service 提交公开结果，最终完成后才允许 View 表达 done。
- 实测 AnyIO 的重复取消会打断图的 asyncio 子任务清理。因此单次官方 `anext` 放入独立 asyncio task；取消时只取消该 task 一次，在有界 shield 范围内等待图清理并关闭流。Router 监听 HTTP disconnect，取消范围只覆盖执行，不吞掉框架响应异常。沿用 FastAPI 原生 SSE 编码、心跳与缓冲头，没有自建工具循环或事件总线。
- `0001` 是可升降级的显式业务迁移；降级删除会话与公开结果，保留官方 checkpoint 表。进程启动触发 Service 的遗留 running 恢复用例，不运行 DDL；失败会话保留已完成历史并阻断续发。

## M5 已落地决策（2026-12-01）

- `models/skill.py` 为不可变技能快照；`agent/skills.py` 负责可信目录发现和 `@tool load_skill`。复用现有受限文件读取器及 PyYAML `safe_load`，不建立技能插件框架。core 在线程中读取配置目录并注入工具和动态目录提示，业务层不查找装配入口。快照在进程内只读，变更重启生效；技能未引入业务表或迁移。
- `agent/context.py` 使用官方 [SummarizationMiddleware](https://docs.langchain.com/oss/python/langchain/middleware/built-in#summarization)，保留官方消息切分、工具配对和 RemoveMessage/checkpoint 更新。通过其公开 summarizer callable 调用相同模型，`stream=False` 避免内部摘要流，关闭预先截断以保留早期目标；摘要异常直接向外传播。生产客户端仍为 `max_retries=0`。动态系统提示词不进入被压缩的消息列表。
- 原生 `ModelCallLimitMiddleware` 保留；官方 `wrap_model_call` 与摘要 callable 通过每轮 `KnowledgeContext.model_calls` 共同计数，使额外摘要请求仍受 20 次总预算约束。计数属于每轮注入数据，不使用全局可变状态；不修改官方循环。官方 `get_runtime` 取得当前注入 context，Agent 不导入 Service/Repo。
- 公开事件仍由 Runtime 仅投影 model 节点文本和登记工具进度，摘要节点不投影。SessionService 仍持有总时限、业务状态、引用校验和公开事务，View/Router 契约无需增加接口。checkpointer 保存压缩状态，PG turns 保留原始公开问答；新图/新 saver 续聊读取同一持久化状态。

## M6.1 已落地决策（2026-12-01）

- 采用服务端配置的 opaque Bearer token 摘要与稳定 UUID 映射，无账号/登录/共享模型。`services/auth_service.py` 只负责摘要验证；`routers/authentication.py` 使用官方 [FastAPI HTTPBearer](https://fastapi.tiangolo.com/reference/security/#fastapi.security.HTTPBearer) 做 Header 接入、依赖和 401/503 表达，core 仅创建 AuthService。配置只保存摘要，不落库原始 token；重启应用后映射更新。
- 所有会话/知识 Router 把认证依赖取得的 UUID 作为显式 `owner_id` 关键字传给 Service。Service 读取资源后统一验证归属，Repo 只读取/保存数据，View 不输出 owner/thread。认证适配没有进入 Service/Agent/Repo，Controller 继续拒绝身份等未知 JSON 参数。
- sessions 与 knowledge_bases 持久化 owner_id，documents/chunks 继承库归属，不冗余复制 owner。当前请求均按资源 UUID 查询，无按 owner 枚举接口，故不增加无实际查询需要的 owner 索引。`0003` 保留旧资源为 NULL 隔离状态；运维人工分配而不隐式认领。降级会删除归属信息，不用于保留权限的回滚。
- 会话 Service 的认证资源检查先于 busy/状态查询；只有成功占用本轮锁的请求才可释放它。知识重试/删除在占用锁前校验库与文档归属，锁内再读取状态。未授权请求不能观察他人忙碌状态或写入运行记录。
- `KnowledgeContext.owner_id` 在每轮由会话 Service 注入，Agent 知识工具仅把该可信值传给注入的 search/read callable，不向模型暴露 owner 参数，不导入 Service/Repo 实现。每次知识 Service 调用同时检查 owner、固定范围和 PG 可见性；checkpointer 的 thread 标识仍由已授权会话生成/提供，不接受 HTTP 指定。
- 健康和 OpenAPI 保持公开，业务认证未配置时返回 503，已配置但凭据无效时返回 401；跨 owner/NULL 资源与未知资源同为 404。只读工作区和技能仍为所有登记身份共享的服务端能力；本次不引入角色、ACL 分享、个人工作区、HTTP 审批、多实例或外部身份服务。

## M6.2 已落地决策（2026-12-01）

- `agent/approval.py` 注册官方 [HumanInTheLoopMiddleware](https://docs.langchain.com/oss/python/langchain/human-in-the-loop)，采用 per_call 模式和 approve/reject 决策。只在登记 import_knowledge 工具时装配，工具循环、interrupt 持久化和 Command 恢复全部交给官方图。原生 after_model 限定一次独立写提案；不自建 Hook 总线或审批引擎。
- `models/approval.py` 定义纯提案数据和审批快照；`repos/approval_repo.py` 只保存/查询快照及条件更新。会话 Service 负责身份、范围、有效期、状态和并发，事务内消费决定并将原 turn 恢复 running。core 注入 ApprovalRepo 与知识 Service 的 import_approved callable，不让 Agent 导入 Service/Repo。
- `agent/tools/knowledge_write.py` 使用 ToolRuntime 取得可信 owner、scope、批准的参数/工具调用标识和固定 document_id，核对后调用知识 Service。知识 Service 复用原入库流程，增加服务端指定 document_id 的稳定写入入口；相同 ready 文档复用，不自动重试未完成数据或重建分块。没有新队列、重试框架或通用插件系统。
- `AgentRuntime` 在 astream 完全结束后才报告内部 interrupt，SessionService 随后持久化审批和暂停状态，Router/View 只公开审批 ID、有效期。查看接口明确表达完整提案，流中不输出工具原文。官方拒绝 ToolMessage 带 hitl_interrupt_decision 通知，仅此类用户拒绝允许模型继续；其他 error ToolMessage 仍使本轮失败。
- 暂停保留同一逻辑 turn，持久化当前 evidence、model_calls、remaining_seconds；不把等待 15 分钟审批的时间算进执行预算。恢复时重新注入身份/知识范围，按同一个官方 thread_id 和精确 interrupt ID 恢复。checkpointer 与业务审批是先后提交，不宣称原子事务：审批事务失败阻断会话，不能返回暂停成功。
- 尚未消费的审批可在新应用生命周期的连接池/saver/图中恢复。决定先消费再执行，已接受决定在中断后不会自动重放；running 启动恢复继续按失败处理。工具写入和最终问答分属不同提交边界，文档可能 ready 而公开回答失败；固定 document_id 和查询/显式索引重试提供可观察结果，不伪称“恰好一次”。
- 0004 为审批新增独立表，外键关联 turn 且一轮一项审批。status/决定时间/决定主体及 JSON 类型有数据库约束；降级将暂停轮次安全失败并丢弃审批，保留知识文档与公开历史。未修改旧迁移或官方 checkpoint 表。

## M6.3 隔离文件写工具

参考 WeKnora `internal/agent/tools/sandbox_write.go` 的 overwrite/append 与输出不回显正文约定，以及 `internal/localsandbox/service_file.go` 的审批和原文件变更保护；未移植其执行引擎或 Shell。FileWrite 为纯数据，Agent 工具仅核对可信审批并调用注入回调；FileService 管路径规则、原文摘要与单进程写互斥，FileRepo 管目录描述符读取和临时文件原子替换。core 注入 FILE_OUTPUT_ROOT，Agent 不导入 Service/Repo。

现有官方 HITL、审批 action 快照与 HTTP resume 扩展支持 write_sandbox_file，保持一轮一个写提案及单次决定消费。文件使用 0700 所有者目录、0600 输出文件，拒绝链接目录/目标。小文件同步 I/O 在持锁期间完成，避免请求取消后后台线程继续写；不提供网络文件系统延迟保证。输出根目录需由部署方独占管理；摘要在本服务串行访问下防止旧内容覆盖，不能阻止外部进程并发写。文件与 PG/checkpoint 无跨存储事务，批准后的失败不能自动重放。沿用 knowledge_approvals 表，document_id 对文件 action 无文档语义，无新迁移。

## M6.4 隔离 Python 执行

新增 app/runners/python_runner.py 作为 Docker 进程适配，只承担异步子进程、受控参数、限时限量输出及容器清理，不访问业务表。PythonService 验证提案和输入文件摘要，通过 FileService 公共 read 接口复用所有者文件规则，再调用注入的 runner。Agent 的 run_python 仅调用注入的 execute，并核对可信审批与 tool_call_id；不导入 Service/Repo。core 读取服务端固定镜像 ID 并装配，SessionService 复用原审批事务与恢复流程，Model 保存纯提案与可信执行上下文。未新增 HTTP 接口或迁移。输入经 stdin 复制，输出为有上限的文本，不暴露持久化目录给容器。


## M6.5 知识研究子 Agent

app/agent/tools/research.py 使用官方 create_agent 构建命名 knowledge_researcher，以 @tool research_knowledge 封装异步调用。core 复用同一模型客户端，明确注入知识工具，子图 checkpointer=False，每次只提交任务消息。服务层、存储层和 HTTP 层无新增职责。

子图仅持有两个只读知识工具；共享注入的 KnowledgeContext 以传播 owner/scope、汇集本轮 evidence 与扣减模型预算，不复制父消息和审批权限。主图工具中间件输出委派进度，AgentRuntime 使用官方 lc_agent_name 排除子图文本增量。执行期限及取消由原 SessionService/AgentRuntime 负责，不建立后台任务队列或新的 Agent 循环。工具模式参考 [LangChain 官方子 Agent 文档](https://docs.langchain.com/oss/python/langchain/multi-agent/subagents)。

## M6.6 长期记忆

MemoryController 只定义请求和查询参数；MemoryRouter 认证并调用 MemoryService，MemoryView 负责响应结构。MemoryService 管所有者边界、固定 ID 幂等与事务，MemoryRepo 管明确 SQL，Memory/MemoryProposal 是纯数据。core 注入 Service，Agent remember/recall_memories 通过注入的可调用对象复用 Service，无反向导入。

0005 使用独立 memories 业务表（UUID、owner_id、content、created_at）和所有者/时间索引。已参考 [LangChain 长期记忆 Store](https://docs.langchain.com/oss/python/langchain/long-term-memory) 的跨会话及用户隔离概念；本阶段需要显式资源查询/删除、固定审批标识和 Service 事务边界，沿用现有 PostgreSQL Repo，不增加通用 Store 或向量索引。checkpoint 仍仅管理会话状态，Milvus 仍仅服务知识检索。

审批 action JSONB 支持 remember，沿用 document_id 预分配记忆 ID，无审批表变更。恢复时校验原 action、owner 与中断，注入 approved_memory 后工具核对 call ID/原样参数。记忆工具不授予知识研究子图。服务只在新查询时应用删除，历史/checkpoint/审批副本和在途输入不撤回，不将物理删除业务行描述成全链路遗忘。

## M6.7 隔离 Shell

PythonRunner 在容器固定引导程序内使用 `os.dup2(1, 2)` 合并脚本 stdout/stderr，宿主 Docker CLI 的 stderr 继承服务日志通道。避免宿主 gRPC fork 诊断混入工具数据；不匹配或过滤诊断字符串，不调整全局 gRPC 日志级别，不放宽文件描述符继承限制。ShellRunner exec 后沿用该容器内描述符绑定，输出上限和取消清理保持原规则。

ShellExecution 为纯提案数据；run_shell 工具核对可信审批后调用注入的 ShellService。Service 校验本人文件名、归属和审批后摘要，FileService 提供原文；ShellRunner 复用 PythonRunner 的输入副本、容器资源约束、输出限制与取消清理，在容器 Python 引导后以 os.execv 替换为 /bin/sh。宿主始终使用异步 create_subprocess_exec 调用 Docker，用户命令不进入宿主 Shell 或 Docker 参数。独立 SHELL_SANDBOX_IMAGE 配置避免启用 Python 时隐式开放 Shell；镜像需提供 Python3 和 /bin/sh。SessionService 复用原 checkpoint/HITL 快照绑定、一次消费和本轮预算，不增加审批框架或迁移。

## M7：管理与逻辑删除（2026-12-02）

管理接口沿用知识/会话各层对应模块。Controller 定义分页与元数据 schema；Router 接入认证和 HTTP 状态；Service 判断所有者、删除状态、引用和执行冲突；Repo 提供排序分页、简单关联查询与状态写入；View 只表达公开字段。列表在 SQL 中按 owner 过滤，不将全文、thread_id 或模型/索引配置投影到列表。

`0006` 增加 sessions.name 与 deleted 状态、knowledge_bases.status 及所有者/创建时间分页索引。采用逻辑删除保留 checkpoint、审批、公开记录及知识原文，避免跨官方 checkpoint 和业务表做不可兑现的原子擦除。整库删除先提交可见性撤回，再清理 Milvus collection，失败可观察并显式重试。文档元数据修改不变更 chunks 或向量，检索继续从 PG 回填。

SessionService 复用原执行互斥集管理编辑/删除；KnowledgeService 通过公共 access 上下文记录在途知识操作，SessionService 创建引用会话时持有该上下文直到提交。整库删除拒绝在途访问及未删除会话引用；Agent、Router 不接触这些内部状态。互斥仍为进程内，单 worker 限制不变。

## M8：上传文本接入现有知识链路（2026-12-02）

UploadDocumentRequest 在 Controller 定义 multipart 参数和文件名校验，KnowledgeRouter 使用 FastAPI Form/UploadFile 异步读取有界文件，映射错误并调用 Service；来源标签不进入服务器文件路径。原 BoundedKnowledgeRoute 仅对 upload 路径提升总请求体上限到 11 MiB，其他知识路径继续 1 MiB。

KnowledgeService.import_upload 先检查可信 owner/知识范围并持有 access，再在线程中调用 services/knowledge_parser.py 的纯解析函数。解析模块仅适配 pypdf 和 python-docx，不操作业务存储；失败转换为明确的 FileParseError，Service 再转换为 KnowledgeError。解析成功调用现有 import_document，使用同一绝对期限，保留入库超时的 document_id 和 failed 状态，不另建索引流程或后台队列。Model、Repo、数据库结构与 Agent 工具无需变更；已有 0006 仍为 head。

固定文件/展开大小、PDF 页数和正文上限保护当前资源边界。同步解析采用 asyncio.to_thread，线程仅返回文本，不持有数据库、HTTP 上传句柄或索引写权限；取消后不消费迟到结果。该方案不提供第三方解析的硬 CPU/内存隔离。保留原始文件需另行确定存储与删除契约，本阶段 PG content 保存的是提取正文。

依赖与 API 参考：[FastAPI 文件表单](https://fastapi.tiangolo.com/tutorial/request-files/)、[pypdf 文本提取及内容流资源说明](https://pypdf.readthedocs.io/en/stable/user/extract-text.html)、[python-docx 文档顺序迭代](https://python-docx.readthedocs.io/en/latest/api/document.html)。未加入 OCR、格式转换服务或 LangChain Loader 封装；现有知识 Service 接收提取文本即可复用完整业务链路。

## M9.1：开发评测与产品检索分离（2026-12-02）

固定语料放在 `evaluations/retrieval/`，HTTP 评测入口放在 `scripts/evaluate_retrieval.py`，使用已有 HTTPX 和 Pydantic，不增加依赖。它作为开发客户端使用公开知识接口，不导入 Repo、Service 或装配入口，不提供第二套检索实现。产品各层、索引与迁移保持现状；后续增强须用相同样例单独比较。测试中的确定性 embedding 仅作流程替身，真实语义模型报告单独标记。
