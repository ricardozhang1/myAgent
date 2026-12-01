# myAgent 编程约定

## 当前授权与项目目标

项目使用 FastAPI + LangChain，提供 HTTP API，严格遵守下述分层约定。所有新增逻辑必须遵守，原有将业务、Agent 和存储放入 Model 的 MVC 约定已由本约定替代。

**M1–M5、M6.1 与 M6.2 已完成。M6.1 提供认证/归属，用户确认的 M6.2 实现 Agent 文本知识入库审批、HTTP 恢复和持久化；其他写工具、Shell 与高级 Agent 能力仍为候选，待具体需求授权。** 用户后续授权某阶段后，在该阶段内持续完成实现和验证，不为日常可逆步骤反复请求确认。

优先阅读：`README.md` → `docs/specification.md` → `docs/architecture.md` → `docs/plan.md`。开发流程详见 `docs/development.md`。

## 实现与评审原则

使用 `$avoid-overkill`。本机安装位置为 `~/.codex/skills/avoid-overkill/SKILL.md`；其他环境未安装时，仍须遵循本文件的精简原则。

- 只完成本次请求对应的目标，先写清验收行为，再选择实现。
- 优先使用 LangChain、LangGraph、FastAPI、标准库已有能力。
- 不自建 Agent 工具循环、Hook 总线、插件框架、多模型路由或通用 Repository 基类。
- 新增重试、回退、抽象或配置项，必须对应明确契约、已观察故障或实际安全边界。
- 不静默切换模型，不吞掉异常后返回成功，不为通过测试硬编码结果。
- 保留已有工作；不擅自重构相邻模块，不修改参考教程。
- 未获请求不提交、推送或发布；不要把密钥、会话记录、工具内容提交到 Git。

## 分层强制边界

| 位置 | 允许承担的职责 | 禁止承担的职责 |
| --- | --- | --- |
| `app/routers/` | APIRouter、路径/方法绑定、依赖接入；使用 Controller 校验参数后调用 Service，交给 View 表达并映射 HTTP 状态 | 业务规则、Agent 执行、直接调用 Repo |
| `app/controllers/` | 请求参数 schema，以及类型、必填、长度、格式等纯参数校验 | 路由注册、调用 Service/Agent/Repo、查询数据、业务校验、响应与状态码映射 |
| `app/services/` | 业务用例、业务校验、状态转换、并发控制与事务边界；调用 Agent 和 Repo | 路由注册、HTTP Request/Response、HTTPException、直接编写 SQL 或执行底层存储查询/写入 |
| `app/agent/` | LangChain Agent 构建与执行、提示词、工具适配、middleware、注入的官方 checkpointer | HTTP 处理、业务表操作、导入 Service 或 Repo 实现 |
| `app/repos/` | 简单明确的 PostgreSQL/Milvus 查询与写入、数据映射；使用 Service 传入的事务上下文 | 业务流程、权限决策、业务状态转换规则、模型调用、Agent 编排 |
| `app/models/` | 与数据对应的纯数据结构、字段与枚举 | 业务逻辑、Agent、工具、存储操作、HTTP 处理、依赖装配 |
| `app/views/` | 响应 schema、数据结果的纯转换、JSON/SSE 表达 | 请求参数校验、业务逻辑、模型调用、工具执行、读写业务状态 |
| `app/core/` | 配置、应用生命周期、依赖装配 | 聊天编排、工具规则等业务逻辑 |

`main` 只组装应用与注册 Router。主链路为 Router 使用 Controller 校验参数 → Router 调用 Service → Service 调用 Agent / Repo → Router 使用 View 表达结果。Controller 不调用 Service；资源存在性、访问范围、状态是否允许等需要业务数据的校验归 Service。请求校验优先使用 FastAPI/Pydantic 原生能力，校验定义放在 Controller，不重复手写框架已完成的检查。

业务代码使用 `app/services/`，数据访问使用 `app/repos/`，Agent 独立放在 `app/agent/`。Service、Agent、Repo、Model 不依赖 Router、Controller、View 或 HTTP 类型；Model 不反向依赖其他业务层。

## 高内聚、低耦合的模块划分

- 在各层内按会话、知识等业务职责组织模块，同一业务在各层的模块保持对应。具体布局以 `docs/architecture.md` 为准，按已授权阶段创建。
- 业务规则集中在所属 Service，数据库操作集中在对应 Repo，数据结构集中在对应 Model；不把全部职责堆入大文件，也不为单个转发动作增加空层。
- 跨业务调用使用明确的公共服务方法和数据类型；不得访问其他模块的私有成员、内部可变状态或绕过对应 Service 执行业务操作。HTTP 和 Agent 知识工具复用同一知识 Service。
- 依赖方向必须单向，禁止循环依赖、通配符导入和通过全局可变对象共享业务状态。Agent 工具通过注入的可调用对象访问知识 Service，不反向导入 Service；View 仅依赖数据类型。
- `core` 创建和注入模型客户端、数据库连接、Repo、Agent 与 Service；业务模块不反向调用装配入口寻找依赖。Repo 可以使用必要的联表、过滤或批量语句，但复杂流程、状态判断和跨存储协调必须留在 Service。
- 仅在存在实际复用时提取公共模块；禁止将无关逻辑塞入 `utils`、`common` 或通用基类。评审必须检查职责归属、公共接口和依赖方向，越界时先修正再交付。

## Agent 与 HTTP 规则

- 复用 `create_agent`、`@tool`、原生 middleware/checkpointer；服务链路使用受支持的异步接口。
- Agent 问答的 SSE 流式返回是 M2 必选能力；复用官方异步流，View 表达公开事件，Service 在 checkpoint 与公开结果提交成功后才产出完成结果。开流前错误使用 HTTP 状态，开流后错误使用 SSE `error`；断连取消未完成执行并清理资源，不泄露内部推理、工具参数或工具全文。具体契约见 `docs/specification.md`。
- `async def` 中不得直接运行同步网络、长时间文件操作或子进程等待；必要时使用异步实现或线程池。
- 业务模块不调用 `input()`、终端审批、REPL 或 TUI；日志使用 `logging`。
- 会话历史由 checkpointer 管理，每轮只提交新增消息，禁止共享全局历史列表。
- `session_id` 对应内部 `thread_id`；同会话并发执行的控制属于 Service。
- 所有业务 HTTP 接口必须认证；调用者身份由服务端 Bearer Token 摘要映射取得，不能信任客户端 owner 字段。会话和知识库归属在 Service 检查，Agent 知识工具必须传播可信 owner_id，同时验证知识范围。未归属旧资源不可访问；未配置认证不回退匿名访问。
- MVP 使用进程内状态时，只运行一个 worker；不能宣称重启后恢复或支持多实例。
- 工作目录与工具权限由服务端配置，不能直接采用模型或 HTTP 客户端传入的任意路径。
- 文件工具维持明确登记的受限只读能力；M6.2 仅开放经官方 HITL 和所有者审批的文本知识入库。其他写入与 Shell 仍为候选，不能以模型指令绕过审批或扩大范围。
- 审批必须绑定原样提案与持久化中断，默认 15 分钟过期，一轮至多一次。暂停不进入成功历史，批准状态不等于文档 ready 或问答成功；重复决定不能重复写入。等待审批后恢复仍共享本轮剩余模型/时间预算。
- 开发助手使用的 skill 与产品 Agent 的运行时 skill 分开管理。

## 验证与交付

- 测试可观察的 HTTP/Agent 行为，避免针对私有实现堆叠 mock。
- 默认验证使用无需真实密钥的模型替身；真实模型验证单独记录，不能把离线结果称为真实联调通过。
- 变更后运行与本次范围匹配的检查，记录实际命令、结果及未验证项。
- 同步更新 `docs/plan.md` 状态；接口行为变化时更新规格，架构决策变化时更新架构文档。
- 中文沟通与文档，代码标识符使用英文。交付说明包含改动、验证和必要的限制。
