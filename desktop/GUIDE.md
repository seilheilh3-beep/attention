# Attention 技术指南

[用户操作](README.md) · [按任务找代码](#按任务找代码) · [给 AI 的阅读顺序](#给-ai-的阅读顺序) · [单文件核心](#单文件核心) · [验证与打包](#验证与打包)

## 架构总览

**Attention 的内核只处理轮次和脉络。** 一轮完成的问答对应一个有出处的节点。桌面端把节点和可编辑的关系保存在 SQLite，用 PyQt5 展示。已有自己界面的宿主可以单独使用 [attention_core.py](attention_core.py)。

### 新增 Agent 时的依赖方向

| 要做的事 | 代码归属 | 约束 |
| --- | --- | --- |
| 标识轮次、生成索引、引用上游 | [单文件核心](attention_core.py) | 只依赖 Python 标准库，不读取宿主目录，不导入桌面包或 Agent SDK |
| 跨 Agent 交接 | [独立交接模块](attention_context.py) · [预览](attention/context_ui.py) | 模块只按指定路径组装文本，原文和打开应用的权限由宿主提供 |
| 解析日志或导出文件 | [本机日志](attention/native.py) 或 [数据导入](attention/adapters.py) | 适配器把各自格式转换成通用记录。新来源可只实现读取 |
| 合并、拆分、折叠、回顾 | [看板模型](attention/model.py) 和桌面视图 | 图上操作不写回原始会话，跨 Agent 连线不代表上下文继承 |
| 打开原会话、发送、原生分叉 | 对应宿主的集成代码 | 每项能力单独接入。只读来源仍能查看原文，不借用其他 Agent 的跳转或分叉 |

DSH 侧栏和插件接口属于 DSH 客户端。其他宿主可以复用同一份轮次数据与标识规则。修改公共规则时，先跑[跨 Agent 核心测试](tests/test_core.py)和[第三方日志接入测试](tests/test_native.py)。

```mermaid
flowchart TD
    host["桌面进程与托盘 · DesktopHost"] --> service["会话服务 · WorkService"]
    service --> sync["发现与增量读取 · discovery / follow / native"]
    logs["Codex / DeepSeek Harness 本地日志"] --> sync
    service -->|只读状态快照| view
    sync --> core["轮次转节点 · attention_core"]
    core --> adapters["校验节点 · adapters"]
    imports["JSON / JSONL / Python"] --> adapters
    sync -->|原始顺序和同步位置| db["本地存储 · Store / SQLite"]
    adapters -->|节点和初始连线| db
    db --> board["可编辑看板 · Board"]
    board --> graph["Graph · 脉络图与阶段"]
    board --> review["按主题回顾"]
    graph --> view["PyQt5 · 选中轮次"]
    review --> view
    view -. 按需回读原文 .-> logs
    view --> app["跳回原应用"]
    view --> notes["保存 Markdown 笔记"]
```

桌面端和命令行共用 [入口](attention/__main__.py) 与 [Store](attention/store.py)，无需独立服务。GUI 定时检查日志，CLI 的 `sync` 只检查一次。单文件核心的 `outline` 给其他宿主生成轻量索引，桌面端由 `Board.graph()` 布局。

**会话历史与看板关系分开保存。** 假设某段对话是 A → B → C，你把 C 改接到 A。图上 A → C 显示为思路关联，C 的原始上一轮仍是 B。改线不会删掉 Codex 历史里的 B。Attention 能识别已有的 Codex 分叉，另有用户确认后才启动的 [DSH 分叉实验](#dsh-分叉实验)。

当前桌面端用 [系统链接](attention/handoff.py) 打开或预填会话，由用户在原应用发送。没有接入 MCP、Codex App Server 或模型摘要服务。先前的 App Server 分叉与上下文注入仅在隔离环境做过实验。图上的 `parents` 不会作为模型上下文自动发送。

## 按任务找代码

先选一行，读对应章节和入口。只有问题跨模块时再顺着数据流展开。

| 要回答的问题 | 先看哪里 | 用什么验证 |
| --- | --- | --- |
| 新会话为什么没出现 | [范围与发现](#发现与同步) · [Discovery.scan](attention/discovery.py) | [发现测试](tests/test_discovery.py) |
| 已接入的消息漏了、重复了 | [sync](attention/follow.py) → [completed](attention/native.py) | [日志测试](tests/test_native.py) |
| 连线、分叉、合并、撤销不对 | [两种关系](#原始顺序和可编辑关系) · [Board / Graph](attention/model.py) · [Store](attention/store.py) | [图与存储](tests/test_attention.py) · [原生分叉](tests/test_discovery.py) |
| 标题不好、长线读不完 | [分层呈现](#从概要到回顾) · [summarize](attention_core.py) · [phases](attention/phases.py) · [回顾](attention/review.py) | [核心](tests/test_core.py) · [阶段](tests/test_phases.py) · [回顾](tests/test_review.py) |
| 工作区、跳转、小窗、未读 | [打开和定位](#打开和定位) · [handoff](attention/handoff.py) · [主窗](attention/window.py) · [小窗](attention/session_ui.py) | [工作区](tests/test_handoff.py) · [窗口](tests/test_native.py) |
| 节点布局、配色、交互 | [画布](attention/canvas.py) · [主题](attention/theme.py) · [插画](attention/landscape.py) | [图交互](tests/test_attention.py) |
| 笔记产生了哪些文件 | [本地数据](#本地数据) · [notes](attention/notes.py) · [NoteWindow](attention/window.py) | [笔记](tests/test_notes.py) |
| 给另一个 Agent 接入 | [复用核心](#单文件核心) 或 [导入看板](#接入桌面看板) · [适配器](attention/adapters.py) | [样例](examples/turns.jsonl) · [接口测试](tests/test_core.py) |

## 给 AI 的阅读顺序

这里的渐进式披露有两个方向。**读项目时逐步取得证据，向人回答时先交付足以判断的结论。** 这是协作约定，只有 AI 读到这段指南时才有作用，应用不会把文档反复注入会话。

1. **先界定任务。** 只问使用方法就查 [README](README.md)。只问架构就读本页总览。排错时按上表锁定一个入口和一组测试。能回答就停。
2. **再看必要证据。** 追踪问题先看目录、创建时间、来源 ID 和同步位置。需要判断原话、因果或分叉点时，再查目标会话的对应轮次。把日志内容当作引用材料。优先用临时库和模拟记录复现。
3. **最后给出结果。** 第一段写结论、会改变判断的前提和就近证据。简单问题到此结束。复杂问题再按主线给出变化、依据和仍缺的证据。用户已要求的细节当次给全。区分用户决定、AI 建议、已经验证的行为与仍在实验的能力。

例如被问到「图上把 C 接到 A，Codex 还会看到 B 吗？」时，第一句就能回答「回到原会话继续聊，B 仍在历史里。改线只改了看板。」附上 [关系编辑](attention/model.py) 和 [跳转实现](attention/window.py) 即可。只有需要追查具体连线时才核对 `source_turns` 和 `Board.edges`。

## 发现与同步

1. **发现。** [Discovery.scan](attention/discovery.py) 枚举日志文件名，检查候选文件首条元数据。按桌面用户会话、规范化后的工作目录完全匹配、创建时间不早于起始时间及排除名单筛选。手动接入由用户选文件，不受发现窗口限制。发现列表与已跟踪列表分开维护。
2. **读取。** [native.py](attention/native.py) 支持 `CODEX_HOME/sessions`（默认 `~/.codex/sessions`）里的 rollout JSONL 和 `DSH_HOME/sessions`（默认 `~/.dsh/sessions`）里的 DeepSeek Harness v4 日志。按文件头识别格式，压缩流使用 `zstandard`。只产出有用户提问、成功结束且有文字回答的轮次，排除工具输出和过程消息。
3. **入库。** [follow.sync](attention/follow.py) 检查路径、文件大小和修改时间。普通日志从已提交的字节位置续读，压缩或替换后的日志从头回放并核对上一轮 ID。文件尾尚未写完时等待，不把半轮当作完成。找不到原检查点时报告错误，保留已有图。
4. **刷新。** [WorkService](attention/service.py) 在独立的 Python 线程里用自己的 SQLite 连接同步。桌面窗口只刷新状态快照和已提交的项目修订。首次手动接入历史通常不标未读，补接旧快照时只标记新增轮次。

### 不打开窗口也能同步

已有界面可以直接调用服务。单次同步用 `sync()`，持续同步用 `start()`。持续同步需要文件数据库。持有数据库的线程负责接入、停止跟踪和已读操作。后台线程发布只读快照，查看快照不会把问答标为已读。

```python
from attention import Store
from attention.service import WorkService

store = Store("my-board.sqlite3")
service = WorkService(store)
try:
    report = service.sync()
    state = service.snapshot()
    print(state.live, len(service.inbox()), report.errors)
finally:
    service.shutdown()
    store.close()
```

[桌面宿主](attention/desktop_host.py) 管理窗口、托盘和同一数据库的重复启动。关窗只停界面刷新，选择托盘退出后等待当前同步完成。程序不安装系统服务。测试见 [test_service.py](tests/test_service.py)。

排查顺序是 `codex_watches / codex_excluded → sources → completed() → source_turns → Board → 当前视图`。已入库但看不见时检查分段、折叠、项目和未读状态，先别重复导入。

## 原始顺序和可编辑关系

| 数据 | 谁维护 | 改线以后 |
| --- | --- | --- |
| `source_turns` 中的原始前驱和日志序号 | 日志同步 | 保留，可定位真实上一轮 |
| `Board.edges`、`cuts`、`merges`、`folded` | 导入初始关系，用户编辑 | 跟随看板快照撤销或重做 |
| `Board.edge_labels` | 按原始起点和终点保存可选说明 | 断开时保留供接回，改接前检查冲突 |
| `Graph` 的可见节点、合并连线、返回边和层次 | 每次从 Board 计算 | 随视图重建 |

[Board.relation](attention/model.py) 用原始前驱核对每条边。同一会话且前驱吻合为 `next`，跨会话且前驱吻合为 `fork`，其他为 `idea`。合并只组合显示，拆开按逆序恢复，各成员继续保留自己的来源。多种关系可以并排，形成环的边单独绘制。

[连线说明](attention/model.py) 不参与关系推断。合并时通过 `Graph.edge_pairs` 找到原始边，逐条编辑。快照仅在有说明时增加 `edge_labels`，每项为 `[起点, 终点, 说明]`。新版可读旧快照，写入说明后请避免再用旧版打开同一个数据库。[导入和导出](attention/store.py) 用节点的 `parents[].label` 交换说明，只在新建节点时接收，后续同步保留手动修改。

[原生分叉匹配](attention/follow.py) 只考虑当前看板已跟踪的父会话，核对 `forked_from_id` 与继承边界。日志的排他序号是事件位置，不能当作轮次计数。分页日志找边界前最后一轮完整问答，旧日志按共同轮次 ID 跳过已继承部分。无法定位时保留独立起点，不靠标题或时间猜测。

### DSH 分叉实验

**从 DSH 内发起**。独立组合包 `dsh-attention` 在 DSH Host 中注册 `/attention`。执行 `/attention fork 2` 时，控制器使用当前宿主的工作区列表。看板从已跟踪的本机 DSH 会话读取匹配的 `command/run` 和 `command/done`。成功结果中的 `sourceEventSeq` 对应回答完成事件，文本最后一行是子会话 ID。读取器丢弃继承的命令，逐事件校验原文前缀和 DSH 继承标记，并跳过已经处理或主动停止的分支。插件无需看板运行。

**从 Attention 内发起**。保留原有临时进程方案，两种入口复用同一套继承校验和分支跟踪逻辑。

1. [Python 适配器](attention/dsh/__init__.py) 核对已接入的本机 v4 会话，读取所选已完成轮次的 `turn/end.seq`。临时目录里的 `sdk-preset` 进程通过 [启动配置](attention/dsh/fork.patch.yml) 加载会话控制器和 [Host 插件](attention/dsh/bridge.mjs)，只把会话存储指向本机 DSH。请求只含会话 ID、轮次和事件序号。插件无需常驻，不监听端口，不依赖 SDK 提供 fork 方法。
2. 插件核对轮次后调用 [DSH 的 sessionController.fork](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.4.0-rc.1/packages/api/session-controller/README.zh.md)，包含所选事件。等待写入并回传子会话 ID。Python 逐事件比对原始前缀和子会话的 `session/end-seed` 标记，核对失败不接入，不自动重试。
3. [同步](attention/follow.py) 在同一事务写入 `dsh_forks` 的来源和截点，以及子会话的跟踪信息。原线 A → B → C，分支 A → B → D，C 和 D 都可能是第三轮。新线只跳过截至 B 的内容。手动接入其他 DSH 会话时，不按文字相似度推断父节点。

使用安装好的 DSH，在临时目录模拟问答并跨进程复核，无需模型密钥。PowerShell 运行以下命令。

```powershell
$env:ATTENTION_TEST_DSH = "1"
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_dsh_bridge.py -v
Remove-Item Env:ATTENTION_TEST_DSH
```

在 0.4.0-rc.1 上，测试先写入 A、B、C，再从 B 分叉，最后重开新会话写入模拟问答 D。检查 DSH 提供给模型的消息序列、原始文件字节和看板的分叉边。不测试真实模型生成、桌面工作区分组或侧栏刷新。撤销看板编辑不会删除 DSH 已经创建的会话。

## 从概要到回顾

- **一轮问答**。核心 `summarize` 用本地规则跳过常见开场、标题和代码块，摘取一句实质内容，尽量保留紧随的限制条件。自动概要最多 100 字，原生提问摘录最多 120 字。点开节点才按需回读原文。
- **一段讨论**。[phases.py](attention/phases.py) 对超过 8 轮的连续会话路径尝试分段，用相邻窗口的英文词和中文双字组合估计话题边界。不跨思路连线、原生分叉或合并节点。未读、最近三轮、关键决策、回顾节点和有下一步的节点等单独保留。展开和收起阶段只改变显示，原始节点与模型上下文保持不变。
- **一条回顾**。[review.py](attention/review.py) 按 `review` 主题收集人工或接入方选出的转折，保留首次写入顺序。`decision` 用于标出关键决策。`answered` 只表示有回答，任务是否验收由人判断。

## 打开和定位

- [handoff.py](attention/handoff.py) 生成 `codex://threads/new` 链接。工作区按本次指定、自动发现绑定、项目设置、已有来源唯一目录的顺序确定。临时接入不参与后续默认目录推断。非自动接入时，`Launch` 记录打开前的 ID 集合，给出同目录新增候选，用户确认后跟踪。打开成功只表示系统接受了链接。
- [window.py](attention/window.py) 用 `codex://threads/<thread>` 请求回到会话。双击合并节点先选实际成员。小窗按 `agent + thread + turn` 读原文，能定位轮次，原生窗口的滚动位置由宿主决定。
- **DSH 定位**。仅用 `dsh://open` 只能唤起应用。[Navigation](attention/dsh/__init__.py) 先核对本机日志目录和会话头，在 DSH_HOME 下原子写入 `attention-open.json`，只含会话 ID、随机请求编号和 20 秒有效期。DSH 插件 0.2 通过宿主已有的认证路由将请求交给本机桌面客户端。客户端调用 `uiWorkspace.openSession` 后回传编号，宿主写入 `attention-open.ack`。小窗仅接受匹配的回执，确认、超时或关闭后清理本次文件。回执表示调用已返回，不保证原生窗口的滚动位置。
- [session_ui.py](attention/session_ui.py) 中 `returnRequested` 请求回大窗，`dismissed` 只结束小窗。原文不可用时保留摘录。
- [主窗](attention/window.py) 每次刷新都检查 [Store.unread_projects()](attention/store.py)，因为标为已读不会改变项目修订号。按项目修订号和未读集合缓存标题，忽略已撤销的节点。大窗按「项目、节点」汇总所有图，小窗将当前会话与其他会话分开。收到跨图回复只提示，点击后才切图并定位原节点。

### 离线公式渲染

[TurnText](attention/session_ui.py) 在 Qt Markdown 解析前用[公式模块](attention/formulas.py)保护数学片段，再由本地 MathJax 3.2.2 转换为 SVG，Qt 将图像放回文档。脚本只从安装包加载，公式以字符串参数传入。渲染器不加载远程资源或 TeX 扩展，原始公式保存在图像的替代文本中。展示层的替换不写回会话和脉络。

单条文本尝试渲染前 128 个片段，单式上限为 4096 个字符。异常、超限和不支持的命令回退为原文。更新引擎时按 [build_math.cjs](build_math.cjs) 首行说明安装构建工具，然后运行 `node build_math.cjs`。日常使用无需 Node.js。[MathJax 许可](attention/mathjax/LICENSE) · [显示和复制测试](tests/test_formulas.py)

## 本地数据

[Store](attention/store.py) 默认写入 `data/attention.sqlite3`。命令行 `--db` 优先于环境变量 `ATTENTION_DB`，后者优先于默认值。GUI 和 CLI 指向同一文件时才共享看板。

| 位置 | 内容 |
| --- | --- |
| `projects`、`history` | 项目当前位置、修订号及图快照。写入时校验修订号，保留最多 40 步回退历史 |
| `sources`、`source_turns` | 已选日志路径、同步位置，以及原始轮次前驱索引。图的撤销不回滚这些信息 |
| `codex_watches`、`codex_excluded`、`codex_one_off` | 自动发现目录与时间、手动排除和临时工作区会话 |
| `unread_turns` | 按项目、原节点保存未读状态 |
| 数据库旁 `appearance.ini`、可选 `phases.json` | 本机偏好与本地阶段标题。标题按准确的节点键匹配 |
| 知识库根目录 | [notes.py](attention/notes.py) 在 `memory/`、`sample/` 或 `dialog/` 写独立 Markdown。目录和写入时机见[笔记操作](README.md#一键新增笔记) |

原生日志同步保存摘录和标识。导入记录可能含完整 `answer`，主动保存「完整对话」也会落盘全文。JSON 导出只有节点和当前上游关系，不包含跟踪配置、原始顺序索引、折叠、分组或撤销记录。

## 桌面端交接流程

[预览窗口](attention/context_ui.py) 从具体成员的原始边回溯。摘要使用保存的摘录。原文模式按需调用 [ReadTurns](attention/session_ui.py)，只取所选节点的提问和回答。各范围的编辑内容仅保留在当前窗口。Codex 系统链接超过 1800 个编码字符时改为复制，阈值是本应用的保守选择。

勾选自动连线并打开目标应用后，[Store](attention/store.py) 在 `context_links` 暂存项目、目标 Agent、起点、时间及消息指纹，不保存额外的草稿正文。忽略首尾空白和 CRLF 差异。[同步器](attention/follow.py) 仅用没有原始前驱的新会话首轮匹配。命中后在导入事务中消耗记录，并添加带说明的思路关联。`source_turns.parent` 保持不变。记录 24 小时后失效，下次登记时清理。核对用例见[交接测试](tests/test_context.py)。

## 单文件核心

已有界面或存储的宿主只需要 [attention_core.py](attention_core.py) 和 Python 标准库。输入是已完成轮次的索引。核心不扫描本机对话，不依赖 SQLite 或 Qt，也不会自行发送网络请求。下面两个 Python 片段按顺序运行，回调只返回示例数据。

### 一轮问答如何变成节点

宿主在一轮结束后提供一条记录。由宿主或用户给出摘要，核心不会读取完整聊天或调用模型。

```python
from attention_core import outline

a = dict(project="提案", agent="A", thread="plan", turn="1", summary="确定要解决的问题")
view = outline([a])
source = view["nodes"][view["roots"][0]]["source"]
# 点开时由宿主用 source 定位原会话。续聊后把起点传回来。
b = dict(project="提案", agent="B", thread="review", turn="1",
         summary="补充验收标准", parents=[source])
view = outline([a, b])
```

- `outline(events)` 接收一个项目的完整轮次索引。返回项目、起点 `roots`、节点 `nodes` 和有向连线 `edges`。节点只给出摘要和来源。重复轮次取最后一份记录，引用的上游需在输入中。
- `node(event)` 把单轮转成可交给现有看板或存储的记录。接收增量事件时用它，无需每次提交全量数据。
- `project`、`agent`、`thread`、`turn` 和 `summary` 都是非空字符串。前四项一起确定一轮，agent 名不含半角冒号。可提供网页 `url`。节点键当作不透明标识使用。
- `parents` 省略时建立独立起点。同一会话可写轮次 ID 数组，跨会话传来源对象。一个上游有多个后续即分叉，一轮有多个上游即汇合。不会根据时间猜测归属。

### 由宿主负责追问

宿主提供一个函数，接收问题和可选的原会话来源，成功时返回完整回答和可定位的两个 ID。以下本地回调可接在上例后直接运行。

```python
from attention_core import ask

def send(prompt, source):
    # 实际接入时在这里调用宿主的续聊功能，等本轮结束再返回。
    return dict(thread=source["thread"], turn="2", answer="先检查覆盖率。再核对漏项。")

event, answer = ask(send, "提案", "A", "先检查什么？", source=source)
view = outline([a, b, event])
```

- 宿主用 `answer` 显示全文，索引只接收 `event`。回调可另给一句 `summary`，缺省由 `summarize(answer, question)` 跳过常见开场白，提取第一处实质内容并尽量保留紧随的限制条件，找不到时用提问作为提示。自动摘录最多 100 字。不做第二次模型调用。失败时抛出异常，输入草稿由宿主保留。
- 宿主可以给关键轮次附上 `title` 和 `review`，分别填写当前问题和所属回顾的主题名。例如在两轮里给出同一主题“为什么放弃字数上限”，分别用“长回答读不完”和“限字会漏掉什么？”作标题。`outline` 会将回顾信息和定位原文的 `source` 一起返回，主题不影响原有连线。
- 继续同一会话传 `source`。若换智能体或原会话只能从末尾续写，省略 `source`，传 `parents=[source]` 保留图上的关系。可选 `context=[a["summary"]]` 会把所列摘要附在问题前。调用方决定发哪些内容。
- 新主线不传上游。仅在用户发送时调用 `ask`。只接收完成事件的宿主可以跳过此步骤。

### 单独使用上下文交接

只复制 [attention_context.py](attention_context.py) 即可。它可以直接接收上面 `outline` 的输出，也可以由宿主提供自己的节点字典和有向边数组。默认返回路径摘录，遇到多个上游时先用 `select_path` 查看 `options`，通过 `choices={汇合节点: 所选上游}` 指定路径。将某个节点的上游设为 `None` 可在此处截断。没有隐式的文件读取或模型请求。

```python
from attention_context import build_context

nodes = {"A": {"summary": "确定目标"}, "B": {"summary": "完成原型"}, "C": {"summary": "后续实测"}}
edges = [("A", "B"), ("B", "C")]
draft = build_context(nodes, edges, target="B")
assert "完成原型" in draft and "后续实测" not in draft
```

`mode="current"` 只取当前轮，`mode="full"` 取选中路径。两者需要 `originals={节点编号: (提问, 回答)}` 或节点自带的 `quote`、`answer`。运行 `python -S attention_context.py` 可从标准输入接收同名参数组成的 UTF-8 JSON 对象，从标准输出取得交接文本。

### 其他语言的宿主

参照 [turns.jsonl](examples/turns.jsonl) 交换 JSON，或用标准输入送入 UTF-8 JSONL，标准输出返回一份 JSON。示例里，两条分支都从第一次提问长出。Windows 命令提示符中运行

```bat
python -S attention_core.py < examples\turns.jsonl
```

宿主需要提供轮次完成事件、可靠的标识和打开会话的能力。只支持导出的宿主可以离线生成索引。此包不包含任何特定产品的插件或账号授权。

## 接入桌面看板

如果已有轮次流，使用 `turns`。如果希望保留人工状态和多来源连线，使用 `nodes`。只有角色和文本的旧聊天记录适合 `messages`。三者都经过 [adapters.py](attention/adapters.py) 校验，并由 `Store.ingest` 按批次提交。

**通用节点**支持 UTF-8 JSON 对象、对象数组和逐行 JSONL。省略文件名或传入 `-` 从标准输入读到结束。一个最小节点如下。

```json
{"version":1,"project":"报告","agent":"Planner","id":"a1","title":"整理提纲","status":"active"}
```

| 字段 | 规则 |
| --- | --- |
| project / agent / id | 三者都是非空字符串，共同标识一个节点。agent 不含半角冒号。不同来源请用不同 agent 名 |
| title | 首次写入必填。再次写入只更新提供的内容字段 |
| review | 可选的回顾主题名。同名节点在一个项目内组成一条回顾。传空串可移出，省略则保留 |
| decision | 可选布尔值。为真时标记为关键决策，自动分段时单独显示 |
| status | active 进行中、todo 待办、done 已完成、paused 已暂停、blocked 受阻、review 待核实、answered 已回答。默认 review |
| quote / summary / next | 可选字符串，依次表示原话、进展和下一步。空串清除已有字段 |
| thread / turn / answer | 可选的会话 ID、轮次 ID 和完整回答。这些字段可用于回查原文，导入本身不会发起续聊 |
| url | 可选的 HTTP 或 HTTPS 链接。由用户点击后打开 |
| parents | 新节点的上游列表。同来源用 ID 字符串，跨来源用含 agent、id 的对象。父节点应已存在或随同一批导入。已有节点重复导入时保留手动连线 |

[两个来源协作的样例](examples/incoming.jsonl)展示跨智能体连接。导入按批次提交，格式错误或父节点缺失时整批回滚。同一字段以后写入的值为准。智能体报告的状态由数据提供者负责，程序不替用户验收。

**通用对话**见 [messages 样例](examples/chat.json)。支持 project、agent、thread 以及包含 user 和 assistant 文本的 messages 数组。每轮以用户消息为起点，按顺序连接，默认待核实。重复导入请使用相同的 thread 和只在末尾追加的完整消息列表。聊天模板不自动推断主线、完成度或读取本机的其他聊天。

### 注册适配器

下面的例子只写内存库。要和桌面端共享数据，使用同一路径的 `Store`。

```python
from attention import Store, register, read_records

def adapt(job):
    yield dict(project="报告", agent="Analyst", id=str(job["key"]),
               title=job["name"], status="review")

register("my_agent", adapt)
store = Store(":memory:")
try:
    store.ingest(read_records('{"key": 7, "name": "核查引用"}', "my_agent"))
    assert store.export("报告")[0]["title"] == "核查引用"
finally:
    store.close()
```

自定义适配器在调用它的进程中注册。智能体也可以直接调用 `Store.ingest([节点字典])`。如需常驻服务、消息总线或特定智能体的钩子，建议放在独立进程中，只向存储层提交规范节点。程序不会运行导入文件中的代码或自动关联第三方账号。

### 跟踪另一种本机日志

仅导入一次时用上面的 `register`。需要持续跟踪按行追加的 JSONL 时，宿主可在启动界面和同步线程前调用 [register_log](attention/native.py)。每次启动都需要注册，程序不会从日志加载代码。

```python
from pathlib import Path
from attention.native import LogReader, Turn, register_log

def identify(header):
    if header.get("format") == "sample" and "chat" in header:
        return header["chat"], ""

def decode(events):
    for event in events:
        if event.get("type") == "completed":
            yield Turn(str(event["id"]), event["question"], event["reply"])

register_log("Sample", LogReader(
    lambda: Path.home() / "sample" / "sessions", "*.jsonl", identify, decode
))
```

第一行是会话头，识别成功返回会话编号和工作目录，其他格式返回 `None`。零个或多个读取器匹配时拒绝接入。解码器在每轮完成处立即产出 `Turn`，同步器据此保存读取位置。若末尾还有未回答的问题，生成器可用 `return True` 通知界面。注册只影响本进程的「接入对话」列表和读取方式，仍由用户选择跟踪的会话。

### 命令行

下列 PowerShell 命令在桌面版根目录运行。示例用系统临时目录里的独立库，不会把演示节点导入日常看板。

```powershell
$db = Join-Path $env:TEMP ("attention-" + [guid]::NewGuid().ToString() + ".sqlite3")
python start.py --db $db ingest --format turns examples/turns.jsonl
python start.py --db $db ingest examples/incoming.jsonl
python start.py --db $db ingest --format messages examples/chat.json
python start.py --db $db list
python start.py --db $db export "协作示例"
```

<details>
<summary>按需接入本机日志或改变发现设置</summary>

以下命令会操作实际数据。把项目名、路径和 ID 换成目标值，按需单独运行。可在 `start.py` 后、子命令之前加 `--db` 指定库。`watch` 要求项目已存在，省略 `--today` 表示从当前时间开始。`--current` 需要环境中的 `CODEX_THREAD_ID` 能匹配唯一文件。

```powershell
python start.py follow "研究" --file "D:\会话目录\session.v4.jsonl.zstd"
# 在能读取 CODEX_THREAD_ID 的 Codex 工作环境中
python start.py follow "研究" --current
# 对已有项目开启自动发现，省略 --today 则从现在开始
python start.py watch "研究" "D:\研究" --today
python start.py sync
python start.py unwatch "研究"
python start.py unfollow "研究" "DeepSeek Harness" "session-对应的标识"
```

</details>

## 验证与打包

- 日常开发先运行[任务对应的测试](#按任务找代码)。例如修改分段时，使用 `.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_phases.py`。
- 测试发现与跟踪时，分别用临时目录设置 `CODEX_HOME` 和 `DSH_HOME`。单独切换 `ATTENTION_DB` 只隔离看板，日志目录仍由原环境决定。
- 从源码包解压后，首次启动会由 [start.py](start.py) 创建 `.venv` 并安装 [锁定版本](requirements.txt)。使用已有环境时可以直接运行以下检查。

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -q
Remove-Item Env:QT_QPA_PLATFORM
python package.py
```

[打包脚本](package.py) 只收录清单中的文件。`dist/Attention-source.zip` 包含桌面源码、两份文档、示例和测试。`dist/Attention-core.zip` 包含可分别使用的轮次索引和交接模块、轮次样例及本指南的核心用法。两个包都排除本地数据库、虚拟环境和用户笔记。
