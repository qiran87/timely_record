# Timely Record PC 本地版 MVP 产品需求文档

版本：v1.3（2026-11-09）  
状态：产品与架构决策稿；基础纵切可开始，公开发布有明确门禁  
目标平台：Windows x64、macOS x64 与 arm64；Linux 留待后续  
范围：用户在自己的电脑选择已有音频文件，导入后在本机完成转写、说话人分析和可核查纪要；本期不在应用内录音

## 0. 决策摘要与权威边界

**本期优先交付 PC 本地处理。**普通用户通过桌面界面选择一份**已经录好的本地音频文件**并管理模型和任务；一次任务在本机生成逐段转写、连续发言稿及会议纪要，能点击转写段定位本地音频。无需账号、官方云端、手机 App 或用户自行安装 Python、FFmpeg、模型运行器。PC MVP 不采集麦克风音频、不提供应用内录音，也不提供实时转写或实时翻译。

1. 桌面壳首选 **Electron + 本地 Web UI + 主进程任务/下载管理 + SQLite**。首发安装包包含 Electron、同平台的完整推理运行单元、FFmpeg/FFprobe、llama.cpp、必要原生库和许可证文本；模型权重由用户在应用内下载。Windows 使用每用户安装器，macOS 使用签名、公证的 DMG。可移植 ZIP 是后续选项。
2. timely_record 继续拥有推理 CLI、桌面推理子单元与产物协议。**开发联调直接调用项目虚拟环境中的源码入口；发行构建先产出及时验证 timely_record 的自包含运行单元，再由 timely_record_apps 将它纳入安装包。**两种模式使用同一请求/事件/产物契约，不需要日常联调反复打包，也不让桌面壳复制算法。
3. 只呈现**一套经发布验证的官方模型包**。用户不可选择模型、配置 ID 或来源，只可下载、更新、删除整套包；组件及来源可读。每次处理离线进行，目录中模型齐全且已校验才允许启动。
4. 模型清单是带签名、版本化的小文件，可通过官方 GitHub Release 分发；公开权重优先从已核准的上游固定提交下载。**本期唯一目标模型组合为 Silero VAD + SenseVoice INT8 + Qwen3 ForcedAligner 0.6B + NVIDIA Nemotron-3-Diarization Q8_0 + Qwen3-4B Q4 总结。**用户无须注册第三方账号；发布前仍需逐文件核对许可、匿名下载和目标平台运行。
5. **当前目标组合尚不能宣布可商用发布。**Nemotron 适配器尚未接入，质量、跨平台运行和完整权利链仍需验证。若它未通过本期门槛，停止该模型包的公开发布并重新做产品决策；不自动切回旧 speaker 路线。旧核心配置只保留独立 CLI 和历史结果兼容，不进入 PC MVP 模型包、应用 UI 或本期评测矩阵。

本 PRD 对 PC MVP 的产品范围和界面契约优先于旧[命令行 Demo PRD](offline_recording_to_minutes_prd_and_technical_selection.md)中“Android 先行”的阶段顺序。旧 PRD 中的录音输入边界、三文件契约、证据引用和历史 run 兼容规则继续有效；若本文件明确改变某个参数，以本文件为 PC 产品目标，实际 CLI 迁移应留版本记录。[跨平台后台处理可行性文档](../docs/local_offline_background_processing_feasibility_20261108.md) §7 的统一任务流程仍作为架构原则；本 PRD §3.2.1 将其中的平台任务适配器具体化为 PC 本地工作进程和持久任务队列。未来手机—电脑协作及云端设想仍由各专题文档描述，不属于本期交付。

## 1. 问题、用户与范围

### 1.1 问题

处理敏感会议录音的用户需要可检查的转写与纪要，又不愿把音频交给第三方云推理。现有 Demo 要用户准备多个 Python 环境、运行器和模型目录，还须理解配置 ID 与命令行；它不能直接成为 Windows/macOS 的普通用户软件。录音较长时，用户还需要可恢复的任务、可见进度及从纪要回听证据的路径。

### 1.2 首批用户与工作

| 用户 | 典型场景 | 完成标志 |
|---|---|---|
| 隐私敏感的个人/小团队成员 | 在自己的电脑整理已有中文会议录音，不允许官方云存放内容 | 离线生成三份可读结果，能回听引用，数据可自行删除 |
| 中英混说或英文会议使用者 | 一份录音含两种语言或英语发言 | 原文转写保留语言，纪要标为待核对，不伪造说话人/负责人 |
| 安装与维护者（通常同一用户） | 首次安装、缺模型、更新、磁盘不足或断网 | 在界面完成下载/恢复/清理，无终端步骤 |
| 研发与评测者 | 复跑固定音频、比较模型和检查回归 | 继续用独立 CLI、run manifest 与评测入口；GUI 选择不污染核心评测 |

优先用户故事：

- 作为第一次使用的会议参与者，我希望在应用中看到缺少哪些本地模型并直接下载，以便无需配置开发环境就能处理录音。
- 作为关心隐私与磁盘占用的用户，我希望逐个看见模型的用途、大小、下载状态和本机路径，以便确认录音处理所需的模型确实部署在自己的电脑上，并知道哪些操作会联网。
- 作为磁盘空间有限的用户，我希望下载前知道模型将占用哪个磁盘、还需多少空间，并能选择另一处本机存储位置，以便不用手工移动文件或安装开发工具。
- 作为录音整理者，我希望导入一份录音后离开窗口仍能看到任务进度，并在中断后继续，以便较长的处理不会丢失。
- 作为纪要复核者，我希望从纪要引用跳到带时间和匿名说话人的原话并播放音频，以便确认决定和待办是否有依据。
- 作为隐私敏感用户，我希望断网处理、查看和导出结果，并能清楚地删除受管数据，以便控制录音的保存范围。

本期默认承诺是**应用不上传录音、转写、纪要或可识别的任务元数据**：推理、播放、结果阅读及任务管理只访问本机文件，不启用默认遥测。应用启动只做本机模型预检，不联网；进入 `/models` 才可自动检查小型签名版本清单，页面标明检查状态；只有用户点击“下载模型”“更新模型”“继续下载/修复模型”才请求模型文件。清单与模型请求不得附带音频、结果、文件路径或任务标题。用户主动导出到系统选择的目录可能被该目录所属的同步软件或网络共享再传输，选择前须显示目标绝对路径及“此目录可能由其他软件同步”的提示；本应用不替用户判定该目录永远离线。安装包下载本身不计入应用运行时联网。

### 1.3 本期目标和非目标

| 目标 | 可观察结果 |
|---|---|
| 零开发环境安装 | 三种目标架构的干净机器可安装、启动、下载模型并完成代表性音频；不要求 Python、Node、JRE、conda、Homebrew 或编译器 |
| 完成第一份已有录音 | 用户从首页进入模型准备、选择已有文件、导入本机受管副本、等待处理、阅读三份结果的路径全在 UI 内完成 |
| 保持离线与可追溯 | 断网后模型就绪的任务仍能完成；纪要事实和转写段能定位音频时间；结果明确需人工复核 |
| 长任务可恢复 | 关闭窗口、应用重启、任务失败后的状态可读；同版本同模型可续跑已提交阶段，不出现双重运行或假完成 |
| 可控存储 | 用户逐个看见模型用途、预计下载量、实际磁盘占用、下载进度与本机路径；下载前能预检目标卷空间并选择模型存储位置；删除任务/模型时知道删除范围，不误删外部导出文件或在用模型 |

本期不做：应用内录音或麦克风权限、实时转写/字幕/翻译、整份转写稿翻译、手机本地推理、手机上传 PC、Logto/支付/云同步、多人协作、逐字人工编辑、模型选择和插件市场、Linux 正式支持、自动无提示下载模型、静默软件自动升级。已有的中英双语**纪要**是音频处理完成后的摘要输出；逐段转写保留原语言，不提供实时翻译模式。排除这些项目是为了先验证 PC 的完整离线结果和发布可靠性。

## 2. 现有核心审计与升级清单

截至 2026-11-09，本地代码/产物审计依据为 [README](../README.md)、[核心入口](../src/timely_record.py)、[模型配置](../config/models.lock.json)、[评测现状](../docs/evaluation_protocol.md)和 217.003 秒录音的 [PC 指标](../runs/289d8df9947b/desktop/host/20261107T203738-d2c4a89c/metrics.json)。目录内有模型、依赖及端到端 run；它们证明本机开发环境存在，不代表可重定位或 Windows 可运行。

| 能力 | 当前证据 | PC MVP 所需工作 |
|---|---|---|
| 本地完整处理 | CLI 从音频探测、VAD、ASR、对齐、说话人、总结到三文件导出已在 Intel Mac 上跑通；完成态有 manifest 和哈希 | 保留相同阶段契约，新增产品级任务接口与跨平台冻结包；不要重新实现推理 |
| 输入与结果 | 单音轨、最多 60 分钟/2 GiB；三份 Markdown 及内部 transcript.json、minutes.json 已有 | GUI 从 JSON 渲染段与纪要；核心还须把现有连续发言分组规则输出为 `readable_blocks.v1.json` 供 UI 消费，三份 Markdown 仍由核心原子导出；添加本地音频播放、跳转与缺源降级 |
| 进度与中断 | 每阶段写 manifest、完成后向 stderr 报阶段；--resume 检查输入/资产/代码哈希 | 增加带版本的 JSONL 进度和机器可读预检/错误；受控取消；崩溃/重启协调；旧 run 只读兼容 |
| 模型与依赖 | ROOT 固定在源码目录；缺文件时 preflight 报错；每次计算资产 SHA256；默认 desktop-qwen-v1 在本机被禁用 | 模型、工作目录、运行器路径可注入；默认产品包只能映射到已验收的配置；安装、下载、预检分别有结构化状态 |
| 平台 | capabilities.json 的 host 实指 macOS x86_64 开发机；源码直接导入 POSIX resource，Shell 入口与 deps_store 路径按 Unix 组织 | 移除 Windows 不兼容导入，按 OS/架构定位 FFmpeg/子进程/库；Windows 原生构建与干净机测试；macOS arm64 另测 |
| 质量 | 一份中文录音无人工真值；旧 speaker 路线曾在该样本出现人数过分裂；当前 Nemotron 尚未接入核心，未有本项目真值结果 | 优先完成 Nemotron 适配及中文/英文/混说、多人与重叠语音质量验证；对未知说话人和近似时间戳明确展示；未过门槛则不发布 |
| 发布 | .venv-demo 约 179 MB、deps_store/desktop-python 约 2.9 GB（开发目录体积，不等于冻结包大小），C++ 构建产物和本机绝对路径并存 | 从每个平台的锁定运行环境构建 core、ForcedAligner 所需 desktop-inference 和 Nemotron 原生运行器，整合原生库、FFmpeg、llama.cpp；禁止依赖开发机文件，不把历史 speaker 依赖带入本期包 |

**核心保留条款：**现有 run_demo.sh、setup.sh、evaluate.sh 和显式 .venv-demo/bin/python 路径仍用于研发；新 CLI 参数可增不破坏旧参数，历史 v1 双文件/v2 三文件 run 依既有版本只读。桌面端新任务使用新产品契约版本，不覆盖旧目录。Windows 发布不依赖 Bash；桌面壳直接执行冻结 worker。

本期目标配置 ID 为 `desktop-sensevoice-aligned-nemotron3-qwen4-v1`：SenseVoice ASR、Qwen3 ForcedAligner、Nemotron-3 Q8 说话人识别、Qwen3-4B 总结，另有 Silero VAD。该配置目前只是[内部实验台账](../config/pc_mvp_model_experiments.v1.json)中的计划项，Nemotron 适配器尚未实现，不能以此 ID 运行现有 CLI。`models.lock.json` 中已有的其他桌面配置继续支持独立测试和历史 run 读回，但不属于本期 PC MVP 组合、公开模型清单或质量验收。Qwen3-ASR-1.7B 仍不作为本机默认值。目标模型更新须使用新 config_id/包版本，重算体积并重过权利、质量与跨平台门槛；不同机器不可暗中使用不同组合。

## 3. 技术方案与选型

### 3.1 方案比较与决策

| 方案 | 安装依赖与包 | 与 Python 推理集成 | MVP 判断 |
|---|---|---|---|
| Electron + Node 主进程 | 自带 Chromium/Node，包较大；可按平台打包，用户无需另装 WebView/JRE | 直接监督冻结 CLI；UI 与任务逻辑可在一套 JS/TS 项目中交付 | **选择**：以安装可靠性和小团队交付速度优先；模型本身约数 GB，壳体大小不是主要流量 |
| Tauri + Rust | 壳体可较小；Windows 依赖 WebView2，离线安装器可嵌入约 127 MB；Rust 与 Python 双运行栈 | 可调用 sidecar，但仍须做同样的冻结和原生库测试 | 后续可再评估；本期额外 Rust 工程与 WebView 安装门槛没有确定收益 |
| Go/Wails 或 Go 后台 + Web UI | Go 可做任务服务；桌面 WebView 或本地浏览器仍要解决；若再加 Electron 便成第三套构建链 | 仍需 Python 推理包 | 本期不引入单独常驻 Go 服务 |
| Java/JAR | 需要捆绑 JRE，仍需 Python/原生推理侧车 | 无法消除主要跨平台难点 | 不选择 |

Electron 推荐 Forge 生成平台发行物；Electron 官方说明其打包包含应用运行时，[打包文档](https://www.electronjs.org/docs/latest/tutorial/tutorial-packaging)也提醒签名。Tauri WebView2 的离线体积与策略见[官方 Windows 安装说明](https://v2.tauri.app/distribute/windows-installer/)。以上比较是本项目约束下的架构推论，最终包大小由真实构建报告给出。

仓库/发布所有权按现有[跨端架构建议](../docs/git_repository_and_cross_platform_code_architecture_20261108.md)划分：timely_record 维护核心 CLI、模型适配器、产物 schema 和独立评测；后续 timely_record_apps 维护 PC UI、任务/模型管理、安装器及真实 UI 验收。应用发行清单固定核心版本/哈希、接口版本、平台、模型包版本范围和所有原生二进制哈希。仓库尚未建立时可先在当前工作区实施 S0/S1，不把对外发布状态系于空仓库的创建。

### 3.2 进程与数据边界

~~~text
本地 UI（打包静态资源、无远端页面）
  ↕ 受限 IPC、只读 ViewModel 与明确命令
Electron 主进程：模型清单验证/下载 + SQLite 任务队列 + 子进程监管 + 本地文件读取
  ↕ 固定 argv / JSONL 事件，不经 shell，不开放监听端口
timely_record 冻结 CLI：音频处理与三份文件的唯一生成者
  ↕ 只读模型版本目录；可写任务专用 run/output 目录
应用数据根：jobs/、runs/、outputs/、app.sqlite、logs/
独立模型根（默认在应用数据根的 models/，可选其他本机卷）：<pack_id>/<pack_version>/
~~~

用户在 `/tasks/new` 通过系统文件选择器或单文件拖入，选择**已有录音文件**。选择后先只读探测并预览，不产生任务；点击“导入并创建任务”后，主进程创建 `importing` 记录，把源文件复制到任务私有临时路径，记录 SHA256、大小与原路径，重新探测副本并在校验后原子提交受管文件，才进入 `queued` 或 `waiting_for_models`。原路径只用于显示“来源”和导入失败时的重试，处理始终读受管副本；关闭窗口时导入仍由应用主进程继续。本期固定 `max_active_runs=1`：单机同时最多一个推理任务运行，任务内部的输入、VAD、ASR、对齐、说话人和纪要阶段按既定依赖串行；各阶段可使用受控的少量 CPU 线程，可有多个排队任务。此值由发行版调度策略持有，不作为用户可调设置。同一时刻最多一个模型文件传输、一个推理 worker；下载可与**引用旧安装版本**的推理并行，但不能对 worker 正在读取的版本做修复、删除或迁移。候选新版本完整预检后只切换未来任务默认版本，不改已排队任务。主进程只有一个任务状态写者，SQLite 使用事务；worker 的 manifest 是阶段产物权威，二者通过 job_id/run_id 映射与启动时对账。

本期“后台处理”指**应用进程仍在运行时可关闭窗口，任务继续**。关闭有活动任务或下载的窗口时保留主进程、任务/下载并提供托盘/菜单栏入口；用户明确退出时按 §6.2.5 显示确认、暂停下载并停下工作进程，系统关机或强杀后则在重开时对账并显示可恢复状态。不承诺关机后继续。禁止用隐藏系统服务或开机常驻来实现 MVP。

### 3.2.1 PC 本期的统一任务流程

本期沿用[后台处理可行性文档 §7](../docs/local_offline_background_processing_feasibility_20261108.md)的主线：**用户发起 → 持久任务与输入快照 → 平台执行适配 → 本地推理 → 分阶段检查点 → 原子结果 → 界面读回**。其跨平台抽象是任务状态与结果契约；在 PC 上，“平台任务适配器”就是 Electron 主进程持有的 SQLite 队列、单任务租约、`EngineResolver` 和受监督的本地子进程。Android 前台服务、iOS Continued Processing、HarmonyOS 长时任务是将来各自验证的适配实现，**不进入本期 PC 安装包，也不构成 PC 任务运行的依赖**。

```mermaid
flowchart TD
    U["用户选择已有音频文件；无应用内录音"] --> P["核心只读探测；页面预览格式、时长、空间"]
    P -- "拒绝" --> U
    P -- "用户点击导入并创建任务" --> I["SQLite 创建 importing；复制本机副本、哈希、复探测"]
    I -- "复制失败" --> F["import_failed；详情页重试或删除"]
    I -- "用户取消" --> FC["cancelled；保留记录，重新建任务或删除"]
    I --> J["原子提交输入快照；持久化 job_id 与状态"]
    J --> M{"核心 preflight：模型与运行器 ready？"}
    M -- "否" --> W["waiting_for_models；模型页下载或修复"]
    W --> M
    M -- "是" --> Q["queued；主进程取得单任务租约"]
    Q --> R["EngineResolver 选源码或发行运行单元"]
    R --> E["timely_record 本地 CLI 与推理子单元"]
    E --> K["阶段检查点与 run_manifest；JSONL 进度事件"]
    K --> D["主进程对账并更新 SQLite 状态"]
    E --> O["核心原子提交三份 Markdown 与 JSON、哈希"]
    O --> V["主进程核验 manifest 和三文件后提交完成态"]
    D --> UI["打开的界面读取或订阅任务状态"]
    V --> UI
    D --> T["托盘/菜单栏显示当前任务状态"]
    V --> T
    E -- "退出、强杀或异常" --> X["重启后按租约与 manifest 对账"]
    X --> C{"输入、core、配置、模型哈希可续跑？"}
    C -- "是；用户点击继续" --> Q
    C -- "否" --> N["保留原 run；用当前版本新建任务"]
```

此图中的**任务权威**为 SQLite 中的 job 状态、revision 与租约；**阶段和文件事实权威**为核心 manifest、检查点及已校验产物。可行性文档里的 `paused` 是跨平台概念，本期 PC 状态机在 §5 将它细分为 `interrupted`（执行意外停止）、`blocked`（前置条件不满足）及 `failed`（执行报错），分别给出继续、修复或重试动作；`ready` 是模型预检结果，不是单独的任务状态。JSONL 事件驱动界面显示，但事件丢失、窗口关闭或进度订阅断开时，主进程须从持久文件对账；不能把一次事件、百分比或退出码当成完成。工作进程由主进程按固定命令启动，UI 不直接运行 Python 或维护任务生命期；模型页的联网下载是用户主动操作，正式推理过程离线。

界面打开时立即读取当前持久状态，优先订阅主进程事件，可用约 5 秒轮询作前台降级；窗口关闭后不依赖界面定时器，保留的应用主进程继续监督 worker。用户**明确退出应用**且确认后，主进程暂停下载、请求 worker 在安全点停止并结束进程树，持久记录中断；系统睡眠期间计算可能暂停，唤醒后按实际进程和 manifest 对账，不能仅凭进度时间戳推断失败；强杀、关机或断电可能没有退出回调，重新启动时按租约、进程存在性、输入与模型哈希恢复为 `interrupted` 或校验已提交结果。可续跑时用户在任务详情点击“继续处理”；不兼容时保留原 run，给“用当前版本重新建任务”。不承诺系统睡眠、用户退出或关机后仍持续计算。

**完成判据：**核心提交三份 Markdown、对应 JSON（含 `readable_blocks.v1.json`）与 manifest，主进程校验输出哈希、来源段覆盖后在 SQLite 提交 `completed`（或明确的无语音/带警告终态）；重开 `/tasks/:job_id/result` 仍能读到同一组结果。若文件已提交而数据库尚未更新，重启时先校验后补提交；若数据库显示完成而产物损坏，进入 `repair_required`，不得展示可信的已完成结果。这个闭环与 §5 状态机、§6 页面、§9 C1/C4/C8 和 §10 验收使用同一判据。

### 3.3 核心与桌面壳的版本化接口

| 接口 | 生产者 → 消费者 | 必要字段与语义 |
|---|---|---|
| preflight.v1 | 核心 → 主进程 | `schema_version=preflight.v1`、core_version、protocol_major、platform/arch、config_id、pack_id/version、asset_binding_sha256、asset_manifest_sha256、required_asset_ids、逐项状态/reason_code、runner_probe、ready；模型或运行器缺失返回 ready=false 的有效 JSON，只有协议/参数本身无效才报命令失败 |
| probe_input.v1 | 核心 → 主进程 | `schema_version=probe_input.v1`、size_bytes、duration_ms、stream_count、codec、canonical_format、accepted、reason_code、estimated_work_bytes；主进程保留用于读取的真实 input_path，渲染层可获只读展示路径但不能回传它作为授权读取路径；只读、无需模型，不创建 job/run，不声称已完整解码；选择时预览一次，复制后复探测 |
| run.request.v1 | 主进程 → 核心 | `schema_version=run.request.v1`、job_id、run_id、attempt_id、input_path、model_root、model_installation_id、pack_id/version、asset_manifest_sha256、asset_binding_sha256、work_root、output_dir、config_id、summary_lang、meeting_date/timezone 可选、resume_run_id 可选；`model_root` 专指该安装版本目录，路径由主进程规范化并与安装记录核对 |
| run.event.v1 JSONL | 核心 → 主进程 | 每行 `schema_version=run.event.v1`、job_id、run_id、attempt_id、seq、time、stage、state、manifest_revision，进度事件才有成对的 unit_done/unit_total；同一 attempt 的 seq 从 1 递增，以 `(run_id,attempt_id,seq)` 去重，缺口或重启按 manifest 对账 |
| run_manifest.v2 | 核心 → 主进程 | 产品新 run 的 `schema_version=2.0`、`output_contract_version=2`、job_id/run_id/最后 attempt_id、输入/模型/配置/engine/代码哈希、`output_dir`、manifest_revision、各阶段状态、三文件与内部 `readable_blocks.v1.json` 哈希及可恢复/取消原因；二者版本号含义不同，旧 CLI 的 manifest `schema_version=1.0` 只读兼容 |
| transcript.v1 / minutes.v1 | 核心 → 主进程 → UI | 原有 seg_id、起止毫秒、speaker_status/text、claim_id/segment_ids 等；UI 只作格式与定位，不猜人名或事实 |
| readable_blocks.v1 | 核心 → 主进程 → UI | 内部 `readable_blocks.v1.json` 为 `blocks[{block_id,start_ms,end_ms,speaker_status,speaker_ids,source_seg_ids,text,flags}]`；由与 `meeting_readable_transcript.md` 同一确定性分组函数生成，每个转写 `seg_id` 恰出现一次，顺序与 Markdown 一致；只作为内部 UI 投影，不新增第四份用户交付文件 |

CLI 人类可读输出保持原用法；**产品入口固定为以下 argv 合同，不接受各团队自行替换为同义子命令**：`[core, "--protocol-version"]` 输出单个版本 JSON；`[core, "--json-preflight", "--runtime-manifest", manifest_path]` 输出单个 `preflight.v1` JSON；`[core, "--probe-input-json", "--input", input_path, "--runtime-manifest", manifest_path]` 输出单个 `probe_input.v1` JSON，且不得触发模型预检；`[core, "--request-file", request_path, "--runtime-manifest", manifest_path, "--events-jsonl"]` 执行或恢复任务并只在 stdout 输出 `run.event.v1` JSONL。`request_path` 是主进程在任务私有目录原子写入的 UTF-8 JSON 文件；核心按 schema、路径、job_id/run_id 与运行清单验明后执行。参数和路径作为独立 argv 元素传递，禁止拼 shell 字符串。单对象命令返回码 0 表示得到合法 JSON，即使 `ready=false` 或 `accepted=false`；参数/协议错误返回 2。运行命令返回码 0 只表示核心已提交成功 manifest，已知运行失败返回 2，意外崩溃返回非零，受控取消返回 130，因明确退出应用而安全中断返回 75；主进程仍须核验 manifest、哈希与 SQLite 才能写完成态。stdout 禁混入人类可读日志，stderr 只用于去内容化诊断。

每次 spawn 由主进程生成新的 `attempt_id`，重试/恢复沿用 job_id 和 run_id，但不能复用旧 attempt_id；事件状态限定为 `started/progress/completed/warning/failed/cancelled/suspended`，stage 限于当前配置的已登记阶段。`manifest_revision` 跨 attempt 单调递增，序号缺口、非法 JSON 行、缺失必填字段、未知 schema_version 或事件与 manifest 不一致时主进程先停止呈现百分比并重读 manifest，不凭单个事件或退出码推断完成。进度有总量时须满足 `0 ≤ unit_done ≤ unit_total` 且 total>0；无真实总量时两个字段都省略。继续运行必须锁定原输入、engine/core、config、模型安装 ID、asset manifest、文件哈希和 asset_binding；不兼容则保留旧 run，UI 提供“用当前版本重新建任务”。正式 worker 显式设置离线标志并禁用自动更新/遥测入口；S5 用网络观测验证。

取消使用任务私有目录中的原子 `cancel.request.v1.json{schema_version,job_id,run_id,command_id,requested_at}`：主进程先在 SQLite 写 `cancel_requested`，再写取消文件；核心在阶段及长循环安全点检查，清理子进程并写取消 manifest/事件。若 30 秒内未退出，主进程结束**该任务的整个进程树**，重启按 SQLite 取消请求和已提交文件对账为 `cancelled`，不能把已确认的取消误判为 `interrupted`。**明确退出应用**另写原子 `suspend.request.v1.json{schema_version,job_id,run_id,requested_at,reason:"app_exit"}`，核心在安全点提交当前可复用检查点、记录 suspended manifest/事件并返回 75，主进程标 `interrupted`；30 秒超时仍须结束进程树并在下次启动按检查点对账，绝不写 cancelled。若完整结果 manifest 已在取消/中断请求持久化之前提交，完成态优先；之后才提交的未完成结果不得伪装完成。`run.request`、取消/中断文件和 runtime manifest 都由主进程创建；渲染层只发 job_id/command_id/预期 revision，不能提交任意本机命令或路径。

### 3.3.1 产品协议与 IPC 的最小可编码形状

产品新任务的 `run.request.v1.json` 采用下列字段与类型；时间采用 UTC ISO 8601，路径均由主进程生成/规范化的本机绝对路径，SHA 为小写 64 位十六进制。`resume_run_id=null` 是首跑；继续时必须等于 `run_id`。`pack_version` 是独立字符串字段，不能把 `pack_id/version` 当单个自由文本解析。下例中的 UUID/路径/哈希是**字段形状示意**，不是真实可运行资产：

```json
{
  "schema_version": "run.request.v1",
  "job_id": "<uuid>", "run_id": "<uuid>", "attempt_id": "<uuid>",
  "input_path": "<managed-absolute-path>",
  "model_root": "<installed-root>/<pack-id>/<pack-version>",
  "model_installation_id": "<uuid>",
  "pack_id": "pc-offline", "pack_version": "<approved-version>",
  "asset_manifest_sha256": "<64-hex>", "asset_binding_sha256": "<64-hex>",
  "work_root": "<data-root>/runs/<job-id>/<run-id>",
  "output_dir": "<data-root>/outputs/<job-id>/<run-id>",
  "config_id": "desktop-sensevoice-aligned-nemotron3-qwen4-v1",
  "summary_lang": "bilingual", "meeting_date": null, "timezone": null,
  "resume_run_id": null
}
```

`runtime_manifest.v1` 的 command 字段全部是非空 argv 字符串数组，路径相对 engine 根时由主进程**先**展开为绝对路径；禁止 core 再查 `PATH`、源码 `ROOT` 或用户输入的命令名。字段 `asset_manifest_path` 指向本机已核对的 `asset_manifest.v1.json`，其 SHA 与 run.request、安装记录相同；`model_root` 必须是该安装版本目录。source 模式的 `engine_manifest_sha256` 是开发脚本合成描述的哈希，release 模式是随包不可变 engine_manifest 的哈希；`mode=source|release` 由 EngineResolver 决定，运行请求不能覆盖。`--protocol-version` 返回 `schema_version=engine_protocol.v1,protocol_major=1,core_version`；协议主版本或已知 schema 不匹配时主进程阻断调度并展示 `ENGINE_INCOMPATIBLE`。新增可选字段可由旧读取器忽略；必填、路径或状态语义变化必须升主版本并先更新双模式契约测试。

| 预加载层暴露的 IPC | 输入身份与主进程动作 | 返回/拒绝 |
|---|---|---|
| `tasks.list/get`、`models.get`、`settings.get` | 只读分页/指定 ID；主进程从 SQLite/经验证文件投影 ViewModel | `{ok:true,revision,data}`；找不到返回 `TASK_NOT_FOUND`，不能将数据库错误投影为空列表 |
| `tasks.selectInput/probeSelection/create` | 文件选择器由主进程打开；拖入文件由受限 preload 取得 OS 提供的路径并交主进程规范化/校验，返回会话绑定 `selection_id`；create 只接受 selection_id、标题、日期、command_id | 无 OS 路径证明/会话过期则拒绝；不允许渲染层传任意文本路径给 probe/create |
| `results.getPage/getMinutes/getPlayback` | 只接受 job_id、经主进程签发的受限 cursor/页大小（每页最多 200 段或发言块）及预期 manifest_revision；主进程核对完成态、目录与哈希；播放返回只绑定该 job 已验证音频的本地协议地址，不接受 renderer 提供的绝对路径 | 大结果分批投影，页切换或任务切换取消旧请求；音频使用可取消 Range 流，停止/切页关闭文件句柄；损坏返回 RESULT_CORRUPT，不以空数组掩盖 |
| `tasks.cancel/retry/delete/openOriginal/export` | 修改状态的动作接受 job_id、command_id、expected_revision；导出目标由主进程目录选择器取得；`openOriginal` 只接受 job_id 并只读验证文件 | 状态不允许则返回 `INVALID_STATE`；重复 command_id 返回原结果，版本冲突返回 `CONFLICT` 与当前 revision |
| `models.checkCatalog/selectRoot/download/pause/resume/repair/delete` | 模型根由主进程目录选择器取得；动作绑定已验签包版本、安装/下载 ID、command_id 和预期 revision | 权限、路径、清单或空间不满足时返回稳定 reason_code，不暴露任意 URL/文件写入口 |
| `settings.checkEngine/exportDiagnostics`、`events.subscribe` | 安装检查和白名单诊断由主进程执行；事件订阅只传 job/model ID 与 revision | 订阅断开后先读快照再订阅，事件只通知变化，不作为 durable 成功证据 |

IPC 所有响应含 `ok`、`revision` 与 `data` 或 `{code,message,details}`；`message` 用于当前语言的可读文案，客户端逻辑只依据稳定 `code`。主进程在 IPC、CLI、磁盘路径和 SQLite 写入四处复验权限与状态，不能因为按钮禁用就省略检查。没有本地 HTTP 监听端口或渲染层直接 SQLite/文件系统访问；source/release 复用同一 IPC、JSON schema 和状态转换。

### 3.4 开发联调：直接运行源码

**联调不以打包 timely_record 为前置条件。**timely_record_apps 目录目前存在但为空；实现时提供一条跨平台脚本命令（目标接口：npm run dev:local-core -- --core-root ../timely_record）。该脚本启动 Electron 的开发 UI，并让主进程的 EngineResolver 进入显式 source 模式。这里是计划实现的命令，当前不能当作已可执行命令。EngineResolver 在 macOS/Linux 只接受 <core-root>/.venv-demo/bin/python，在 Windows 只接受 <core-root>/.venv-demo/Scripts/python.exe；工作目录固定为 core-root，入口固定为 src/timely_record.py，参数为 --request-file <绝对路径>。找不到该解释器即报 DEV_CORE_ENV_MISSING，不回退系统 Python、PATH 或 .venv-model-download。开发者可继续单独用 timely_record/run_demo.sh、evaluate.sh 和 .venv-demo/bin/python 验证核心。

本期核心仍需调用桌面推理子单元完成 Qwen3 ForcedAligner。开发模式由 core-root 的 deps_store/desktop-python/bin/python（Windows 为对应环境的 python.exe）执行 src/desktop_inference.py，并传入相同的模型、运行目录；Nemotron 适配器还须通过同一受控运行器清单解析经本机构建的 NeMo-Speech.cpp 可执行文件，不把源码目录约定泄漏给 Electron。macOS 当前仅有既有配置的运行环境，Nemotron 原生适配尚待完成；Windows/arm64 必须各自建立经锁定的本机环境，不能复制 Intel Mac 的 conda 目录。source 模式由开发脚本根据 §3.6 的资产绑定，在 `timely_record/.dev_model_pack/<pack_id>/<pack_version>/` 生成**只读本地视图**，把已下载的 `model_store/` 文件链接到与发行包相同的相对路径；只允许开发模式使用可越出视图的链接，发行模型包必须是真实文件且不得有此类链接。构建视图前核对完整文件闭包、大小与 SHA，缺 Nemotron 或其他必需文件即报 `DEV_MODEL_ASSET_MISSING`，不联网、不用旧 speaker 文件补位。源码运行的 `model_root` 也指向该版本目录，仍记录固定 config_id、绑定文件和模型哈希；这只证明联调，不能替代客户端匿名下载或干净机验收。开发 UI 的 SQLite/任务/模型试验数据固定在 `timely_record_apps/.local-dev-data/` 并忽略提交，不读写正式用户数据根。

主进程只通过 EngineResolver 调用 preflight/probe/run/cancel，不 import Python，不创建本地 HTTP 服务。主进程使用 Node child_process.spawn(command, argv, {shell:false, cwd:固定目录, env:受控变量})，进程启动前检查 core/desktop-worker 协议版本，运行时消费 stdout JSONL、stderr 日志与退出码。UI 到主进程的 IPC、SQLite 队列和渲染层在 source/release 模式完全相同；切换模式仅改变 EngineResolver 的可执行路径/子单元路径/资产根。联调验收需用同一真实音频分别走独立 CLI 和 UI→IPC→source core→子单元→manifest→刷新读回，并比对 config、模型哈希、三文件/JSON schema 与阶段事件；禁止给 source 模式单独的模拟成功分支。

两模式的 runtime manifest 使用同一个 schema（`runtime_manifest.v1`）：schema_version、mode、protocol_major、core_version、engine_manifest_sha256、config_lock_sha256、asset_binding_sha256、asset_manifest_path、asset_manifest_sha256、core_command、desktop_worker_command、speaker_runner_command、ffmpeg_path、ffprobe_path、llama_path、model_root、pack_id、pack_version、runtime_root。`model_root` 在此及 run.request 中均是**某个安装版本目录**，绝非所有模型的父目录；`installed_root` 仅是 SQLite 保存的模型存储父根。`speaker_runner_command` 在本期固定指向经校验的 Nemotron 原生运行器。source 模式由开发脚本根据本地锁定的 core/config/binding 生成合成 engine 描述并写入其 SHA，command 可为“指定 Python 路径 + 指定源码脚本路径”的 argv 数组；release 模式由主进程根据不可变 engine 描述及当前任务绑定的模型安装记录生成，command 是相对 engine 根的冻结可执行文件，`model_root` 由该安装记录的 `<installed_root>/<pack_id>/<version>` 计算为已验证绝对路径。core 只接受这份已验证的受控 manifest，解析后检查路径真实存在、协议主版本一致；source 的 model_root 只能是明确指定的开发模型目录，release 的 model_root 只能来自主进程已登记的本机模型安装记录，且须与 run.request.model_root 一致。不从用户请求中接受任意运行器命令。Electron 先调用 core 的 version/preflight 入口完成握手，再入队任务。Windows 路径按 Path/argv 数组传递，绝不拼成 shell 字符串。

### 3.5 发行构建：先核心，后桌面壳

发行链按 **同一目标 OS/CPU 架构**顺序执行：

1. timely_record 在锁定的 .venv-demo 中用该环境的 python -m PyInstaller 构建 one-folder 的 timely-record-core；在独立锁定的 desktop-python 环境中用其 python -m PyInstaller 构建 one-folder 的 timely-record-desktop-inference，覆盖本期 Qwen3 ForcedAligner 的实际 PyTorch/torchaudio 等依赖。另将经测试的 NeMo-Speech.cpp 原生运行器和动态库随 engine 发行物固定，不假设它已被 Python 冻结包收纳。FFmpeg/FFprobe、llama.cpp 和所需动态库按架构构建或取得可分发版本，不使用开发机 PATH。构建须按本期唯一配置裁剪并验证依赖闭包，不把旧 speaker 运行依赖当作必需品。每个构建的包体体积、依赖闭包、许可证和动态库解析有报告。PyInstaller 会携带解释器和依赖，但[不能跨平台交叉编译](https://pyinstaller.org/en/stable/)；不能只冻结 179 MB 的 .venv-demo 而漏掉桌面推理子单元的真实依赖。
2. 核心仓库组装 engine/<platform>-<arch>/<core_version>/，包含 core、desktop-inference、Nemotron 原生运行器、FFmpeg/ffprobe、llama.cpp、配置快照、`asset_binding.v1.json`、LICENSES、engine_manifest.json 和逐文件 SHA256。core 以 runtime manifest 定位这些内部运行单元，不再用源码 ROOT/deps_store 或系统 PATH。**权重不在 engine 内。**先在移出源码树的临时路径跑自检，再在对应干净机用测试人员离线放入的内部核验模型包完成 15 分钟端到端，并由核心仓库发布不可变 engine 归档及哈希。
3. timely_record_apps 的 engine.lock.json 固定 platform、arch、core_version、protocol_major、归档 SHA256、model_pack 兼容范围、asset_binding SHA256 和许可证清单哈希；构建脚本只接受匹配锁文件的已构建 engine 归档，核验后复制到 Electron 的 extraResources/engine（不放进 ASAR）。应用构建不运行 pip、mamba、hf 或 core 的源码安装脚本。Electron Forge 再打包本平台应用；macOS 对嵌套可执行文件及应用签名、公证，Windows 对应用/安装器签名并检查原生 DLL。每个平台的最终安装器单独做 C10。
4. 运行时 Electron 主进程只启动安装包 resources/engine 内的 timely-record-core；core 按自身 manifest 启动 timely-record-desktop-inference、Nemotron 原生运行器与 FFmpeg/llama。app 每次启动先校验 engine_manifest/version/protocol，缺件显示 ENGINE_MISSING/ENGINE_INCOMPATIBLE 并阻止新任务；不调用源码仓库，也不在线 pip 安装。老任务仅在其原 engine_manifest SHA、config/binding、asset manifest、模型文件及输入哈希均匹配时续跑；新安装器替换 engine 后的处理见 §10.2，不暗中改用新核心。

发行目录约定：resources/engine/engine_manifest.json；resources/engine/core/ 下为 one-folder core；resources/engine/desktop-inference/ 下为 one-folder 桌面推理子单元；resources/engine/tools/ 下为 Nemotron 原生运行器、FFmpeg/ffprobe/llama 及其原生库；resources/engine/LICENSES/ 下为许可文本。Electron 从 process.resourcesPath 定位 engine_manifest，读取并验证相对路径与哈希；不使用 cwd 推断安装位置。模型包位于当前模型根目录的 `<pack_id>/<pack_version>/`，默认模型根位于本机应用数据根的 `models/`，用户可在下载前选择另一处本机卷；**模型根不写入安装目录，且不要求与任务数据同卷**。用户录音与输出仍位于应用数据根下的 jobs/runs/outputs。Windows 的 .exe 与 .dll、macOS 的可执行文件和 .dylib 在各平台构建与签名，不共享二进制。

因此构建依赖方向是 **timely_record 源码 → 独立 engine 发行物 → timely_record_apps 安装器**，运行调用方向是 **Electron 主进程 → core CLI → ForcedAligner 子单元、Nemotron 原生运行器及其他工具**；模型目录是用户数据，不属于任一代码包。Electron 官方说明 [ASAR 内的二进制执行有限制](https://www.electronjs.org/docs/latest/tutorial/asar-archives)，所以采用 extraResources 中的真实文件路径。one-folder PyInstaller 是本期固定的首轮构建方案，不把其成功视为已证明：若 ForcedAligner 或平台动态库不能稳定冻结，S1 必须改用可重定位的嵌入式 Python 布局并重新做完整干净机门槛；Nemotron 原生运行器同样必须过干净机门槛。不得跳过任一实际运行单元或悄悄改用旧 speaker 配置。安装包实测大小在 S1 报告；若过大，只能作为后续单独评审的“签名 engine 资源包按需下载”方案，首发不偷换为运行时缺依赖。

### 3.6 核心配置、签名目录与实际模型文件的唯一映射

**S0 先交付 `asset_binding.v1.json`，再写下载器或 GUI 模型就绪判断。**该文件由 `timely_record` 随 engine/源码配置交付，固定 `schema_version=asset_binding.v1`、`config_id`、`pack_id`、`binding_version` 和 `logical_assets[{key,kind,relative_path,required_asset_ids}]`。`kind=file` 的路径指单文件；`kind=snapshot_dir` 的路径指运行器读取的模型目录，`required_asset_ids` 覆盖其内部全部加载文件。发布清单的 `files[{asset_id,component_id,relative_path,bytes,sha256}]` 负责文件字节与合法下载来源；binding 负责核心**从哪个相对路径读取哪个逻辑输入**。主进程/核心/发布校验器共同要求：本期五组件均有文件、binding 的 `required_asset_ids` 并集与对应平台签名清单中的 asset_id 集合完全相等、每个 asset_id 恰好出现一次、同一 asset_id 与 relative_path 不冲突、binding 的目录前缀与清单文件一致，且核心实际读取不越过版本目录。清单不能下发新适配器或改 binding；二者哈希不匹配即 `MODEL_BINDING_MISMATCH`，不得 ready。

为让 source/release 用**同一套核心预检**，主进程另提供本机 `asset_manifest.v1.json`：`{schema_version,pack_id,pack_version,config_id,asset_binding_sha256,files:[{asset_id,relative_path,bytes,sha256}]}`。release 模式只能从已验签 catalog 的文件列表确定性投影并记录原 `catalog_sha256`；source 模式从经本机哈希核对的完整研发文件清单生成，无签名、无来源 URL，且只在显式 source EngineResolver 下使用。两模式的 `asset_manifest_sha256` 均由规范化文件内容计算，写入 runtime manifest、run.request、任务快照与 run_manifest；核心据此验证版本目录内每个实际文件及 binding，不依赖下载 URL 或旧源码 `ROOT`。正式安装记录同时保留签名 catalog SHA 供审计；开发清单不能作为 release 就绪或公开发布证据。若 manifest 中版本、ID、相对路径或哈希任一不一致，preflight 返回具体缺项，不能由 UI 自行兜底。

| 新配置的逻辑输入 | 发行版本目录下的相对路径约定 | 研发现有来源 |
|---|---|---|
| `vad` | `shared/silero-vad/silero_vad.onnx` | `model_store/shared/silero-vad/silero_vad.onnx` |
| `asr`、`asr_tokens` | `asr-sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/model.int8.onnx`、同目录 `tokens.txt` | `model_store/mobile/asr-sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/` |
| `aligner_snapshot` | `aligner-qwen3-0.6b/`，内含权重、配置、tokenizer 等**完整快照** | `model_store/desktop/aligner-qwen3-0.6b/` |
| `speaker_model` | `speaker-nemotron3/Nemotron-3-Diarization.q8_0.gguf` | `model_store/desktop/speaker-nemotron3/` |
| `summary` | `summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf` | `model_store/desktop/summary-q4/` |

以上相对路径在 S0a 的绑定文件中写成**字面量**，不能在运行时扫描目录选“最新”；当前实验台账仅列代表文件，不能据此假定 ForcedAligner 等快照完整。新 `config_id` 的核心 `model_paths` 必须从 `model_root`（版本目录）和 binding 求路径，禁用旧 `ROOT/model_store` 回退；Nemotron 配置不得引用旧 `segmentation/embedding/pyannote` 路径。旧 CLI 配置继续走旧路径分支，不能为了新包破坏独立 Demo。源码联调脚本按同一 binding 把现有研发文件做本机只读视图，缺件报错；正式安装目录禁止符号链接、路径穿越和从清单外加载脚本。S0a 用文件打开追踪、离线短音频和 15 分钟运行证明实际加载闭包，发布者据此补全清单并锁定 binding SHA；任何模型文件、参数、适配器或 binding 改动均生成新 config_id/pack_version 并重过对应验收。

### 3.7 领域对象、身份与不可变边界

以下对象按**身份、所有者、生命周期**区分；实现可使用不同类名，但 SQLite、IPC、运行请求和界面必须遵守这些关系。`ready`、进度百分比和按钮可用性是投影，不是能替代持久对象的另一套状态。

| 对象与身份 | 唯一所有者、创建/结束 | 不变量与禁止的混用 |
|---|---|---|
| `InputSelection(selection_id)` | 主进程在系统选择器/受限拖入后建立，仅当前应用会话有效；离开或退出后失效 | 是对**外部原文件**的临时读取能力，不是 job、文件句柄或永久授权；探测和提交必须重新确认源文件身份/大小/修改时间，渲染层展示路径不能成为新的授权输入 |
| `Job(job_id)` 与 `ImportAttempt(job_id,import_generation)` | 点击提交后主进程持久创建 job；每次导入/重试使 `import_generation` 单调增加，建立独立 `.part`；成功后只保留受管输入与 input_manifest | 本期一个 job 对应一份已导入录音、最多一个逻辑 run；旧导入尝试的回调/临时文件不得写入新 generation。导入失败可在同 job 重试；改录音内容或重做模型处理须建新 job |
| `Run(run_id)` 与 `RunAttempt(attempt_id)` | 首次进入 worker 前主进程为 job 建一个 run；每次 spawn/恢复建新 attempt，并与唯一 worker_lease 绑定 | 同 run 的输入、engine/config/binding、模型安装 ID/哈希和输出目录冻结；attempt 只表示一次进程生命期，不代表新任务或新模型版本。恢复只增 attempt，禁止旧 attempt 的事件/进程写入当前进度或覆写已提交产物；需换快照时建新 job/run |
| `SignedCatalog(catalog_sha256)`、`AssetBinding(binding_sha256)`、`AssetManifest(asset_manifest_sha256)` | 发布侧签发 catalog；engine 拥有 binding；主进程把已验 catalog 或 source 研发资产确定性投影为本机 manifest | catalog 是**候选来源与权利声明**，不是已安装事实；binding 定义核心实际读取；manifest 定义版本目录的确切字节。三者不能相互替代、从 UI 修改，或因远端同名版本更新而悄悄改写正在运行的 job |
| `ModelDownload(download_id)`、`DownloadItem(download_id,asset_id)` | 主进程按一份已验 catalog 建候选，暂停/失败仍持久；删除候选或成功安装后结束 | 是暂存与传输进度，不是可运行安装；同一候选固定 catalog SHA、目标版本和逐文件身份。新 catalog 与原文件列表不一致时不得拼接旧 `.part`；下载完成 100% 不等于 ready |
| `ModelInstallation(installation_id)` | 主进程在文件完整安装且核心 preflight 通过后登记；物理权重删除时保留历史 tombstone 元数据 | `installed_root + pack_id + version + asset_manifest_sha256 + binding_sha256` 定义一份物理安装，不能把同名目录/另一卷当同一安装。`ready` 是上次检查快照；**开始任务时的实时 preflight** 才决定当前可运行。已绑定非终态 job 和正在读文件的 worker 共同构成删除/修复阻断引用 |
| `ArtifactSet(run_id,manifest_revision)` 与 `ExportCopy(export_id,command_id)` | 核心原子提交产物并在 manifest 记哈希；主进程核验后提交 job 完成态；用户主动导出时主进程创建外部副本 | 原始三文件/内部 JSON 属于 run，完成后只读；坏哈希进入 repair_required，不原地修补。导出副本不改变原件、job.output_dir 或 manifest；仅成功导出进入 export_history；同 command_id 重试仍指同一副本 |

状态归属：`waiting_for_models` 的 job 尚未绑定安装/engine 快照；`queued` 起已冻结，`blocked` 保留待修复的依赖快照，`repair_required` 仅表示**已提交结果的完整性**失效。`ModelDownload.paused/failed` 不能映射为 job 的 `failed`，`ModelInstallation.ready=false` 也不能自动抹掉历史结果。一个 job 的历史 manifest、运行 attempt 和模型 tombstone 可在删除权重后留作只读证据；真正删除 job 时按 §5.1.1 的 `delete_pending` 清理顺序执行。上述对象关系与 §5.3 的表、§7 的生产/消费投影和 §9 的场景使用同一身份语义。

### 3.8 进程、内存、句柄与线程的资源所有权

**资源原则：创建者负责释放，任务结束不等于资源已释放。**Electron 主进程持有 SQLite 连接、任务租约、下载流、子进程与事件订阅；core 进程持有音频/模型/原生运行器；renderer 只持有页面订阅和播放器。模型页关闭、任务页切换、下载暂停/取消、worker 成功/失败/超时、应用明确退出及启动对账，都必须走同一释放路径；任何回调都以 job_id/run_id/attempt_id 或 download_id/revision 复核当前所有权后才能写状态。进程树仍存活时不得释放 worker_lease、删除/替换其模型版本或开始下一任务。

| 资源/实际风险 | P0 实现规则与释放时机 | 可观察反证 |
|---|---|---|
| 音频与模型内存 | 正式产品路径对 15/60 分钟 WAV 分块读入、按阶段/片段处理；对未信任音频的 ffprobe 设 30 秒探测上限，对 FFmpeg/各推理阶段设经 S1 最低硬件基准冻结的最长运行时间与无进展超时；规范化 WAV 的预测/实际字节数不得越过受支持时长的 PCM 上限，超限停止并清理该 attempt；VAD/ASR/对齐/说话人不得为了便利把整段 canonical.wav 同时复制为多个 float 数组。ForcedAligner、Nemotron 等大型模型各在受控子进程按阶段加载，该阶段结束进程退出并释放权重；SenseVoice/VAD 的原生对象须在阶段末显式释放并在 C22 证明内存和线程不持续增长，无法证明时也改为独立阶段进程。不在常驻 Electron 或跨任务 Python 进程中无限缓存模型。S1 在目标最低 RAM 机器测峰值并冻结最大工作集；预测超过可用内存时任务 `blocked/RESOURCE_INSUFFICIENT`，运行中 OOM 则 `failed/WORKER_RESOURCE_EXHAUSTED`，保留已提交检查点，不能自动无限重试 | 现有 `samples()` 与 `desktop_inference.audio_samples()` 会整段读取 WAV，属于需要替换/验证的旧实现；60 分钟任务的主进程、core、各阶段进程 RSS/峰值与可用内存读回，失败后进程和大数组不持续存活 |
| 子进程与管道 | 每个任务一个 core 进程树；macOS 使用独立进程组，Windows 使用能约束所有后代的 Job Object 或经实测等效机制，不能只杀直接子进程。主进程持续**流式消费** stdout JSONL，stderr 仅有界去内容化日志；FFprobe/FFmpeg 与原生模型运行器也须使用同一有界管道与超时包装；单行事件上限 64 KiB、单对象响应上限 1 MiB，超限停止该 attempt 并记 `WORKER_PROTOCOL_INVALID`。禁止把长任务 stdout/stderr 全量 `PIPE` 到内存或日志；退出/取消/超时均须 drain/close 管道、等待进程树退出后清理监听器并释放租约 | 现有 `command()` 用 `subprocess.run(..., stdout=PIPE, stderr=PIPE)` 收全量输出并写原始 argv/日志，只可留作旧开发 CLI；C22 注入持续输出、卡死子进程和崩溃，确认有界缓冲、无孤儿后代/重复 worker/私人文本进入产品日志 |
| 下载、导入与文件句柄 | HTTP 响应、写入流、哈希流、输入源、`.part`、SQLite 游标均在成功/失败/暂停/取消的 `finally` 或等效作用域关闭；暂停先停止写入再持久化字节和 ETag。重试不重用已关闭流；跨卷迁移和修复先等待同目录的读写者归零。临时文件只按拥有它的 download_id/import_generation 清理，不能扫整个 `.staging` 或用另一次尝试的回调删文件 | C21/C22：拔盘、超时、暂停/继续、导入中取消和重启后仍可重命名/删除对应暂存；OS 句柄/文件描述符数在重复任务后回到稳定区间，无 `EBUSY`/共享冲突造成的幽灵 pending |
| 线程、定时器和 UI 订阅 | 全应用按固定 `max_active_runs=1` 只调度一个推理 run，另可有一个模型文件下载；每个原生子单元的推理线程上限由发行配置固定（首轮 `min(4, 逻辑 CPU 数)`），同时约束 OpenMP/BLAS/torch/sherpa 等线程池，不能叠加默认无限池。页面订阅、轮询 timer、文件监听和播放器回调在卸载/切任务时取消；结果列表分页/虚拟化，音频使用流式本地协议和可取消 Range 请求，不把音频转 base64 跨 IPC，也不长期持有 Blob/object URL | C21：反复切换 `/tasks`、`/models`、`/result`，播放/停止/拖动时间轴并完成任务后，主进程与 renderer 的活动订阅、timer、线程数不随次数增长；退出页面后不再接收旧 job 事件或保留音频句柄 |
| 数据库、日志与临时目录 | SQLite 一写者、短事务；长下载/推理不持有数据库事务或 statement；关闭应用时停止新调度、结束工作、checkpoint/close 数据库并释放单实例锁。产品日志每 attempt 至多 2 MiB、全局至多 30 MiB、最长保留 7 天并按大小轮转，只含稳定代码、阶段和去标识资源指标，禁止原始 argv、源/输出绝对路径、音频/转写/纪要、模型源带查询参数的 URL；临时目录由拥有它的状态机和启动对账按 manifest 清理；启动时确认无存活 worker、无下载/import/run/导出记录引用且路径位于受管暂存区后，可删除确证无主的 `.part/.tmp`，不得扫整个数据根或删除已提交文件。持久暂停的下载候选仍由 download_id 计入模型页占用并提供删除入口，不按孤儿处理 | C22：反复失败/强杀/重启后 WAL、日志、`.part` 与临时目录有明确归属/上限，旧已验文件和用户原件不被误删；诊断 ZIP 仍只含 §6.2.7 白名单 |

监测口径与发布门槛见 §10.1：资源释放必须在**真实运行结果读回之后**单独验收。OS/Python/原生分配器可能保留可复用内存，不能仅凭一次 RSS 未立即回落认定泄漏；须同时看连续任务趋势、活动子进程、线程、句柄、订阅和可再次打开/删除文件的事实。发生泄漏或超预算时停止新任务并保留可读历史结果，界面显示 `RESOURCE_INSUFFICIENT/WORKER_RESOURCE_EXHAUSTED/WORKER_PROTOCOL_INVALID` 及“关闭其他程序后重试/用当前版本新建任务/导出诊断”，不得要求用户安装开发包或在终端手动清理进程。

## 4. 模型包与零账号分发

### 4.1 公开来源判断

| 来源 | 适合的角色 | 约束与决定 |
|---|---|---|
| Hugging Face 公开模型的固定 revision 文件 URL | 大型 GGUF 等上游权重 | 有匿名请求额度，可免用户账号；公开模型才可用。HF [限流说明](https://huggingface.co/docs/hub/rate-limits)列匿名额度且声明可变，因此不能保证无限免费流量或所有地区可达 |
| 模型作者 GitHub Release | 小型 ONNX/压缩包、发布清单 | GitHub [Release 规则](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)限制单文件小于 2 GiB；现有约 2.5 GB 的 Qwen4 量化文件不能原样放一个 Release asset |
| ModelScope 公开模型固定版本 | 目标地区访问 HF 困难时的候选备用源 | [官方 Hub 客户端](https://github.com/modelscope/modelscope_hub/blob/main/README.md)支持公开内容匿名读取；只有确有**同一批准文件的 SHA256**、无需登录且续传实测通过，才进入该文件的备用 URL，不能把同名模型当同字节版本 |
| 公司自建对象存储/CDN | 上游不可用或规模化后的备用 | MVP 不启用；达到下载失败/流量阈值后再计算成本与迁移，不把免费第三方当永久承诺 |
| 需要用户登录或接受条款的 gated 原仓库 | 普通用户直接下载源 | **不允许作为本期客户端 URL**；本期选定的 Nemotron 固定版本应从官方公开仓库匿名获取。若任何其他必需文件无法匿名获取，该模型包不能公开发布 |

下载清单与模型文件分开：安装包嵌入构建时批准的引导清单和签名公钥；仅进入 `/models` 时自动联网检查最新受支持清单，用户也可点“重试检查”；应用启动和进入其他页面不发清单请求；联网取回清单，经 Ed25519 签名、schema、递增版本号、min_app_version、expiry、OS/arch、文件大小与 SHA256 验证后展示“下载/更新”。每个文件锁定上游 revision、精确 URL、备用来源（若同哈希且已核准）、许可证与署名文件。应用不得执行模型仓库中的脚本或任意远端代码。清单校验失败时保持上次可信清单/已装模型可用，并展示“模型目录暂不可更新”。只有未过期且与本机 app/core/平台兼容的已验签引导或缓存清单可以发起新下载；清单过期或客户端时钟无法验证时，已装包经本地哈希和核心预检仍可离线使用，新下载/更新则停在“重新检查清单”并显示原因。不得因进入模型页而自动下载权重。

一份发布清单至少定义 pack_id、pack_version、config_id、core_version_range、platform_capabilities、components[{component_id,display_name_zh,purpose_zh}]、files[{component_id,asset_id,relative_path,bytes,sha256,source_url,source_revision,source_type,license_id,license_notice,redistribution_record_id}]、issued_at、expires_at 和 signature；完整版本见 §4.1.4。relative_path 必须限制在模型版本目录内；文件可为跨平台相同权重，平台差异由随应用构建的运行器清单承担。正式发布必须生成材料清单和许可证目录，且一份完整 15 分钟录音在每个平台的冻结 worker 上完成过。本期模型包包括 Qwen ForcedAligner 和 Nemotron-3 Q8；总下载量与安装包大小分别由批准文件清单和 S1 冻结实测填写。

**发布前必须逐文件完成权利链审查**：原模型、量化/ONNX 转换件、tokenizer、NeMo-Speech.cpp 运行器、FFmpeg 编译选项和随包许可证。当前 SenseVoice ONNX 的本地 LICENSE 仅指向上游说明；原作者对官方权重与转换件的权利说明仍需核实。[FunASR 讨论](https://github.com/modelscope/FunASR/issues/3715)与[sherpa-onnx 讨论](https://github.com/k2-fsa/sherpa-onnx/discussions/3939)显示转换件授权问题仍有人提出，不能把讨论帖当成正式许可结论，更不能靠“公开可下载”推定。任何权利链未关闭的文件不得进入对外默认清单。

### 4.1.1 本期模型来源与免注册分发

本期只准备 **Silero VAD、SenseVoice INT8 ONNX 与 tokens、Qwen3 ForcedAligner 0.6B、NVIDIA Nemotron-3-Diarization Q8_0、Qwen3-4B Q4 GGUF** 五个模型组件。研发使用固定版本和本地哈希；普通用户只看到经过发布审查的一套模型包，并从可匿名访问的批准源下载。应用内没有模型选择、第三方登录、研发令牌或运行时自动联网推理。

| 本期组件 | 固定来源与开发目录 | 公开下载前的决定 |
|---|---|---|
| Silero VAD | GitHub 官方仓库固定提交；`model_store/shared/silero-vad/` | 核对文件哈希、许可及匿名固定文件 URL |
| SenseVoice INT8 ONNX + tokens | sherpa-onnx 作者 Release 固定归档；`model_store/mobile/asr-sensevoice/` | 核对原模型与 ONNX 转换件、tokens 的许可和 SHA；公开源须匿名可达 |
| Qwen3 ForcedAligner 0.6B | Qwen 官方 HF 固定 revision；`model_store/desktop/aligner-qwen3-0.6b/` | 逐一列出权重、配置和 tokenizer 等实际加载文件，核对许可、SHA 和匿名访问 |
| NVIDIA Nemotron-3-Diarization Q8_0 | [NVIDIA 官方 HF 固定 revision](https://huggingface.co/nvidia/Nemotron-3-Diarization/tree/f667ed73aee57d40cc39428eb768b4fd87a0a29e)；`model_store/desktop/speaker-nemotron3/` | 匿名下载 Q8_0 GGUF；核对 OpenMDW-1.1、原始通知、运行器许可和跨平台可用性；详见 §4.1.3 |
| Qwen3-4B-Instruct-2507 Q4_K_M GGUF | Unsloth HF 固定 revision；`model_store/desktop/summary-q4/` | 核对原模型与量化件许可、SHA 和匿名访问；文件超过 GitHub Release 单 asset 2 GiB 限制，优先由批准的上游源提供 |

发布拓扑：公司 GitHub Release 先放小型**签名清单**、许可证和署名说明；大型模型文件优先从经核准的上游公开 HF/作者 Release 固定版本直接下载。用户无须在这些网站注册。HF 匿名请求有[可变限额](https://huggingface.co/docs/hub/rate-limits)，文件可能[重定向到 CDN/Xet](https://huggingface.co/docs/hub/models-downloading)；上线前按目标地区实测匿名 GET、401/403/429、续传与哈希。源站不达标时先解决合法分发和成本问题，不把团队令牌放进客户端，也不自动改用哈希不同的同名文件。用户界面始终只有一个模型包。

### 4.1.2 内部更新、评测、批准与客户端升级

1. **发现与留样（模型负责人）**：对上述同一组件的新版本记录作者仓库、固定 commit/revision 或发布标签、许可证、全部运行时文件、大小、逐文件 SHA、转换/量化来源和替换原因；不使用 `latest`/`main` 作为发布身份，保留旧版评测记录。
2. **先打通，再做质量验收（核心/评测负责人）**：本期先完成 Nemotron Q8 本地适配、短音频与 15 分钟全链路、speaker_turns.json、三份文档和恢复读回；通过后再用预登记的中文/英文/混说各至少 8 份真值音频，计算 CER/WER、DER、人数误差、重叠召回、speaker-attributed WER、时间定位、纪要事实/引用质量及目标机器的耗时/RAM。**本期不安排与其他说话人模型的效果评测。**未来更新 Nemotron 或其他组件时，以同一验收协议验证新版本是否满足绝对门槛；旧版数据可用于更新回归，但不得悄悄更换本期模型组合。
3. **发布批准（发布负责人）**：逐文件出具可追溯 `redistribution_record_id`（许可版本、产品引导下载/镜像方式、署名义务、审查日期及结论），核准匿名源的真实 GET、SHA 和目标地区；将 core_version_range、config_id、pack_version 固定到签名 catalog。签名私钥只在发布侧，客户端只含公钥。未通过权利、质量、平台包三门时不生成公开可用包。
4. **客户端升级（桌面端）**：进入模型页可预取签名 catalog；用户点“更新模型”时必须再次校验缓存/远端 catalog 的有效性与兼容性，才发模型文件请求；先检查 app/core/protocol/平台兼容及当前模型根所在卷的可用空间，下载到该根下新的 `<pack_id>/<pack_version>.staging`，逐文件校验、核心 preflight，原子改名并登记安装版本的实际根路径和 ready。运行中任务固定旧模型版本及其原路径，新任务才使用新版本；断线、403、坏签名/哈希或空间不足时保留旧版和既有任务。已完成历史结果可读；不能靠修改 catalog 把旧任务的 config/model 哈希指向新文件。

这条链区分内部模型版本评测、用户点击更新和客户端匿名下载。模型下载器由 Electron 主进程实现受限 HTTPS 获取与逐文件哈希；不把 `hf` CLI 或 `.venv-model-download` 打入安装包。研发人员手工准备模型按[模型下载手册](../docs/model_download_and_offline_handoff_guide.md)操作。

### 4.1.3 NVIDIA Nemotron-3-Diarization 的本期集成与发布门槛

**模型选择已确定，运行能力尚待实现。**[NVIDIA 官方模型页](https://huggingface.co/nvidia/Nemotron-3-Diarization)公开提供 Q8_0 GGUF，仓库在 2026-11-09 匿名元数据检查为 `gated=false`；模型标注 OpenMDW-1.1。固定 revision 为 `f667ed73aee57d40cc39428eb768b4fd87a0a29e`，文件 `Nemotron-3-Diarization.q8_0.gguf` 为 **107,012,128 字节**，SHA256 `08456d9e22cd9a323c0364d98375f3746d6e68507ebb705cd46438c534c7a3a1`。只把这份 Q8 权重列为本期目标；同仓库的 `.nemo`、Safetensors 和演示文件不自动进入模型包。开发者的[本机下载命令](../docs/model_download_and_offline_handoff_guide.md)见 §3.2 B5。

模型卡描述最多 8 人及重叠语音，并提供作者自己的公开指标；这些数字不是本产品质量验收。核心须把经许可的 [NeMo-Speech.cpp](https://github.com/NVIDIA/NeMo-Speech.cpp) Q8 运行器固定进 Windows x64、macOS x64/arm64 的 engine，新增本地 speaker 适配器，把它的区间、说话人编号和重叠结果转换为现有 `speaker_turns.json`/转写归属合同；无法可靠归属时标为未知，不伪造唯一说话人。开发源码联调与发行物调用同一 adapter 和输出协议，正式推理断网运行。2026-11-09 本机仍未下载 Q8 权重；即使之后文件通过哈希，也只证明权重准备好。**适配器、原生运行器、完整模型包及全链路验收完成前，模型状态仍为不可运行**。

验收顺序为：①短音频验证模型加载、说话人数和输出结构；②真实 15 分钟录音在独立 CLI 完成 VAD→ASR→ForcedAligner→Nemotron→总结→三份文档，核对 speaker_turns、转写归属、纪要引用和 manifest；③同一配置经 PC 应用的 UI→主进程→SQLite→worker→文件→重启读回；④三平台干净机、无账号匿名下载、离线运行及 §8 的绝对质量门槛。权利审查须覆盖模型、NeMo-Speech.cpp 及随包动态库、原始通知和其他四个模型组件。任一步未过则阻断公开发布，并记录原因与负责方；**不会因此切换到旧说话人模型**。

### 4.1.4 本期唯一模型组合与配置文件

**研发执行单**为 [pc_mvp_model_experiments.v1.json](../config/pc_mvp_model_experiments.v1.json)，现有核心可读配置的权威文件仍为 [models.lock.json](../config/models.lock.json)。前者现在只记录本期 Nemotron 组合、上游固定提交或发布标签、目标相对路径、已核对的代表性文件字节数/SHA256和适配状态；其中 `files` 是身份核验锚点，**不是**完整快照、运行器依赖清单或可直接下发给用户的下载包。ForcedAligner 等完整快照还要遍历配置、tokenizer、嵌套权重等全部实际加载文件。研发记录与正式发布清单不得混用。

| 用途与当前状态 | 核心配置 ID | 本期使用的模型组件 |
|---|---|---|
| **唯一 PC MVP 目标**；权重待下载，适配器尚未实现 | 拟定 `desktop-sensevoice-aligned-nemotron3-qwen4-v1` | Silero VAD；SenseVoice INT8 ONNX + tokens；Qwen3-ForcedAligner-0.6B；NVIDIA `Nemotron-3-Diarization.q8_0.gguf`；Qwen3-4B-Instruct-2507 Q4_K_M GGUF |

旧桌面配置、`desktop-qwen-v1` 的 Qwen3-ASR-1.7B CPU 路线，以及手机/Whisper 配置均不参加本期 PC MVP 评测。先以一份短音频验证接口，再以真实 15 分钟录音核验五组件全链路、三份文档及读回；发布前再使用预登记的 24 份中/英/混说真值音频做**绝对质量验收**。每次记录 `config_id`、逐文件哈希、运行器版本和输出 manifest。本期不安排其他说话人模型或 `.nemo` 原精度权重的效果对比；如未来评测其他权重，应另立配置和项目范围，不覆盖本期 Q8 数据。

Nemotron 固定官方 [revision `f667ed73aee57d40cc39428eb768b4fd87a0a29e`](https://huggingface.co/nvidia/Nemotron-3-Diarization/tree/f667ed73aee57d40cc39428eb768b4fd87a0a29e)，目标为 `model_store/desktop/speaker-nemotron3/Nemotron-3-Diarization.q8_0.gguf`，大小 **107,012,128 字节**、SHA256 **`08456d9e22cd9a323c0364d98375f3746d6e68507ebb705cd46438c534c7a3a1`**。2026-11-09 已通过匿名官方 Hub 元数据和文件 HEAD 核对 `gated=false` 与该哈希；[手工下载及校验命令](../docs/model_download_and_offline_handoff_guide.md)见 §3.2 B5。下载使用 `.venv-model-download`；推理和回归仍分别用 `.venv-demo/bin/python` 与受控的 `deps_store/desktop-python/bin/python`。**当前 `src/timely_record.py` 只识别既有 speaker 路线，不能直接用拟定配置 ID 运行 Nemotron。**核心负责人须先实现 NeMo-Speech.cpp/等价经许可运行器的本地适配、固定 speaker_turns.json/重叠归属合同、无网预检和 Windows x64/macOS x64/arm64 构建；完成独立 CLI 端到端回归后，才把新配置作为可运行项加入 `models.lock.json`。下载成功不等于模型 ready。

**配置的三个层次与远程下发边界：**

1. `config/models.lock.json` 是**核心运行配置**：描述阶段与本地资产路径，只有随已测试核心版本交付的 adapter ID 可以被解析；新 `config_id` 不得复用旧名称，也不得让远程 JSON 指示执行任意脚本、命令或 Python import。
2. `config/pc_mvp_model_experiments.v1.json` 是**内部研发台账**：目前只列 Nemotron 五组件组合与尚未实现状态，不由普通用户客户端读取，不带用户下载承诺。每次换 revision、量化件、阶段参数或运行器，应建立新实验记录，保留旧记录和结果哈希。
3. 将来对外分发的是**经批准、签名的 `model_catalog.v1.json`**，结构草案见 [model_catalog.v1.schema.json](../config/model_catalog.v1.schema.json)：MVP 可放在公司 GitHub Release；云端服务上线后可把同一格式改由 HTTPS API 下发，客户端验证规则保持一致。正式清单应含 `schema_version`、单调递增 `catalog_sequence`、`issued_at`/`expires_at`、`key_id`/`signature`、唯一 `pack_id`/`pack_version`、`config_id`、`core_version_range`/`protocol_version`、`platform_capabilities`、`min_app_version`，以及有序的 `components[{component_id,display_name_zh,purpose_zh}]` 和**所有运行时必需模型文件**的 `component_id`、`asset_id`、限定在包目录内的 `relative_path`、`bytes`、`sha256`、固定版本的精确 `source_url`/`source_revision`、`source_type`、`license_id`、`license_notice`、`redistribution_record_id`。组件展示文案随签名清单冻结；发布校验须保证本期恰为上述五个组件 ID、每个 ID 唯一、每个文件恰属一个已声明组件，并与核心所需资产闭包一致。至少也要包含 tokenizer/配置/嵌套权重，不能只列本台账的大文件。一个具体的 Nemotron 文件项示例：

   ```json
   {
     "component_id": "nemotron3-diarization-q8",
     "asset_id": "nemotron3-diarization-q8",
     "relative_path": "speaker-nemotron3/Nemotron-3-Diarization.q8_0.gguf",
     "bytes": 107012128,
     "sha256": "08456d9e22cd9a323c0364d98375f3746d6e68507ebb705cd46438c534c7a3a1",
     "source_url": "https://huggingface.co/nvidia/Nemotron-3-Diarization/resolve/f667ed73aee57d40cc39428eb768b4fd87a0a29e/Nemotron-3-Diarization.q8_0.gguf",
     "source_revision": "f667ed73aee57d40cc39428eb768b4fd87a0a29e",
     "source_type": "huggingface_public_fixed_revision",
     "license_id": "OpenMDW-1.1",
     "license_notice": "NVIDIA original license and notices; review before release",
     "redistribution_record_id": "PENDING_RELEASE_REVIEW"
   }
   ```

   上述仅是**单文件格式示例，含待审占位值，不是可发布清单**。发布流水线根据完整资产图、逐文件权利记录与三平台验收生成清单；私钥在发布侧以 [RFC 8785 JSON Canonicalization Scheme](https://www.rfc-editor.org/rfc/rfc8785) 规范化除 `signature` 外的对象后用 Ed25519 签名，客户端内置公钥，用同一规范化规则验签、校验时间/递增序号/兼容版本/目标平台/路径，再逐文件验证大小与哈希并由核心 preflight 确认 ready。目录只接受 HTTPS 与批准域名，拒绝路径穿越、软链接逃逸和未列文件执行；更新必须写入新版本目录并原子切换。云端将来只改变清单**传输位置与批准流程**，不能绕过签名和本地兼容/哈希校验，也不能把内部实验 JSON 当发布指令。当前 schema 的 `files.bytes` 与 `source_url` 表示**可逐文件直接下载并校验的文件**；若正式来源只提供压缩包（如当前 SenseVoice 研发来源），发布工程须先取得合法的逐文件固定 URL，或在公开 S2 前版本化扩展清单，明确下载工件、解包后的全部文件和各自哈希。不得把压缩包传输字节数冒充安装后模型大小，也不得用仅含代表性权重的研发台账填充 UI。

### 4.2 安装、验证、更新和删除

模型页只呈现“PC 离线处理模型包”一张主卡、其下固定五个只读组件行；无模型下拉框或单组件安装按钮。主卡显示整包版本、就绪状态、合计预计下载量、已用磁盘、剩余待下载量、当前模型根和目标卷的可用空间；组件行显示各自用途、大小、状态、进度、来源/许可和本机路径，详细屏幕合同见 §6.2.1。用户操作仍针对**整套包**，主进程可逐文件下载，UI 根据签名清单的 `component_id` 汇总进度。

**下载前磁盘预检是 P0 阻断阶段。**签名清单通过后，主进程在每次下载/更新开始、恢复、改变模型根、开始下一个文件时读取**目标模型根所在卷**的真实可用字节。本期直接下载文件写在同卷 `.staging/.part` 并在校验后同卷原子改名，不为改名再复制一份；令 `R` 为清单中尚未安装且尚未写入目标卷的文件剩余字节总和；当 `R>0`，所需新增空间为 `R + max(512 MiB, R 的 10%)`，当 `R=0` 且文件全部已校验，下载空间门槛为 0 并转核心 preflight，不因固定余量阻断已完成的安装。已占用目标卷的 `.part` 字节不重复计入；旧版本已占空间已经体现在当前可用字节中，新版本所需字节仍须完整计入。若将来采用压缩包，清单须先版本化提供下载工件与解包峰值，按两者峰值计算，不能沿用直链公式。任务的音频工作空间按 §6.2.2 在**任务数据卷**另查，不把不同卷容量相加。界面明确列出“还需写入 / 安全余量 / 当前可用 / 目标磁盘”，不足时阻止发起或继续下载，给“选择模型存储位置”和“查看存储/清理”；不发出模型文件请求。源站返回字节与清单大小不符仍以哈希和文件大小拒绝激活。

下载期间每个文件完成后及至少每写入 64 MiB 重新检查目标卷；并处理任何系统写入空间错误。空间跌破继续完成所需值时暂停为 `DISK_INSUFFICIENT`，保留已校验文件和可续传 `.part`，不把整包标 ready。用户可释放空间后点击“继续下载”，也可选另一处模型根。切换进行中的候选版本时先暂停，检查新卷能放下**该候选版本已下载字节 + 剩余字节 + 安全余量**，将已校验文件和 `.part` 复制到新卷暂存区并核对哈希、长度和 ETag/源版本；通过后事务切换下载记录的根路径并继续，最后清理旧暂存。复制/校验失败则保留旧暂存及旧根记录，提示重试，不静默丢弃已下载字节；源不支持 Range 时说明该文件须从零重下。下载按文件写 .part，支持 HTTP Range/ETag 续传、429 Retry-After 与指数退避。完成后校验大小和 SHA256，原子移动进版本目录，再由核心 preflight 加载验证；只有整包 ready 后才允许排队任务启动。不可仅凭文件存在、单组件显示 100% 或下载按钮消失认定成功。

更新下载到当前选定模型根的新版本目录、完整验证后切换新任务默认版本。已经运行/排队的任务固定旧版本**及旧目录**，直到完成或用户取消；旧文件在被可继续执行的非终态任务引用时不可删除；已完成或已取消任务的文字结果不依赖权重。更新失败仍使用旧版本。改变“以后下载使用的模型根”不会自动移动已安装旧版本，其路径在模型页按版本继续显示；已安装版本跨卷迁移属于 P1 单独功能，不能伪装成改路径已释放旧卷空间。删除是用户确认的整包操作：无引用时清除所选版本所在真实目录和下载暂存；有引用时显示受影响任务并要求先取消/完成这些任务，结果文件继续可看。点击删除绝不删除录音、run、导出结果或应用本身。

模型就绪由主进程调用**同一个核心 preflight**计算并持久记录，不由 UI、下载器和 worker 各写一套规则。启动应用、下载结束、更新切换、任务开始前、发现文件变化时重新检查。离线状态下已经完整校验的模型可继续使用；清单网络故障不阻断本地推理。

**损坏版本的“修复模型”不是普通续传。**主进程先阻止对该安装记录启动新 worker；运行中的任务在安全检查点停止并保留诊断。用户在 `/models` 点“修复模型”后，仅按同一已批准、仍有效的清单和相同逐文件哈希，在该版本目录旁的暂存目录重取损坏/缺失文件；完整校验并确认没有 worker 正读取该版本后，保留旧目录作隔离副本、替换为已验证目录并执行核心 preflight。哈希与原安装记录相同才恢复原 `installation_id` 及被阻断任务；修复失败继续显示损坏及重试动作，绝不把坏文件当缓存跳过。隔离副本只在成功读回后清理；修复候选须在原模型卷预留整包暂存峰值与 §4.2 安全余量，旧损坏目录尚在时不能把其占用当作可用空间；不足时提示清理原卷，不静默改安装根。清单已过期且无法更新时不触发未批准下载，允许返回任务页查看旧结果。

### 4.3 下载器与清单校验的确定性边界

客户端只从安装包锁定的 catalog HTTPS 地址获取**小型清单**；签名验证使用内置公钥及 RFC 8785 规范化对象，持久记录已接受的最高 `catalog_sequence` 与签名内容 SHA256。相同序号但内容不同、低序号回滚、未知 key_id、超期、时钟不可判定、app/core/protocol/平台不兼容、同一 pack_id/version 的文件列表或哈希被悄悄改写，均拒绝作为新下载依据。进入 `/models` 可自动检查清单但不下载文件；离线时仅未过期且兼容的内置/缓存清单可用于**新**下载，已安装版本的离线运行按本地记录与核心 preflight 决定。一个候选下载绑定启动时的清单内容 SHA；清单换版后仅当同一包版本的 asset_id/relative_path/bytes/SHA/source_revision 完全相同时才可事务换绑续传，否则暂停候选并提示发布版本冲突，绝不拼接两个清单的文件。

本期一个包版本同一时刻只下载**一个文件**，整包五行进度由逐文件记录汇总；可与已绑定旧模型的推理任务并行，但运行中的版本禁止修复、删除或搬移。每个文件的目标名只来自清单受限 `relative_path`，忽略服务端 `Content-Disposition`；校验路径规范化、大小写折叠冲突、Windows 保留名/末尾点空格、超长路径、已有符号链接及最终真实路径在版本目录内。仅访问签名 URL 的 HTTPS 主机及发行工程为该 `source_type` 锁定并在真实下载中验证过的 HTTPS 跳转主机；任何未批准跳转、降级 HTTP、认证挑战或 URL 携带用户内容均失败，不能让客户端自动登录第三方。批准跳转主机列表属于随 app/engine 发行的策略，不由未签名响应扩展。

已有 `.part` 仅在长度不大于清单 bytes、拥有可用的**强 ETag**且同一签名资产身份时发送 `Range` + `If-Range`；服务器返回 206 时必须核对 `Content-Range` 起点、总长、ETag 和清单长度，才追加。无强 ETag、Range 被忽略返回 200、区间不符、源 revision 变化时**截断并重下该文件**，不接在旧字节后；其他已校验文件保留。连接/无数据超时、429/5xx 最多自动重试 3 次，尊重有界 `Retry-After`，超过后持久暂停并给“继续下载”；不无限后台重试。每写入至少 64 MiB 及文件边界复查目标卷空间；完整文件必须同时通过精确字节数和 SHA256，才能从 `.part` 进入已验证暂存。清单文件全部验过、binding 集合一致、目录无越界/未列运行脚本，主进程先按 §3.6 确定性生成并核对 `asset_manifest.v1.json`，才同卷改名为正式版本目录并调用核心 preflight；preflight 不通过保留候选诊断但不设 ready。发布前对 HF/CDN、GitHub/Release 等实际跳转链逐文件走 C2/C6；未经批准的源不进入公开清单。

## 5. 任务生命周期与存储契约

### 5.1 状态与命令

| 当前状态 | 用户可执行动作 | 成功状态/持久证据 | 失败、取消与去向 |
|---|---|---|---|
| 无任务/新建页草稿 | 用系统文件选择器或单文件拖入选择已有音频；核心只读探测；输入标题与可选会议日期；点击“导入并创建任务” | `importing`；以一次命令 ID 创建 job_id、任务私有目录与 SQLite 行；只读探测和编辑草稿期间无 job | 文件不可读/格式拒绝/空间不足：留在新建页，显示字段与文件级原因，可重新选择；关闭未提交草稿不生成任务 |
| importing | 查看复制字节与目标目录；取消导入 | 副本临时文件复制、哈希及复探测通过后原子提交；模型 ready → queued，否则 waiting_for_models；取消 → cancelled 且清除临时副本 | 源消失/变化、复制中断、复探测失败或空间耗尽 → import_failed；详情页可“重试导入/重新选择文件”或删除，不启动 worker |
| import_failed | 重试导入、重新选择文件、删除 | 同一 job_id 保留标题与可选日期，重新探测和复制；成功后 queued/waiting_for_models | 无可读源文件时停在 import_failed，显示具体路径/原因；删除只清理受管临时文件 |
| waiting_for_models | 转模型页下载；或删除任务 | 模型 preflight.ready 后转 `queued`；model_pack_id 与哈希写入任务快照 | 无网络/403/429/哈希错误：保留录音，模型页显示重试，不生成 run |
| queued | 取消、删除、查看排队 | running；原子取得单任务租约，记录 worker PID/启动时间、run_id | 模型变化/磁盘不足：blocked，展示“修复模型/存储” |
| running | 查看阶段/进度、取消；关闭窗口仍运行 | completed、completed_with_warnings 或 completed_no_speech；manifest 与三文件哈希一致 | worker 失败 → failed；主动取消 → cancelled；异常退出 → interrupted |
| interrupted/failed/blocked | 仅在 §5.1.1 的原快照与检查点兼容时继续/重试；否则修复原依赖、用当前版本新建任务或删除 | 原 run 校验通过后恢复未提交阶段；或新 job_id 新 run | 不符合恢复条件时保留原诊断，不擦除旧文件 |
| completed、completed_with_warnings、completed_no_speech | 阅读、导出三文档、点击“打开原始结果文件夹”、删除 | 阅读和打开原始目录不改变任务状态；导出才创建用户所选位置的副本并记录路径 | 原始结果目录缺失/文件损坏时进入 repair_required 并给“重新验证/以原音重新处理”；仅原音频缺失时仍可读文档，音频控件禁用并提供“定位原音” |

状态机由主进程和核心共同维护，但**主进程是产品任务状态唯一写者，核心 manifest 是阶段事实唯一来源**。创建命令带一次性 `command_id`；已有任务命令带 job_id、预期 revision 和 `command_id`，重复点击幂等，旧 revision 返回 CONFLICT 并刷新当前状态。内容相同的音频可以由用户主动创建不同任务；幂等只防止同一次提交因双击/重试变成两个任务。数据库行含 job_id、title、created_at/updated_at、queue_seq、status/reason_code、input_original_path、input_managed_path/hash/size、model_installation_id/model_pack_id/version/hash、asset_manifest_sha256、asset_binding_sha256、engine_manifest_sha256、core_version/config_id、run_id、output_dir、progress_attempt_id/progress_seq、revision、delete_requested；导入中另外持久记录临时路径、已复制字节、源文件快照与会议信息。原音频副本、run、内部 JSON 和三份用户文档全部存入应用数据根；模型可在另一卷并按安装 ID 定位，任务列表不扫描目录猜状态。

取消先持久写 cancel_requested，再由 worker 在安全检查点停止，结束/杀死所有子进程并把未提交文件留在临时区；最多等待 30 秒仍未安全退出时主进程按 OS 结束进程树，重启发现已持久化取消请求时对账为 cancelled，不把它误标 interrupted，也不把未提交结果显示为完成。删除运行任务先取消并等待进程退出，再清理受管副本、run 和结果；超时或文件被占用时进入 delete_pending，重启继续清理，UI 显示进度。删除已导出到其他目录的副本需用户自行处理，界面明确提示。

文件与 SQLite 不能共用一个事务，因此导入提交顺序固定为：复制到任务目录的 `.part` → 计算 SHA256、复探测 → 原子写 `input_manifest.json`（job_id、大小、哈希、探测结果）→ 原子重命名为受管 `input` → SQLite 事务更新输入快照与 queued/waiting_for_models。应用启动时先检查单实例锁、SQLite 事务状态、`importing` 临时文件、任务租约和每个非终态 run_manifest：未完成导入标 `import_failed` 并清理未提交临时副本，用户点击重试时从源文件重新复制，不从未知的部分文件盲目续传；若受管文件已原子提交且 `input_manifest.json` 与实际文件哈希/复探测一致，则补提交 queued/waiting_for_models；进程已不存在的 running 按取消/中断请求与 manifest 标 cancelled、interrupted 或已提交完成，不能仅凭 PID 消失猜原因；三文件已原子导出但数据库未提交时校验哈希后补提交完成；发现不一致进入 repair_required 并给“重试验证/重新建任务”。不会只因 UI 本地缓存或 exit code=0 宣称任务完成。SQLite 数据库、日志和模型目录不能位于应用安装目录；不在网络共享目录上运行数据库。

下载状态也独立持久保存为 `model_downloads{download_id,pack_id,version,catalog_sha256,target_model_root,state,revision}`、`model_download_items{download_id,component_id,asset_id,relative_path,state,bytes_done,bytes_total,etag,part_path,reason_code,revision}` 与 `model_installations{installation_id,pack_id,version,installed_root,catalog_sha256,asset_manifest_sha256,asset_binding_sha256,ready}`；`installed_root` 是该版本的模型根，版本目录按 `<installed_root>/<pack_id>/<version>` 定位。组件进度由属于该组件的文件项聚合，主进程是唯一写者，UI 只读。不同版本可位于不同卷；任务绑定 `installation_id`、模型版本与哈希，不能在改默认根后改指新目录。文件项状态至少覆盖 `waiting/downloading/paused/verifying/installed/failed`；暂停、断线、重试和重启后仍按同一 `component_id` 显示已接收字节、校验状态与失败原因。应用重启时核对 .part 长度、ETag/源版本、所在卷与剩余空间；一致才继续 Range 下载，不一致则保留旧已安装包并重新开始该文件。本期直链文件的可信总字节来自签名清单；未来若版本化支持无可信总量的传输工件，显示已收字节和“不确定进度”，不用 0% 或伪造百分比。下载完成的旧版本不可因新版本可用而自动删除；活动引用按 §5.1.1 计算，归零且用户确认后才能清理。

### 5.1.1 状态归属、队列顺序与恢复动作

`waiting_for_models` 尚不绑定安装 ID，也不冻结 engine/config/binding 哈希；当一套适配当前 app/core 的官方包通过本地 preflight，主进程按当前默认可运行安装版本为等待任务逐个写入 `installation_id`/版本/哈希、当前 engine/config/binding 快照并转 `queued`。队列按 §5.1.2 的持久 `queue_seq` 升序，每次只取一项；所有推理任务同一优先级，用户不能在本期 UI 中调优先级。已经 `queued`、`running`、`interrupted`、`failed` 或 `blocked` 的任务始终绑定原安装记录，不因新版本就绪而改绑。启动前绑定版本失效则转 `blocked`；修复同一安装版本并预检通过后回到队列，或由用户另建当前版本任务。模型删除的“有引用”仅指这些可能继续执行的非终态任务；`completed`、`completed_with_warnings`、`completed_no_speech`、`cancelled` 的历史快照保留版本号/哈希但不要求保留权重才能阅读结果。

| 持久状态/列表筛选 | 用户可见动作及去向 | 重启、重试和禁止动作 |
|---|---|---|
| `importing` / 处理中 | 查看真实已复制字节、取消导入、返回列表 | 取消写 `cancel_requested`，复制停止并清理临时文件后为 `cancelled`；重启按受管副本提交事实补提交或转 `import_failed`；不显示“继续推理” |
| `waiting_for_models` / 待处理 | 查看模型、删除任务 | 模型就绪后自动绑定并排队；模型源不可用时保留录音；无 ready 时不能手动强制运行 |
| `queued` / 待处理 | 查看排队、取消、删除 | 取消可直接落 `cancelled`，并释放模型活动引用；调度前再次验证输入/模型/工作空间，失败进入 `blocked`；重启按持久队列恢复且不重复启动 |
| `running`、`cancel_requested` / 处理中 | 查看阶段、请求取消；请求后显示“正在停止” | 取消持久化后阻止下一阶段，等待安全点或有界超时结束进程树，最终 `cancelled`；重启发现取消请求且 worker 已停时完成取消，不误记为 `interrupted`；不能重复启动 |
| `import_failed` / 失败 | 用原源重试导入、重新选择文件、删除 | 保留同一 job_id/标题/日期；每次从头复制，成功回 `queued`/`waiting_for_models`；源不可用时只能重新选择或删除 |
| `interrupted`、`failed`、`blocked` / 失败 | 仅在同一输入、core、配置、模型哈希及检查点均可校验时显示“继续处理/重试阶段”；否则给“修复原模型/安装”“用当前版本重新建任务”或删除 | 重新处理创建新 job_id 并使用受管原音，不覆盖旧 run；若受管原音缺失，先到详情“定位原音”并校验哈希；无法修复且无原音时保留可删的诊断记录，不伪造重试成功 |
| `completed`、`completed_with_warnings`、`completed_no_speech` / 已完成 | 查看结果、打开原始目录、导出、删除 | 阅读不再依赖模型权重；发现文件损坏转 `repair_required`；取消按钮不再出现 |
| `repair_required` / 失败 | “重新验证”；若仍损坏，“用原音重新处理”创建新任务；删除 | 不覆盖或静默修补旧完成结果；原音缺失时先“定位原音”核对哈希。旧目录和诊断保留至用户删除，未验证的 Markdown 不作为可信结果展示 |
| `cancelled` / 失败；`delete_pending` / 处理中 | 已取消任务只能“新建任务”或删除；删除中显示清理进度和“重试清理” | 删除失败时保留 `delete_pending`、受影响路径和错误，重启自动重试；成功后从列表移除并释放引用；不显示成功任务或空白行 |

任务列表“全部/待处理/处理中/已完成/失败”严格按上表归类；筛选计数由 SQLite 状态投影而来，刷新、托盘和详情同一来源。`repair_required` 与 `cancelled` 放在“失败”是为了可找回记录，并分别显示“结果需修复”“已取消”，不将它们误称为推理错误。任务不存在或已删除时详情返回 `/tasks` 并提示原因。任何动作冲突返回当前 revision、保留当前页上下文并给“刷新状态”；不得用旧按钮重放新的删除或运行命令。

### 5.1.2 本期推理并发数、队列顺序与未来扩容条件

**当前代码与目标产品分开判断：**现有 `timely_record` 是单次调用处理一份音频的独立 CLI，没有桌面任务调度器、持久队列或“最大并发任务数”配置；用户若从两个终端分别启动两个进程，操作系统可能让它们同时运行，但这不是经过内存、模型文件读者保护、取消和恢复验证的产品能力。`timely_record_apps` 尚无实现。本期目标产品的 `max_active_runs` **固定为 1**，主进程用唯一 `worker_lease(slot=1)` 强制执行；不因 12 核 CPU、模型文件能被多个进程打开，或单个库有内部线程，就推断整条流水线可安全跑两个任务。一个任务的各推理阶段按依赖顺序执行；阶段内部的受控线程数不等于并行任务数。录音导入、结果阅读和**一个不同模型版本的文件下载**可与推理重叠，下载/修复/删除不得改动正在被 worker 读取的安装版本；所以“推理串行”不代表全应用所有 I/O 都串行。

调度规则由 SQLite 主进程唯一执行，界面展示同一结果：

1. 所有 `queued` 任务**同一业务优先级**，不按录音时长、创建人、文件大小、是否新建或模型版本插队，也不抢占正在运行的任务；本期没有“优先处理”、拖拽排序或用户可调并发数。`queue_seq` 是主进程在进入 `queued` 的同一事务里从单调递增序列分配的唯一整数，`queued_at` 仅用于显示进入队列的时间。调度按最小 `queue_seq` 取任务；重启保持序号，不依赖系统时钟或列表当前排序。
2. 正常导入且模型 ready 的任务在受管输入提交后取得序号。多个 `waiting_for_models` 在同一次模型就绪事件后，先按 `created_at`、再按 job_id 排序，逐个冻结同一批准版本的模型/engine 快照并分配新序号；已在 `queued` 的任务不被这些等待任务挤到后面。等待模型期间显示“等待模型”，不显示一个虚构的排队名次。
3. 已运行任务若 `interrupted/failed/blocked`，在用户点击“继续/重试”或原依赖修复并通过校验后重新进入 `queued`，**取得新序号排到现有待处理队尾**；它沿用原 job/run 和不可变快照，仅新建 attempt。新任务或旧任务不会抢占当前 worker。`queued` 任务因应用重启但从未启动，保留原序号；调度前临时 preflight 失败转 `blocked`，修复后按本条入队。`cancelled/delete_pending/completed/repair_required` 不占执行槽也不自动回队列。
4. 取出队首前再检查唯一租约、源文件、绑定模型、engine、数据卷、可用内存和取消标志；任何检查不通过，持久写具体 `blocked` 原因并释放本次调度机会，继续考察下一 `queued` 任务。运行时不因后续任务更短而暂停/切换；worker 进程树完全退出、产物/SQLite 对账及租约释放后才能取下一项。UI 的“前面还有 N 项”只数比当前 `queue_seq` 小且仍为 `queued` 的任务；已运行任务另标“正在处理”。
5. 模型下载是独立的后台传输，不参与任务 `queue_seq` 排序；已运行推理优先保有内存和模型文件读权限。下载可继续传输**不同版本**的文件，但发现内存/目标卷压力或校验影响运行时先暂停/限速下载并保留可续传状态，不抢占或中断推理。所有 worker 使用普通 OS 进程优先级，不为“优先处理”设置实时/高优先级线程；用户无法把任务或下载提高到系统实时优先级。

**容量判断：**本机为 16 GiB RAM、12 个逻辑 CPU。旧 `desktop-sensevoice-aligned-pyannote-qwen4-v1` 配置的[本机指标](../runs/289d8df9947b/desktop/host/20261107T203738-d2c4a89c/metrics.json)在一段 217.003 秒录音上记录处理 820.07 秒、core 峰值约 0.39 GiB、子进程峰值约 5.38 GiB；这些是旧配置**单任务、不同阶段峰值**，不是新 Nemotron 配置的整机并发实测，也不能把两个峰值简单相加当作准确的双任务内存。当前 Nemotron 适配与 Q8 全链路尚未跑通，无法负责任地宣称 2 个完整任务会失败或会更快。两个独立 worker 会争用 CPU、内存带宽与磁盘，并可能重复持有模型工作内存；在本机首发选择 1 个运行槽更稳妥。

未来若考虑 `max_active_runs>1`，先在目标最低 RAM 的 Windows/macOS 机器用**本期唯一模型组合**做同样两份 15/60 分钟录音的串行与双并行对照，记录总完成时间、每任务等待/完成时间、各阶段峰值私有内存、整机内存压力/交换、线程、磁盘与失败率，且须通过 C22 的资源释放门槛、模型 reader 引用和多槽租约/取消/升级故障注入。只有能重复证明吞吐收益并满足预先登记的最低硬件余量，才版本化调度策略及其 SQLite/IPC 合同；是否向用户开放“最大并行任务数”需单独产品决策。首发安装包、设置页和环境变量都不能把固定值 1 私自放大。

### 5.2 存储、导出与隐私

**发行版默认路径是本 PRD 确定的产品约定，尚无已运行的桌面 App 默认值。**macOS x64/arm64 的应用数据根为 `~/Library/Application Support/Timely Record/`，默认模型根为 `~/Library/Application Support/Timely Record/models/`；Windows x64 的应用数据根为 `%LOCALAPPDATA%\Timely Record\`，默认模型根为 `%LOCALAPPDATA%\Timely Record\models\`。主进程在运行时展开当前用户名，界面显示真实绝对路径和卷/可用空间；不把大模型写入 Windows 的漫游配置目录、应用安装目录或开发仓库。当前仓库的 `timely_record/model_store/` 仅供研发 source 模式，**不等于发行版默认路径**。Linux 正式路径留 P1。

模型根 `model_root` 与保存 `app.sqlite`、jobs/runs/outputs/logs 的**应用数据根**是两个设置。用户在 `/models` 或 `/settings` 点击“选择模型存储位置”，经系统目录选择器选定实际模型根；主进程规范化为绝对路径，确认该目录属于本机内置或直接连接的可写卷、有写入/重命名能力及 §4.2 所需空间，并拒绝网络共享、应用安装目录、路径穿越及软链接逃逸。可选外接盘，但拔出后该卷上的模型预检为 `MODEL_VOLUME_MISSING`，绑定这些安装记录的任务等待/阻断，其他卷上可用模型及其任务不受影响；界面显示原路径和“重新连接磁盘/选择其他位置下载”，不静默回退或联网重下。选择新模型根可在已有任务时进行，**只改变后续下载/更新的目标**；旧已装版本按其安装记录留在原位置，旧任务继续引用它。进行中候选版本按 §4.2 安全转移暂存；已安装版本跨卷迁移留 P1。用户可在每个版本卡查看真实路径和占用，清理无引用旧版本才释放旧卷空间。

首次启动展示当前模型根、预计模型包新增空间与该卷可用字节；设置页分别显示模型、任务数据的位置和空间用量。**应用数据根**本期只可在首次创建任务及首次开始模型下载之前更改，目标须是本机内置可写卷，网络共享与可拔出的外接盘不承载 SQLite。主进程将设置和空数据库复制到新根并核对读回，确认后把新绝对路径写入留在操作系统默认配置目录的轻量 `bootstrap.json`，重启由它定位活动数据根；跨卷不能假称单次原子改名，失败保留旧根并回滚 bootstrap 指针。若模型根还沿用默认值，它随新的应用数据根指向 `<new_data_root>/models/`；若用户已单独选过模型根，则保持其所选位置。已有任务、模型安装或下载记录时禁用该入口并说明“已有数据暂不能迁移，请先在首次使用前设置”；既有数据根迁移留 P1。模型根仍可独立更改，不受此限制。任务原件受管副本仅本机可读；按操作系统用户权限创建目录，日志避免记录转写正文、纪要正文或任何令牌。用户主动导出时选择目标父目录，三个 Markdown 在该卷临时目录完成校验后原子改名为新文件夹；若目标名冲突则生成下一个可用序号并预览最终路径，用户可取消，绝不覆盖。

备份/恢复 P0 的承诺限于应用重启后的同机任务读回；跨机迁移在 P1。卸载应用默认保留用户数据并在卸载器/文档说明；若平台卸载器不能可靠给出该选择，至少不能静默删除用户录音和结果。

### 5.3 开发必须共用的持久化与文件布局

产品主进程是 SQLite 唯一写者，启用 `foreign_keys=ON`、WAL 和事务提交；渲染层与 core 不直接打开 `app.sqlite`。文件布局固定为 `<data_root>/jobs/<job_id>/input.<受控格式>` 与 `input_manifest.json`、`<data_root>/runs/<job_id>/<run_id>/`、`<data_root>/outputs/<job_id>/<run_id>/`、`<data_root>/logs/`。`job_id/run_id/command_id/attempt_id` 由主进程生成 UUID，不由任务标题、文件名或时间戳单独充当身份；本期每个 job 最多一个逻辑 run；同 run 重试只增加 attempt_id，不覆盖已提交的 run/output。需要改变输入、模型、engine 或配置时新建 job_id/run_id，旧记录只读保留。`run.request.v1.json`、`runtime_manifest.v1.json` 和取消/中断请求文件都写在该 run 私有目录，同卷临时写入、刷新文件与目录后改名。`input.<受控格式>` 的后缀只来自核心探测结果的受支持容器映射，原文件名仅存元数据，不直接进入目录名。

| 表/主键 | 最少字段与约束 | 写入者与跨界用途 |
|---|---|---|
| `jobs(job_id)` | title、status/reason_code、revision、created_at/updated_at、queued_at、queue_seq、import_generation、input_original_path、input_managed_path/hash/size、model_installation_id/pack_id/version、asset_manifest_sha256、asset_binding_sha256、engine_manifest_sha256、config_id、run_id、output_dir、cancel_requested、delete_requested；活动安装 ID 是外键，删除安装先查活动引用 | 主进程原子建任务/变状态；列表/详情只读投影；完成/取消后保留历史版本号与哈希，允许外键安装记录留作元数据而权重文件删除 |
| `import_attempts(job_id,import_generation)` | selection_id 的会话摘要、源文件快照、part_path、bytes_copied、state/reason_code、started_at/finished_at；同 job generation 单调递增，临时路径含 generation | 只有当前 generation 可提交受管输入或清理自己的暂存；旧回调/重启遗留尝试仅供核对，不可覆盖新导入 |
| `runs(run_id)`、`run_attempts(attempt_id)` | runs 有唯一 job_id、不可变输入/engine/config/binding/installation/asset_manifest SHA、output_dir、manifest_revision；attempts 有 run_id、seq、状态、退出原因、开始/结束时间及资源峰值；每 job 最多一个 run | 主进程在调度前持久建 run/attempt，核心只写对应 run_manifest/文件；事件只更新当前 attempt，历史 attempt 供恢复与泄漏排查，不制造新 job |
| `command_log(command_id)` | op、可空 job_id、规范化请求 SHA256、预期 revision、完成响应、committed_at；同 ID 不同请求返回 `COMMAND_ID_REUSED`；任务删除后记录继续保留，job_id 外键设 `ON DELETE SET NULL` 或改为纯审计文本 | 与对应状态变更在**同一 SQLite 事务**提交；重复 IPC 返回原响应，不重复建 job、导出或删除 |
| `worker_lease(slot=1)` | job_id、run_id、attempt_id、instance_id、pid、process_start_token、acquired_at；唯一活动槽 | 调度前事务抢占；进程标识须含启动时间/等效 OS token，不能只凭可能复用的 PID；退出/重启按真实进程及 manifest 对账后释放 |
| `scheduler_state(singleton=1)` | next_queue_seq 单调递增且不因删除任务/重启归零；jobs.queue_seq 在非空时唯一，分配序号与进入 queued 同一事务 | 调度器只按 queued 且 queue_seq 最小的任务取槽；queued_at 只显示时间，重启保持队列顺序 |
| `model_installations(installation_id)` | pack_id/version、installed_root、catalog_sha256（release）、asset_manifest_sha256、asset_binding_sha256、ready、reason_code、last_verified_at、deleted_at；同一 `(pack_id,version,installed_root)` 唯一，已存在目录若 manifest/binding SHA 不同只能拒绝并要求新版本，不能覆盖行 | 安装就绪和物理路径的唯一索引；任务固定 installation_id。权重删除后可留不可运行的历史元数据供旧结果展示 |
| `model_downloads(download_id)` 与 `model_download_items(download_id,asset_id)` | 绑定完整已验签 catalog SHA、target_model_root、state/revision；逐文件 bytes_done/total、ETag、part_path、reason_code；同一包版本仅一条活动候选 | 下载器写候选/进度，主进程事务切根与安装；重启先复核磁盘，再投影组件进度，不能只信旧字节计数 |
| `app_settings(key)`、`export_history(export_id)` | 设置含模型目标根/默认安装 ID；导出含 job_id、目标绝对目录、三文件哈希、完成时间，只有完成后写行 | 设置从 bootstrap 指定的数据根加载；导出记录不改变 jobs.output_dir，失败/取消无成功历史 |

任务状态、当前 import_generation/run_attempt 与 `command_log` 同事务提交；磁盘与 SQLite 无共同事务时按“先写同卷暂存 → 校验 → 原子改名/manifest → SQLite 提交”顺序，启动时以已校验文件事实补提交或退回可修复状态。主进程只在取得 `worker_lease` 并持久写入 run.request 后 spawn；spawn 失败释放租约、记稳定原因，不能把 job 留在假 `running`。重启先获取单实例锁、迁移数据库、恢复/核对 `worker_lease`、导入暂存、模型候选和已提交结果，**再**调度队列；若旧 worker 仍在，先请求它安全停止并等到退出，不启动第二个 worker，再按 manifest 对账成完成/取消/中断。活动进程是否活着按 PID+启动 token 核对，睡眠期间不以心跳超时单独判死。模型默认版本切换、任务绑定和活动引用计数都由主进程在同一数据库内事务完成。 导出目录名含 `command_id`；若文件夹已原子提交而 SQLite `export_history/command_log` 尚未提交，重启或同命令重试先核对该目录三文件哈希，再补记成功；若内容不符则报冲突，不覆盖、不生成第二份副本。S0/S3 的故障注入须覆盖每个“文件已改名但 SQLite 未提交”切点。

## 6. 产品界面与交互契约

### 6.1 信息架构、导航与布局

主导航固定为：**任务**（/tasks）、**模型**（/models）、**设置**（/settings）。任务列表中的“新建任务”进入 /tasks/new；点击任务进入 /tasks/:job_id，处理中默认“进度”视图，完成后默认“结果”视图；结果内有“纪要 / 连续发言 / 逐段转写”三个同级选项。不存在独立的“历史”和“完成”主导航，以任务列表筛选显示。无效 job_id 显示“任务不存在或已删除”并返回任务列表；刷新或重启保留所选任务/结果视图，不改变任务状态。

桌面宽屏：左侧固定主导航，任务页主列；结果页左列为带时间的转写/纪要，右列为本地播放器与证据定位。窄窗口不隐藏任务主操作：导航折叠为可展开菜单，结果页音频控件置顶、正文在下；点击引用后焦点移至对应转写段并可返回原纪要条目。键盘可到达所有操作，状态不只靠颜色表达，屏幕阅读器能读出时间、说话人未知与处理警告；音频键盘播放/暂停、10 秒前后跳转。界面不把模型输出作为可信 HTML 执行。

### 6.2 屏幕合同

| 路由/页面 | 信息与主操作 | 空、错误及恢复 |
|---|---|---|
| /tasks 任务总览 | 顶部“新建任务”、模型状态小横幅（如“本机模型 3/5 个组件已校验，暂不能处理录音”，直达 /models）；列表按最近更新时间倒序，显示名称、时长、状态/阶段、创建时间、警告标记；筛选全部/待处理/处理中/已完成/失败；行菜单含查看、取消或删除。每条已完成任务另有可见按钮“打开原始结果文件夹” | 零任务展示“导入第一份录音”；筛选零结果保留筛选条件并给清除筛选；模型缺失横幅指明缺少数量，下载失败给“查看模型下载”；结果目录缺失时按钮给出“结果需修复”与任务详情入口；数据库不可读给“重试读取/打开诊断”而不显示虚构空列表 |
| /tasks/new 从已有音频新建 | 系统“选择音频文件”按钮与单文件拖入区；只读探测后显示文件名、源路径、格式、时长、大小、可用磁盘及导入后本机保存位置；标题可改，会议日期可选，双语纪要固定；点击“导入并创建任务”后进入 /tasks/:id 的导入进度，完成副本/哈希/复探测后自动 queued 或 waiting_for_models；细节见 §6.2.2 | 未选/被拒文件不创建 job；多文件/目录拖入拒绝并保留当前选择；超 60 分钟、2 GiB、多音轨、视频/损坏文件按核心只读探测拒绝；复制失败在任务详情重试；空间不足直达 /settings，返回后可保留本次选择 |
| /models 模型管理 | 单一官方模型包主卡及五个只读组件行：逐个说明用途、预计下载量/实际磁盘占用、下载状态与进度、来源/许可、完整本机路径；主卡显示整包版本/可用状态/合计、**当前下载目标模型根与目标卷空间**，提供“选择模型存储位置”及整包“下载模型”“更新模型”“删除模型”，下载时可“暂停/继续/重试下载”；路径可复制或在文件管理器中打开 | 首装未下载、预检空间不足、下载中空间变化、目标卷拔出、旧版在旧卷而新版在新卷、校验失败、清单失效等按 §6.2.1/§6.2.4 明示；401/403 不要求用户注册；删除确认不波及录音和结果 |
| /tasks/:id 进度 | 标题、音频和模型快照、队列顺位或当前阶段、已处理单位/总量（仅有真实计数时）、已用时间、最近一次更新时间、阶段列表、取消；关窗提示“任务继续在后台” | 阶段无细分时只显示阶段及不确定进度，不给假百分比/倒计时；中断时“继续处理”；不兼容时“用当前版本重新建任务”；故障保留错误码、可读说明、受影响文件和修复按钮 |
| /tasks/:id/result 结果 | 三个结果视图，默认“纪要”；上部明确“自动生成草稿，需核对原音”。纪要按摘要、议题、决定、待办、风险、待确认排序；每条引用可打开对应转写段并定位播放器；转写逐段展示绝对时间、匿名 speaker/未知/重叠及原文，点击时间跳播；结果工具栏有“打开原始结果文件夹”“复制原始路径”“导出三份 Markdown”，前两者指向受管原件、导出创建用户选定的副本，细节见 §6.2.3 | 无语音显示清楚的三文件空结果；文件/哈希损坏进入“结果需修复”，提供重新验证或用原音创建新任务；文件管理器打不开时保留路径可复制与重试；原音缺失时只读文本并说明原因；无有效引用的纪要不能作为完成结果 |
| /settings 设置与诊断 | 分开展示**模型根**与**应用/任务数据根**的实际绝对路径、卷、已用/可用空间；模型根可“选择模型存储位置”并链接 /models 预检，任务数据根仅首次创建任务及首次模型下载前可改；另有版本/平台/核心版本、隐私和下载网络说明、打开日志目录、导出**去内容化**诊断包与“检查安装完整性” | 诊断包预览字段后选择保存位置；模型根不可用或空间不足按 §6.2.4 给选择其他本机目录/恢复外接盘；已有任务或模型下载/安装记录时更换应用数据根仍为 P1，按钮禁用须说明原因，不能误称模型根也不可改 |

模型卡中的组件列表是信息，不是可选择控件。自动检测模型时主操作仍由用户发起。UI 只提供有效动作：例如“删除模型”被可继续执行的任务引用时可点击查看原因和受影响任务，不能把一个无说明的灰按钮留在界面。各状态允许动作、队列顺位和列表筛选以 §5.1.1 为准，详情交互以 §6.2.5 为准。

### 6.2.1 `/models` 页面层级、文案与状态

**阅读顺序与隐私说明：**标题“本机模型”及一句说明置顶：“录音、转写和纪要在这台电脑上处理。打开模型页可能联网检查版本清单；只有你点击下载、更新、继续下载或修复模型时，程序才会请求模型文件。模型文件保存在下方显示的本机目录。”这说明清单检查、用户触发的权重请求与本地处理的网络边界，不宣称电脑或第三方下载站点绝对安全。其下依次是**存储位置与空间预检**、整包状态卡、五个组件列表、下载说明。初次进入无模型时，状态卡说明“需要安装以下 5 个模型组件，全部就绪后才能处理录音”，并展示总预计下载量、目标卷还需写入/安全余量/当前可用；若清单未可信加载，不显示伪造的最新版本或可点击下载，说明正使用何时缓存的可信清单以及“重试检查”。下载/更新前在整包按钮旁再次说明会联网、预计流量和目标目录。任务页缺模型横幅直达此页；下载成功返回任务页时横幅、待模型任务和新建按钮状态须同步更新。

| 层级/模块 | 必须显示的内容与交互 | 数据与边界 |
|---|---|---|
| 存储位置与预检 | 显示“当前下载目标：<实际绝对路径>”“目标磁盘：<卷名>”“还需写入 / 安全余量 / 可用空间”及“选择模型存储位置”；首次下载前和每次更新/继续时状态明确为“空间充足/不足/无法检查” | 主进程按 §4.2 在目标卷实时测量；用户改变目标目录后重新预检，缺可信清单或目标卷不可用不得下载。当前已安装版本若仍在其他卷，按版本另示旧路径及占用 |
| 整包主卡 | 当前已装版本、待更新版本（若有）、`可运行/缺失/下载中/校验中/需修复`、已下/总预计下载字节、总实际占用、剩余所需空间；一个整包主操作，下载时可暂停/继续/重试；删除有二次确认 | 版本与组件身份来自已验签清单；“可运行”只来自核心 preflight.ready。更新时已装旧版与下载中新版分开展示，旧版仍可运行，不把新版进度混入旧版可用状态 |
| 五个组件行 | 固定按处理顺序显示“Silero VAD—识别语音片段”“SenseVoice INT8—语音转文字”“Qwen3 ForcedAligner 0.6B—文字对齐音频时间”“NVIDIA Nemotron-3-Diarization Q8_0—区分说话人/重叠”“Qwen3-4B Q4—生成纪要草稿”；每行有名称、用途、版本归属、预计下载大小、已验证的本地文件大小、`已下载/总字节`和状态文字/进度条、来源与许可入口 | 用途来自签名清单的 `components`；各组件大小由其完整 `files.bytes` 求和，同一文件只计一次。研发台账中的代表文件大小不得当作发布包完整大小。进度条附文字，屏幕阅读器可读；不得只用颜色区分状态 |
| 行内展开详情 | 显示该组件包含的所有运行时文件名、各文件大小/校验状态、来源域名和许可信息；提供“复制路径”“在文件管理器中打开” | 不提供组件选择、单独下载或手动替换。文件多于一个时显示共同根目录（若有）和每个文件的实际/计划路径；展开不改变下载状态 |
| 存储与路径 | 顶部显示当前选定的模型根；已安装组件显示该版本**实际存在的绝对路径**，即使已换下载目标根。正在下载的新版显示暂存目录与“校验通过后将安装到”的目标路径；未下载显示“尚无本地文件”及计划目标目录。路径可复制，目录存在时可打开 | 路径由主进程根据版本安装记录中的实际根、已验证 `pack_id/version` 和受限 `relative_path` 计算并检查，**不接受远端清单中的绝对路径**。开发源码模式的 `model_store/` 不作为发布版 UI 路径。路径不存在/无权限时“打开”不可用且给出原因与“重试检查” |
| 底部说明 | “安装包不包含模型权重；下载完成并通过校验后，断网仍可本机处理录音。”提供“查看模型来源与许可”“查看存储设置” | 只在已验证的整包 ready 后说“断网可处理”；下载请求本身会访问来源站点，录音/转写/纪要不得进入下载请求。用户可在 /settings 分别查看模型根与应用数据根，并按各自约束更改 |

**大小口径：**“预计下载量”是签名清单中每个直接下载文件的 `bytes` 总和；“已下载”计入当前可信 `.part` 长度及已校验文件，重试时可下降并说明原因；“本地已占用”由主进程实际读取正式版本目录和暂存目录的磁盘占用，分别显示，不能把压缩传输量等同于解包体积。所有数字同时给自动换算单位和精确字节数详情；本期直链文件按签名清单字节数计算进度，将来若支持无可信总量的传输工件，只显示已收字节与“不确定进度”，不显示百分比或预计剩余时间。组件传输完成但哈希/核心预检未过时显示“校验中/需修复”，绝不写“可运行”。

| 组件/整包情形 | 页面状态、下一动作及刷新后结果 |
|---|---|
| 首装未下载 | 五行均显示“未下载”和各自用途/预计大小/计划路径；主卡“缺失”，点击整包“下载模型”后出现每行独立进度，不要求用户选组件 |
| 下载中或暂停 | 当前行显示已下/总字节及百分比，未开始的行显示“等待下载”，已完成的行显示“校验通过”；主卡显示总进度。暂停/重开应用后从持久记录与文件复核进度；未能续传的文件说明“需重新下载此文件”，不重置其他已校验组件 |
| 校验中或部分失败 | 精确标出受影响组件/文件、原因与“重试下载”；主卡不显示 ready。网络错误保留可续传 `.part`，坏哈希只删坏暂存文件；无网络时提供安全返回任务页，待模型任务继续等待 |
| 已安装版本文件损坏 | 旧安装卡标“需修复”，列出受影响文件/实际目录、受阻任务数及“修复模型”；若当前无可用清单说明须先“重试检查清单”；按 §4.2 在暂存目录重取并验证**同版本同哈希**文件；修复时不把原版本显示为可运行，成功后恢复原安装 ID/相关任务，失败可重试或返回任务页查看既有结果 |
| 401/403 或签名清单失效 | 说明“当前模型来源/发布包不可用，请稍后重试检查”，不引导注册第三方网站；若旧版已 ready，明确“已装版本仍可离线使用”。无可用版本时禁启动任务，可返回任务页查看等待任务 |
| 更新中 | 已装旧版本卡保持“可运行”及旧路径；新版本五行各显示独立进度和新暂存/目标路径。新版本全部校验和 preflight 通过后，才切换新任务默认版本；旧版引用、路径与任务结果保持可见 |
| 删除或磁盘不足 | 删除对话框列出将删除的整包版本、实际卷/模型/暂存目录及释放空间估算，明确不删录音/纪要；引用中的版本给受影响任务入口并阻止删除。空间不足显示还需/当前可用字节与目标卷，主操作“选择模型存储位置”，次操作“查看存储/清理”，返回后重算 |

窄窗口按同一阅读顺序纵向排列，组件卡不隐藏名称、用途、状态或大小；长绝对路径可换行或横向滚动，并保留独立“复制路径”按钮。展开详情与主操作均可键盘操作；下载状态更新以可访问的状态文本通知，避免每个字节变化都抢占朗读焦点。组件行不含模型选择控件，也不允许用户从文件管理器打开的目录直接替换模型；若用户自行改动已装文件，下次预检会标记“需修复”。

### 6.2.2 `/tasks/new` 从已有音频新建任务

**本期唯一输入方式是导入已有文件。**用户可以先用手机录音、会议软件录音或其他工具取得音频，再通过操作系统把文件放到这台 PC 可访问的位置；本应用只读取用户明确选择的一份文件并复制到本机受管目录。页面不出现“开始录音”“麦克风”“实时翻译”“上传云端”等入口，不申请麦克风权限，也不连接手机或会议软件自动抓取音频。这里的“导入”指本机文件复制，不是网络上传。逐段转写保留中英文原话；固定的中英双语纪要在任务完成后生成，并非边录边译或逐句翻译。

| 页面模块/顺序 | 用户所见与操作 | 权威、校验和结果 |
|---|---|---|
| 标题与说明 | 标题“从已有音频创建任务”；说明“选择这台电脑上的录音文件，应用会保存一份本机副本用于离线处理。原文件不会修改。”有“返回任务”链接 | `/tasks/new` 是独立页面；返回前未提交的草稿无持久任务。已提交后总能从 `/tasks` 找到同一 job_id |
| 1. 选择文件 | 主按钮“选择音频文件”，旁边可拖入**一个**文件；选择后可“更换文件”。允许从本机硬盘或可读外接盘选取；目录、多文件拖入一次性拒绝，不偷偷取第一项 | 系统文件选择器只用于挑选，扩展名筛选仅帮助查找并有“所有文件”入口；真正准入由核心 `probe_input.v1` 按内容/流判断。支持旧 PRD §2.1 的六组音频容器/编码；M4A/MP4、WebM 只要实际含单一音频流且无视频流即可，不按后缀断言 |
| 2. 文件预览 | 选择后显示“正在检查文件”，成功时显示名称、完整来源路径、容器/编码、时长、文件大小和“将复制到本机应用数据目录”的位置；明确“检查通过只表示基本格式可读，完整解码在处理阶段继续验证” | 只读探测不创建 job、不下载模型、不写 run。无法读取、无音轨、多音轨、视频流、损坏/加密、时长 ≤0 或 >60 分钟、大小 >2 GiB 分别给稳定原因；拒绝时保留可更换入口，无成功任务 |
| 3. 任务信息 | “任务名称”为必填，默认去扩展名的文件名，用户可编辑；“会议日期（可选）”放在折叠的“补充会议信息”，默认留空，说明“只作为纪要背景，不改变音频时间轴” | 名称去首尾空白后 1–120 字符，控制字符拒绝；仅作显示字段，绝不拼入文件系统路径。用户尚未改名时更换文件会同步默认名称；手动改过则保留。日期只接受合法本地日历日期，未填传 `null`；本期 UI 不猜文件创建日期、会议时区或说话人数，`timezone=null`、说话人数自动估计 |
| 4. 输出与模型提示 | 只读显示“保留原语言逐段转写 + 连续发言稿 + 中英双语纪要草稿”；显示模型“可处理/尚缺 X 个组件”，缺模型时直达 `/models`，同时说明“仍可先创建任务，音频会在本机等待模型就绪”；显示导入副本、预计工作空间、可用磁盘 | `summary_lang=bilingual` 固定，不提供翻译/模型/说话人数选项。空间估算由 `probe_input.v1.estimated_work_bytes`、原文件大小及暂存安全余量合成；不足时主按钮不可提交，并链接 `/settings` 查看路径/释放空间。返回新建页后重新检查文件和空间 |
| 5. 提交与导入 | 主按钮“导入并创建任务”；点击后立即进入 `/tasks/:id`，显示“正在复制到本机：已复制/总字节”、目标目录、“取消导入”和“返回任务列表”。复制结束后显示“正在校验文件”；成功自动进入“排队中”或“等待模型” | 主进程持有一次性 `selection_id` 与规范化源路径，渲染进程只能提交 `selection_id`、名称、日期和 `command_id`，不能凭任意文本路径要求读取文件。主进程在提交前复核源文件状态和空间，事务创建 `importing`；分块复制到 job 私有暂存路径并计算哈希，比较源文件复制前后的标识/大小/修改时间，对副本再调用核心探测，原子提交输入文件与 SQLite 状态。任务只读受管副本，不依赖原件继续存在 |

**入口与状态矩阵：**未选文件时主按钮禁用并提示“先选择音频文件”；探测中显示忙碌状态且不能提交；探测拒绝时同页说明原因并提供“更换文件”；探测通过但模型缺失时仍可提交，随后任务为 `waiting_for_models`，/tasks/:id 的“查看模型”到 `/models`。导入过程失败（源被移走/修改、权限不足、复制或复探测失败、磁盘满）时任务变为 `import_failed`，详情页显示原因、已保留的标题/日期和“重试导入”“重新选择文件”“删除任务”；重试从头复制，不继续未知的半文件。用户取消导入时主进程停止复制、清理暂存并把任务标为 `cancelled`；关闭窗口不取消，重新打开可从任务列表找到进度。提交按钮连点、IPC 重发或应用恢复使用同一 `command_id` 只创建一个 job；用户之后主动再次导入同一音频可创建另一个独立任务。

**页面与实现边界：**选择阶段的 `selection_id` 只在当前应用会话有效；未点击提交而离开页面时，同一会话返回可保留草稿，应用退出后草稿丢弃且没有任务。文件路径仅由受限的主进程文件选择/拖入入口获得并在预览中展示；页面不允许输入任意路径字符串。核心 `probe_input.v1` 必须能在模型未下载时用安装包自带的 FFprobe 独立工作，不能在探测时创建 run、访问网络或调用麦克风；现有 CLI 尚无这个独立入口，属于 S0 需实现的能力。窄窗口保持“选择文件→预览→任务信息→输出/模型→提交”的顺序，错误焦点移到对应模块；拖放区也必须有等价的键盘“选择音频文件”按钮。复制进度以真实字节数为准，只有全部副本、哈希和复探测完成后才能标“导入完成”，不能把文件选择或初步探测显示为任务成功。

空间预检以当前数据目录所在卷为准：至少覆盖原文件的一份受管副本、`16 kHz × 单声道 × 16 bit` 规范化 WAV 的时长估算（约每秒 32,000 字节）和从 S1 代表性 60 分钟任务峰值实测确定并写入发行配置的工作/导出余量；模型下载/更新另按 §4.2 计。页面分别标“预计所需”和“当前可用”，估算不是处理成功保证，复制或解码时磁盘空间变化仍按 `import_failed`/任务失败处理。正式发行前必须固定余量值并在三平台低空间夹具验证，不由渲染进程随意设定。

### 6.2.3 已完成任务：打开原始结果文件夹

每条 `completed`、`completed_with_warnings`、`completed_no_speech` 任务在 `/tasks` 列表行都有可见按钮 **“打开原始结果文件夹”**；进入该任务的 `/tasks/:id/result` 后，工具栏保留同名按钮，并显示只读的完整绝对路径及“复制原始路径”。窄窗口把按钮放在任务卡状态/标题之后，不能仅藏在更多菜单里。点击按钮调用操作系统文件管理器，**直接打开该任务的原始输出目录**，让用户看到并自行复制 `meeting_transcript.md`、`meeting_readable_transcript.md`、`meeting_minutes.md` 三份文件；静音任务也有三份明确的空结果文件。动作不创建新文件、不移动文件、不修改任务或输出目录，也不自动打开 Markdown 内容。

原始目录以该任务持久的 `jobs.output_dir` 和核心 `run_manifest` 中已提交的 `output_dir` 为依据，两者必须一致；主进程规范化并确认路径仍处于应用用户数据根的该任务结果区域，检查目录和三份已提交文件存在、哈希与 manifest 一致，再交给操作系统打开。渲染进程只提交 `job_id`，不能传任意文件路径给打开命令。结果页的“复制原始路径”复制的也是主进程验证过的同一目录；列表与详情不分别猜路径。任务列表/详情刷新或应用重启后仍由持久任务记录读回同一地址。

“打开原始结果文件夹”与“导出三份 Markdown”并列，但语义不同：前者定位应用管理的**原件**，供用户在文件管理器中复制使用；后者经用户选择目标位置，创建独立的外部副本。结果页在路径旁提示“修改或删除原始文件可能使应用内结果需要修复；如需编辑，请先复制或导出。”若目录/文件缺失或哈希不符，任务进入 `repair_required`，原位置不伪装成可用结果，给“重新验证/以原音重新处理”及准确路径；若文件都有效但操作系统无法弹出文件管理器，保持完成状态，在原页显示“未能打开文件管理器”、可复制的原始路径和“重试打开”。打开失败不触发重新推理或重复导出。

### 6.2.4 模型存储位置与空间不足的交互

`/models` 首屏在下载按钮**之前**展示当前模型根的实际绝对路径、所在卷、该卷可用空间、签名清单计算的“还需写入”和安全余量、预检结果及“选择模型存储位置”。`/settings` 复用同一设置与预检结果，并将它与任务数据根分开展示。首次安装默认路径按 §5.2；用户无需先下载失败才可更换。点击选择按钮打开系统目录选择器，选定文件夹后先显示“新模型将保存到：<绝对路径>/<pack_id>/<version>”，并对权限、可写/重命名、卷类型和可用空间即时预检；用户确认后持久保存新的**后续下载目标根**，返回 `/models` 看到重新计算的数值。取消选择不改原设置。

| 情形 | 页面文案与动作 | 持久/后续结果 |
|---|---|---|
| 首次下载前空间不足 | “此磁盘还需 X，当前可用 Y；请选择有足够空间的本机位置”，主操作“选择模型存储位置”，次操作“查看存储/清理”；“下载模型”保持不可启动 | 不发文件请求、不创建假成功下载；选新卷且预检通过后按钮可用，已创建的待模型任务原样等待 |
| 下载中卷被其他程序占满 | 标出暂停的组件与已接收字节，提示“下载已暂停，模型文件仍保留”；提供“释放空间后继续”和“选择模型存储位置” | 当前候选版本的已验证文件/可续传 `.part` 保留；切换卷按 §4.2 转移暂存并续传，重启后仍显示真实目标根和进度 |
| 更新时新旧版本分居不同卷 | 已装旧版卡显示旧卷和“可运行”，新版卡显示新卷、空间预检及进度；路径旁说明“更换下载位置不会移动旧模型或释放旧磁盘空间” | 旧任务固定旧安装 ID；新版本全部校验后只给新任务使用；旧版无引用时可按其真实位置删除 |
| 目标路径不可写、为网络共享、安装目录或卷已拔出 | 指出路径和原因，给“重新连接磁盘”“选择其他位置”或返回模型页；不把路径问题写成模型源网络问题 | `MODEL_ROOT_INVALID/MODEL_VOLUME_MISSING`；该卷上已装版本暂不可用，相关未运行任务 blocked/waiting_for_models；不自动切换到其他同名目录，也不删除已有文件 |

下载按钮状态仅由主进程的签名清单、根路径与空间预检共同决定；渲染进程不能自行改模型根或计算 ready。空间数值按字节显示并辅以易读单位，选目录后、每次下载/更新/继续前及下载中按 §4.2 刷新。数据根与模型根处于不同卷时，下载预检只针对模型卷，任务导入/推理空间继续针对任务数据卷；界面分别标明，避免把两块磁盘的剩余空间相加。

### 6.2.5 任务详情、后台与状态动作

`/tasks/:id` 的固定阅读顺序为“任务名称/状态及原因 → 原音频快照与模型版本/实际路径 → 当前阶段或队列位置 → 阶段记录与警告 → 当前可用动作”。任务列表行点击标题进入该页；返回列表保持原筛选和滚动位置，刷新或从托盘打开仍定位同一 job_id。进度只显示核心事件或 manifest 中真实存在的处理单位；缺少总量时写“正在处理·耗时 X”而不显示百分比/预计剩余。订阅断开超过两次前台轮询周期时写“正在核对本机任务”，主进程重读 SQLite/manifest 后更新；不能凭无事件把 running 改成 failed。排队显示“前面还有 N 项”，N 只计 `queue_seq` 更小且仍为 queued 的任务，不把模型下载计入。

| 用户动作/起点 | 界面确认及主进程效果 | 刷新/失败后的下一步 |
|---|---|---|
| 点击窗口关闭按钮，当前有导入/下载/运行 | 首次显示“关闭窗口后任务与下载继续；要停止请在任务页取消或在菜单中退出应用”，可勾选不再提示；关闭只隐藏窗口，保留主进程、托盘/菜单栏和 worker | 托盘显示活动任务数和“打开 Timely Record/退出应用”；重新打开立即读回真实状态。窗口关闭不是取消或退出 |
| 菜单“退出应用”或系统退出快捷键 | 若有活动导入/下载/运行，显示“退出将暂停下载并中断当前处理；已完成文件和结果保留”，按钮“继续运行”“退出并停止”；确认后持久暂停下载；导入中的复制在块边界停止、清理临时副本并记 `import_failed`（下次可重试）；运行中的 worker 收到安全停止请求，最多等待 30 秒后按进程树处理，完成对账再释放单实例锁 | 有界超时未停时显示退出失败原因并可重试/强制结束，强制结束后下次启动对账为 `interrupted` 或按已提交结果恢复；无活动工作时直接退出 |
| `queued`/`running` 点击“取消任务” | 二次确认列出任务名称与“停止处理，不删除已导入录音”；写 `cancel_requested` 并阻止再调度，完成停止后 `cancelled` | 详情显示停止中，按钮不可重复提交；重启按持久取消请求对账；已完成任务不提供取消 |
| 任意非删除态点击“删除任务” | 二次确认列出受管录音、内部 run、三份原始结果的实际目录及“外部导出副本不会删除”；运行中先取消，再进入 `delete_pending`，成功从列表移除 | 清理失败保留任务行、目录与原因，详情“重试清理”；不能把半清理记录显示为空列表或完成任务 |
| `blocked/failed/interrupted/repair_required` 点击修复入口 | 详情按 §5.1.1 只显示该状态合法的“继续处理/重试阶段/查看模型/检查安装完整性/定位原音/重新验证/用原音重新处理”及具体阻断原因；新建任务时保留旧记录并用新 job_id | 前往 `/models`/`/settings` 时带 `return_to=/tasks/:id`；修复后返回同任务并重读 preflight/manifest。不可修复时可删除或返回列表，不把诊断当结果展示 |

### 6.2.6 结果阅读、定位与导出

结果页读取结果时通过 `results.getPage/getMinutes` 按已验证 manifest_revision 分页投影，长转写列表虚拟化；页切换、任务切换和窗口关闭取消未完成分页/音频 Range 请求。主进程不把整段原音或全量 JSON 作为 IPC 字符串/Blob 送入 renderer，播放器停止后释放本地协议流及旧任务订阅；同一页面只保留当前可见块和必要导航锚点，不能积累历次任务的转写数组。

结果页顶部同时显示任务名称、完成时间、原音频文件名与“自动生成草稿，需核对原音”；三个视图切换只改变阅读内容，不改变任务或文件。若历史任务所用权重已由用户删除，模型快照旁标“模型文件已删除，现有结果仍可阅读；再次处理需用当前版本新建任务”，不把它改成结果损坏。纪要的每条事实旁显示明确的来源段编号和时间；点击一条引用切到“逐段转写”，滚动并聚焦对应段，播放器跳到该段起点但**不自动播放**，用户点击播放才出声。“返回纪要”回到原条目和原滚动位置；有多个来源段时可逐个选择。逐段稿的时间按钮也只定位，不自动播放。播放时高亮所有与当前播放位置重叠的段；说话人未知、多人重叠和近似时间须有文字标签。连续发言块展示首末时间、匿名说话人、原文和全部来源段链接，点击链接使用同一定位规则。静音任务显示“未检测到语音”，三视图可切换并可打开三份原始 Markdown，不出现伪造引用或播放器自动开始。

点击“导出三份 Markdown”先打开系统目录选择器，预览将创建的**新文件夹绝对路径**、三份文件名、预计总字节及“选定目录可能由其他软件同步”；用户确认后主进程从已校验的原始结果复制到目标卷临时目录，逐文件核对大小/哈希，再原子改名为新目录。默认文件夹名由任务 ID、本次导出时间与 `command_id` 短后缀组成，确保同一命令重试指向同一目录；不使用可编辑标题直接拼路径；如目标同名则递增短序号并重新预览最终路径，用户可确认或取消；不可写、空间不足或原件损坏时保持对话框并给“更换位置/重试/取消”，不覆盖旧目录、不记录成功导出。成功时通知“已导出三份文件”，提供“打开导出文件夹”，SQLite `export_history` 记录本次目标路径和时间；刷新后原始结果路径仍指向应用管理的原件，导出历史仅作用户操作记录，不承诺跟踪外部副本被移动/删除后的状态。`/result` 的“打开原始结果文件夹”仍按 §6.2.3 打开**原件**，标签与导出副本不得混用。

### 6.2.7 设置与诊断的可执行范围

`/settings` 分为“本机存储”“安装完整性”“隐私与网络”“诊断”四块。模型根和应用数据根分别显示实际绝对路径、卷、可用空间和“打开位置”；模型根可随时按 §6.2.4 选择未来下载目标，应用数据根只在 §5.2 的首次使用条件内可改，禁用时解释已存在的任务或模型记录。点击“检查安装完整性”由主进程核对 engine_manifest、协议、运行单元和许可证文件，结果逐项标“正常/缺失/不兼容”；缺件时给“重新安装当前平台官方包”，不让用户输入 Python 路径或运行安装命令。检查不改任务或模型文件；复查通过后再预检相关任务并更新 blocked 状态。

诊断导出只允许主进程从**字段白名单**生成 ZIP：app/core/协议版本、平台架构、engine 文件哈希/校验结果、稳定 reason_code、去标识的阶段耗时与资源指标、模型包 ID/版本及组件状态。原始日志、任务标题、源/输出绝对路径、音频、转写、纪要、令牌、URL 查询参数及可反推用户目录的环境变量不进入 ZIP。页面先列出将导出的字段与大小，再由用户选择保存目录并预览最终绝对路径及“此目录可能由其他软件同步”的提示；取消不生成文件，失败可换目录重试。若“打开日志目录”会暴露原始本机日志，按钮旁明确“日志仅供本机查看，分享前请检查是否含私人路径”；日志不是诊断 ZIP 的来源或隐式附件。默认无遥测上传，诊断包只由用户主动保存和自行分享。

### 6.3 音频—文字与证据联动

转写视图以 `transcript.json` 为权威，连续发言视图以同一核心分组函数生成且列入 manifest 哈希的 `readable_blocks.v1.json` 为权威，不解析 Markdown：每段显示 start_ms/end_ms、原语言 text、speaker_status、seg_id；点击时间或段落令播放器跳到 start_ms 但不自动播放，播放时只高亮覆盖当前时间的段，不推断词级同步。近似块时间显示“时间位置约略”，多段重叠时高亮全部相关段；匿名 speaker 仅在该任务内有效。连续发言块按 `source_seg_ids` 保留源段链接，按 §3.3 校验每段恰出现一次且顺序与逐段转写一致；纪要 claim 的 segment_ids 点击后打开逐段视图并将原 claim 返回锚点留在导航历史中。

播放器优先通过主进程验证的只读本地协议流读取任务受管原音；不支持浏览器解码的输入使用核心已生成的 canonical.wav 只读播放副本。若两者均缺失，文本仍可打开但“播放/跳转”不可用。核心导出的三份 Markdown 仍是用户可携带成果；UI 从已校验 JSON 投影段、发言块和纪要证据链接，不解析 Markdown 来制造链接。对内容使用文本节点/安全渲染，拒绝本地模型输出中的脚本和外链自动加载；Electron 渲染器使用 contextIsolation、sandbox、受限 IPC 和本地协议。[Electron 安全建议](https://www.electronjs.org/docs/latest/tutorial/security)。

“定位原音”修复只接受用户通过文件选择器重新指定的本地文件；主进程先核对录音 SHA256 与任务快照，匹配才复制回受管目录。匹配失败保留任务文本与原诊断，提示选择正确原件或以新录音创建新任务。

## 7. 模块—数据投影与所有权合同

此表覆盖所有实际展示的核心模块；“不适用”均说明了实际生产路径。UI 从主进程获得只读 ViewModel，不能自行扫描文件、判定模型可用或改写核心结果。

| ID/用户目的 | 生产输入 → 交付输出 | 接收/持久权威 | UI 投影字段与缺失处理 | 责任人及验证 |
|---|---|---|---|---|
| M1 模型准备：知道装了什么、放在哪里、能否开工 | 发布者批准的完整文件、用途文案、授权和哈希 → signed model_catalog.v1；用户选择本机模型根 | 主进程验签并按 pack_id/version/实际根存逐文件下载及安装记录，生成同一份 asset_manifest.v1 并核对 engine 随包 asset_binding.v1；核心 preflight.v1 是就绪权威，目标卷空间由主进程检测 | /models 的 component_id/name/purpose、预计字节、实际占用、逐组件进度/状态、版本实际/计划路径、当前下载目标根、所需/可用空间、ready、reason_code；清单/卷失效保留可信旧记录并给修复 | 发布工程/桌面端；C15 首装空间不足、换卷/断线/拔盘、逐组件哈希与路径读回 |
| M2 从已有音频新建：安全导入与排队 | 用户通过系统选择器/单文件拖入 → 主进程 `selection_id`；核心只读 probe_input.v1 → 预览；用户提交 → 受管副本 | 主进程唯一持有源路径，以 `command_id` 创建 importing；每次导入有独立 import_generation，复制/哈希/复探测后只有当前 generation 可原子提交 jobs/job_id/input；SQLite jobs 保存导入与输入快照 | /tasks/new 的 file_name、duration_ms、bytes、format、disk_required、model_status；/tasks/:id 的 copied_bytes/status/next_action；不可探测同页拒绝，复制失败详情页重试 | 桌面端/核心；模型缺失仍可导入、源文件移动后用受管副本处理、导入中断重启读回 |
| M3 任务列表和进度：知道现在发生什么 | 经安装记录与 engine 锁定的 run.request.v1、run.event.v1 与核心 run_manifest.v2 | SQLite jobs.status/revision/queue_seq、runs/run_attempts 与唯一 lease；核心 manifest 管阶段和已提交文件；启动对账 | /tasks 与 /tasks/:id 的 status、queue_position、stage、unit_done/total、warnings、next_action；事件断流显示“正在核对”，不假报完成 | 桌面端/核心；杀进程重启、重复事件和已导出未提交夹具 |
| M4 音频与转写：回听原话 | 受管录音 → 核心 canonical.wav、transcript.v1 | 音频文件与 transcript.json 由核心写；主进程验证 manifest hash 后只读 | /result 按 manifest_revision 分页的 segments[id,start_ms,end_ms,text,speaker_status,flags] 和受限本地协议 audio_local_url；音频缺失降为可读文本 | 核心/桌面端；点击段时间与播放器 currentTime、缺音频验收 |
| M5 连续发言：便于阅读 | transcript.v1 → meeting_readable_transcript.md 和 readable_blocks.v1.json | 核心渲染规则及文件哈希 | /result 的 blocks、source_seg_ids、时间/说话人；源段不全则结果修复，不静默展示 | 核心/桌面端；来源 ID 覆盖且每段恰一次 |
| M6 纪要：可追证据 | transcript.v1 → minutes.v1、meeting_minutes.md | 核心校验 claim_id/segment_ids 并提交；人工复核由用户负责 | /result 的 sections、claim_texts、owner/due_date、source_seg_ids、review_required；无效引用阻断完成 | 核心/桌面端；点击引用跳正确 seg_id，缺字段显式“未提及” |
| M7 结果导出：带走三份文件 | 三份已提交 Markdown、manifest → 用户选择的目标卷新目录 | 原 task 目录不变；主进程按三文件哈希复制/原子改名，SQLite 记录导出时间和目标路径，外部副本不是结果权威 | /result 成功通知、打开**导出副本**目录；失败可换位置/重试/取消，原文件保留 | 桌面端；C16 离线导出、同名冲突、磁盘满及隐私提示 |
| M8 原始结果定位：直接使用生成文件 | 已完成任务的 jobs.output_dir、核心 manifest.output_dir 和三份已提交 Markdown | 主进程核对任务/manifest 路径、目录边界与三文件哈希，再调用操作系统文件管理器；不生成副本 | /tasks 每条完成行与 /result 的“打开原始结果文件夹”；详情显示/复制同一绝对路径；目录缺失进入修复，系统打开失败保留路径可复制 | 桌面端；C14 实际文件管理器打开、三文件可见、重启同路径与失败恢复 |
| M9 设置与诊断：检查本机安装且自主导出排障信息 | engine_manifest/运行单元、SQLite 设置、主进程去标识阶段/资源指标 → 安装检查结果及字段白名单诊断 ZIP | 主进程核对哈希/协议，设置和路径由 SQLite/系统卷探测给出；诊断 ZIP 为用户主动生成的副本 | /settings 分列模型/任务数据根、engine 项目状态、网络说明与诊断字段预览；缺件给官方重装入口，不能自动变成任务成功 | 桌面端；C17 缺件、路径变更限制、诊断包内容检查与保存失败 |

为使每个模块的交接边界可机械检查，下面按相同 ID 细分生产与读取路径。M2 的探测输出是运行时输入，不假装由模型目录生产；M7 的导出文件由桌面端从核心已提交文件确定性复制，不反向修改核心结果；M9 的诊断字段由本机安装状态和去标识指标生产，不从原始日志或会议内容读取。

| ID/强度 | 离线生产输入 | 生产者交付与产品接收合同 | 持久/运行权威 | 投影与界面消费 | 缺失、现状和修复 oracle |
|---|---|---|---|---|---|
| M1 必须 | 发布者审核的固定 revision、逐文件 SHA/许可及签名组件用途文案；用户通过系统选择器选本机目标根 | signed model_catalog.v1 的 pack.components/files → 主进程验签、schema/min_app_version/路径与组件归属校验；空间预检 → model_downloads/items 持久进度；preflight.v1 再验证可运行性 | 每版本 model_installations.installed_root/asset_manifest_sha256/asset_binding_sha256、候选 target_model_root、逐文件记录及核心 preflight.ready；主进程按实际卷计算绝对路径/容量 | models.view{download_target_root,volume,bytes_required,reserve_bytes,bytes_available,installed_version,candidate_version,components[{id,name,purpose,expected_bytes,downloaded_bytes,installed_bytes,state,actual_path,staging_path,planned_path,source,license,reason_code}],pack_ready} → /models 与 /settings；缺值显示未知而非 0 | 清单缺失保留已验旧包；目标卷不足/拔出给换位置或重连，旧安装路径保留；现状仅有开发模型锁，无产品清单；发布工程/桌面端需 C1/C6/C12/C15 |
| M2 必须 | 已有音频来自系统文件选择器/单文件拖入；应用内录音不适用 | 主进程 selection_id → 核心 probe_input.v1 独立只读探测 → 主进程 create_job(command_id) 创建 importing、复制/哈希/复探测、原子提交受管副本 | 未提交草稿仅内存；提交后 SQLite jobs.status/import_generation、import_attempts、input_managed_path/hash/size 与受管原音是权威；源路径仅供显示/导入失败重试 | tasks.new{file,duration,bytes,format,disk_required,model_status} → /tasks/new；tasks.detail{import_status,copied_bytes,total_bytes,reason_code,next_action} → /tasks/:id | 探测失败同页更换；复制/复探测失败同 job 重试或删除；当前 CLI 只在正式 run 探测，需 S0 独立入口、S3 C3/C13 真实 UI 读回 |
| M3 必须 | 运行时任务命令和核心事件；离线模型内容生产链在此不适用 | run.request.v1 → 核心；run.event.v1/manifest.v2 → 主进程幂等接收、对账 | SQLite jobs.queue_seq/runs/run_attempts/worker_lease/scheduler_state；manifest 的 stage/artifact_hashes、engine/config/binding/model 输入快照 | tasks.list/detail{status,queue_position,stage,unit_done,total,next_action} → /tasks 与详情 | 事件缺失重读 manifest；当前无产品队列，需 S3/S4 的 C4/C5/C23 |
| M4 必须 | 核心从 jobs 受管录音推理 | transcript.v1/canonical.wav → 主进程按 manifest 哈希读；不接受 UI 构造的 segment | 核心 transcript.json、受管原音或 canonical.wav | result.segments 分页/audio_local_url → 逐段视图及可取消 Range 播放器 | 音频缺失禁播；当前 JSON/Markdown 已有但无 UI，需 C7 |
| M5 必须 | transcript.v1 的 seg_id/时间/speaker | meeting_readable_transcript.md、readable_blocks.v1.json 与 source_seg_ids → 主进程核对 manifest 哈希、顺序和全量覆盖 | 核心规则及已提交的 Markdown/内部 JSON | result.blocks/source_seg_ids → 连续发言视图 | 来源不全阻断结果；当前核心只有 Markdown 分组，需在 S0 增版本化 JSON，S3 做 UI C7/C8 |
| M6 必须 | transcript.v1 与本地 LLM 候选 | minutes.v1/meeting_minutes.md → 核心验证引用后原子提交，主进程校验哈希 | 核心 minutes.json/manifest | result.sections/claims/segment_ids → 纪要及证据跳转 | 无效引用阻断完成；核心已有，需 UI C7/人工支持性评审 |
| M7 条件性（任务完成后） | 核心已提交三文件与 manifest；诊断包由 M9 独立生产 | 主进程 export(job_id,target_dir) → 哈希核对后三文件副本，原子提交新目录 | 核心文件是结果权威；SQLite export_history 仅记录成功动作 | export.status/path → /result 成功通知与打开副本；取消/失败仍在原页 | 失败保留原结果、不覆盖目标；当前无 GUI 导出，S3 需 C16 |
| M8 条件性（已完成结果） | 核心原子提交的三份 Markdown、run_manifest.output_dir 与 SQLite jobs.output_dir；离线模型生产链在此不适用 | 主进程 open_original_results(job_id) → 路径一致/目录边界/文件哈希检查 → OS 文件管理器打开；路径不会由渲染进程提供 | 核心 manifest/文件哈希为产物事实，jobs.output_dir 为任务索引；打开动作不改变任务/文件 | tasks.list/detail{original_output_dir,open_original_results_available,reason_code} → /tasks 行按钮与 /result 工具栏/复制路径 | 缺目录或哈希错 → repair_required；仅 OS 打开失败 → 保留完成态并给路径复制/重试；当前无 GUI，S3 需 C14 |
| M9 必须（设置与诊断） | 本机 engine 清单与文件、SQLite 设置、主进程去标识指标；会议内容生产链在此不适用 | 主进程 check_installation() → 逐项哈希/协议结果；export_diagnostics(target) → 白名单 ZIP | engine_manifest 是安装身份权威；SQLite 保存路径设置；ZIP 为临时导出副本 | settings.view{model_root,data_root,volume,engine_status,reason_code,diagnostic_fields} → /settings；缺项给重装/换位置，不伪造正常 | 当前无桌面 UI；S3/S4 需 C17 实际缺件、设置限制、字段白名单与取消/失败读回 |

## 8. P0/P1 需求、可执行验收与门槛

| ID | 优先级 | 需求和验收 oracle |
|---|---|---|
| P0-1 | 必须 | 在干净 Windows x64、macOS x64/arm64 上以官方包安装/启动；无开发工具和网络时能打开 UI；无模型时只显示可修复缺失状态，不崩溃。安装包内 core、desktop-inference、Nemotron 原生运行器、FFmpeg/ffprobe、llama.cpp 及其动态库完整，安装/升级不丢用户数据。 |
| P0-2 | 必须 | 用户点击整包下载前，/models 明示默认或自选模型根、目标卷所需/可用空间，并按 §4.2 预检；不足可在 UI 选另一处本机位置且不发文件请求。下载中空间变化暂停并保留进度，可迁移候选暂存到新卷续传；已装旧版/旧任务路径不变。签名清单取得本期 Nemotron 固定版本，分段下载与校验五组件全部运行时文件；每行展示签名用途、完整大小、独立持久进度/状态及实际或计划的绝对路径，重启读回与文件一致；可复制路径、对存在目录可打开。断线续传、坏哈希拒绝、旧版更新失败保留；无人登录任何第三方网站。发布前完成五组件逐文件权利、匿名可达和哈希审查；三平台各跑一次真实下载及 C15 换卷验收；catalog 的 JSON Schema 只校验字段形状，签名、版本递增、路径冲突、URL/跳转白名单及文件闭包必须由主进程的语义校验器另行实现。 |
| P0-3 | 必须 | 模型未 ready 时创建的任务保留在 waiting_for_models 且无法启动 worker；ready 后由队列自动运行，开始前再预检；推理断网且无非授权出站请求。 |
| P0-4 | 必须 | GUI 选择合法单音轨 15 分钟录音后，在本机完成三份文档、内部 readable_blocks.v1.json、manifest 与哈希；任务详情可读，音频点击段定位、纪要引用跳源段。每条已完成任务在列表和结果页都有“打开原始结果文件夹”，实际弹出 OS 文件管理器并定位到包含三份 Markdown 原件的持久输出目录；路径可在详情复制，刷新后仍一致；缺失来源不得显示 completed。 |
| P0-5 | 必须 | 导入错误、磁盘不足、下载失败、推理异常、关闭窗口、明确退出、睡眠/唤醒、强杀、重开、取消、删除均有持久状态与可操作恢复；固定 `max_active_runs=1`、所有推理任务同优先级并按持久 queue_seq 先进先出；重试/恢复重新入队尾，重开不重复启动；睡眠后不凭超时误报失败。 |
| P0-6 | 必须 | 旧 CLI 的独立测试入口与旧 run 读回仍通过；本期 Nemotron 配置可用独立 CLI 测试；开发 UI 使用显式 .venv-demo 源码入口、desktop-python 子单元与受控的 Nemotron 原生运行器完成真实纵切；发行 UI 使用锁定 engine 发行物完成同一契约。桌面任务不要求 shell、Python、JRE、FFmpeg 或 conda 系统安装；Windows 原生执行端到端实际音频。 |
| P0-7 | 必须 | 下载权利链、运行器许可证及平台包签名/公证或签名策略通过发布审查；未通过不公开分发该平台/模型包。 |
| P0-8 | 必须 | 新建任务只接收用户选择的已有单音轨音频：系统选择器或单文件拖入 → 无模型也能只读探测 → 预览/拒绝 → 用户点击“导入并创建任务” → 持久 `importing` 与本机副本 → `queued/waiting_for_models`。未提交不产生 job；导入中断/取消/重复提交/源文件变化有 §5.1、§6.2.2 的真实 UI 与 SQLite/磁盘读回。应用无麦克风权限、录音或实时翻译入口。 |
| P0-9 | 必须 | 启动、推理、播放与结果阅读不发清单、权重或用户内容请求；进入 /models 才可检查签名清单元数据，模型文件只由用户明确触发下载/更新/继续/修复。/settings 可检查安装闭包且诊断 ZIP 只含 §6.2.7 白名单字段；完成任务导出经目标路径预览/同步风险提示后只生成哈希一致的新目录，失败不覆盖。C16/C17 实机 UI、文件、SQLite 和网络观测通过。 |
| P0-10 | 必须 | §3.7 对象身份、引用与状态只能有一个权威；导入重试不接受旧 generation 回调，运行重试不接受旧 attempt 事件，模型删除/修复须等最后一个真实读者退出。§3.8 的音频分块、流式进程输出、进程树退出、文件/下载流关闭、线程上限、订阅/播放器释放及去内容化有界日志通过 C21/C22。15/60 分钟任务、取消、失败和反复切页后资源占用须符合 §10.1 已登记阈值；资源不足/超限不得假报完成、无限重试或遗留孤儿进程。 |
| P1-1 | 后续 | Linux x64 包和该平台原生依赖矩阵；不把 macOS/Windows 冻结包复制过去。 |
| P1-2 | 后续 | 手工修订、说话人命名与词表；修订保存为独立人工层，原始转写及引用不覆盖。 |
| P1-3 | 后续 | 已有任务数据根迁移、已安装模型版本跨卷迁移、跨机导入/备份、便携 ZIP；各自有重启/版本兼容验收。本期改变模型下载目标根只影响后续下载，并安全转移进行中的候选暂存。 |
| P1-4 | 后续评估 | 同一模型组合在最低支持硬件完成串行与双并行的真实任务对照；只有按 §5.1.2 的吞吐、内存/交换、故障恢复及多槽租约门槛证明收益后，才考虑把 `max_active_runs` 升至 2，并另行决定是否向用户开放最大并行数设置与任务优先级调整。本期没有该设置或行为。 |
| P2-1 | 未来 | 手机向自己的 PC 提交任务、设备配对与远程状态；本期无手机 App/协议服务。 |

P0-4 的**发布质量门槛**沿用旧 PRD 对纪要“无依据事实率不高于 5%、关键决定/待办召回不低于 80%、人工可用性均分至少 4/5”的预设；需在中文/英文/混说各至少 8 份独立录音上报告 CER/WER、说话人错误和引文支持性，至少两名评审对有分歧样本仲裁。ASR 绝对门槛、目标硬件处理时长和安装包大小仍是发布前需固定的产品假设，不能查看最终评测结果后回填阈值。开始工程纵切不依赖这些数值；公开宣称质量达标依赖它们。

## 9. 代表性场景账本与负面状态

每个场景都从真实 UI 入口开始，验收读取 SQLite、核心 manifest、用户目录和最终 UI；一张截图或一个成功退出码不足以证明完成。

| 场景 | 用户路径和跨界动作 | 期望持久结果/反证 |
|---|---|---|
| C1 首装且无模型 | 安装 → /tasks 显示缺模型 → /models 看五组件用途、预计大小和计划本机路径，点击整包下载 → 清单验签、逐组件进度、文件校验和核心 preflight → /tasks/new 选择**已有**音频并预览，点击“导入并创建任务” → /tasks/:id 先看本机复制/排队，再看处理与 /result 阅读导出 | 无第三方账号；五组件均显示已装实际路径且模型 ready；原文件不改、受管副本哈希可读；SQLite completed 与 manifest 三文件哈希一致；断网重启后仍能回读 |
| C2 模型缺失或网络不通 | /tasks/new 可先选择并导入已有音频 → waiting_for_models → /models 下载失败/重试 | 没有 worker/run 误启动；已复制的受管音频保留；联网或改好网络后点击继续下载并自动排队 |
| C3 输入拒绝 | /tasks/new 选 61 分钟、多音轨、视频、损坏或大于 2 GiB 文件；另拖入目录或同时拖两份文件 | 同页指出具体拒绝原因并给“更换文件”；未提交时 SQLite 无 job、无受管副本/run；原文件不改，旧选择不被悄悄替换 |
| C13 新建任务的导入与恢复 | 在模型缺失时选有效文件并预览；双击提交；复制中关闭窗口/重开；分别模拟源被移走或改写、磁盘在复制中耗尽、复探测失败，并在失败详情页重试或重新选取；再单独模拟主动取消并从任务列表新建 | 同一 command_id 只创建一个 job；真实复制字节/状态能读回；完成受管副本后 waiting_for_models，模型 ready 后自动排队；失败为 import_failed、临时文件清理且不启动 worker，标题/日期保留；取消为 cancelled；源文件再次移动不影响已提交副本 |
| C14 打开原始结果文件夹 | 分别在 completed、completed_with_warnings、completed_no_speech 的任务列表行点击“打开原始结果文件夹”，在结果页再次点击并复制路径；重启后重复；另模拟目录丢失、单文件哈希错和 OS 文件管理器打开失败 | 文件管理器定位到该 job 的原始输出目录，三份 Markdown 文件可见、可由用户复制，路径与 jobs.output_dir/manifest 一致；不创建导出副本或改变状态。缺失/损坏进 repair_required；仅 OS 打开失败保持完成态并显示路径/重试，不打开其他任务目录 |
| C15 模型空间与位置 | 干净机默认模型卷空间不足：进入 /models 查看默认绝对路径、还需/余量/可用字节并点击下载；选择另一足量本机卷重试。下载一半时使目标卷变满，再换卷；旧版可运行时更新到新卷并拔出新卷、重连；重启应用 | 不足时无模型文件请求、无 ready；新位置预检通过后完整下载，半途转移保留已验证文件；强 ETag/Range 有效时保留可续传字节，否则该未完成文件从零重下且 UI 明示；旧版仍在原卷/旧任务绑定不变，新版路径按安装记录读回；拔盘阻断依赖该卷的新任务，重连后哈希预检恢复，不自动回退其他目录 |
| C16 结果导出与网络边界 | 已完成任务在 /result 选本地目录导出并打开**副本**；另选可能同步的目录、已有同名目录、只读目录、空间不足目录，分别取消/重试；监测未打开 /models 时启动与推理网络 | UI 预览目标绝对路径及同步风险；成功只在新目录出现三份哈希一致文件并有 export_history，原始目录/状态不变；失败/取消无成功历史、无覆盖或部分可见目录；启动及推理不发清单/模型/内容请求 |
| C17 设置与诊断 | 首次使用前把应用数据根改到另一内置卷并重启，另试外接盘/网络共享；创建任务/开始下载后再尝试；移除 engine 内一个运行单元，在 /settings 检查完整性并导出诊断；选择不可写诊断目录后重试 | bootstrap 指针和新根空库重启可读回，外接/网络目标拒绝；已有任务或模型记录时数据根按钮说明禁用而模型根仍可改；缺件仅提示重装官方包，相关任务 blocked；ZIP 只有白名单字段，无路径/标题/音频/转写/原始日志/令牌；取消和保存失败不冒充成功 |
| C18 已装模型损坏修复 | 有绑定旧版本的 blocked 任务时改坏一文件；/models 查看文件与受阻任务，点击修复；模拟清单过期、修复中断、同哈希文件恢复，重启 | 损坏安装不 ready，过期清单不发文件请求；中断时旧损坏目录及诊断保留，重新修复成功后同 installation_id/hash 通过核心 preflight，原 blocked 任务回队列；不自动换成其他模型版本 |
| C4 长任务与重启 | 15/60 分钟录音运行中关闭窗口、再打开；分别测试睡眠/唤醒、明确退出应用、强制结束应用并重开；在任务详情点击继续 | 关窗口且应用仍运行时 worker 继续；睡眠时不凭旧时间戳误报失败，唤醒后按进程/manifest 对账；明确退出按 suspend 请求安全点停止并记 interrupted，强杀后按实际记录为 interrupted；已提交阶段校验后复用，未提交阶段重算；仅一个有效 worker，重开可读同一任务 |
| C5 取消与删除 | 在 importing、queued、running、completed 分别尝试取消/删除；运行时先请求取消；删除时模拟文件被占用并重启 | 取消请求持久，worker 停后为 cancelled；完成任务无取消动作；`delete_pending` 保留任务行和重试清理入口直到受管副本/run/结果清净，不删用户另行导出的目录；模型活动引用随终态释放，重启后无幽灵任务 |
| C6 更新中断 | 已有可用模型包时点击更新，在其中一个组件下载中断网或模拟哈希错，重启应用并看旧/新两版路径 | 旧包及其任务继续可用；新版仅受影响行显示错误和重试，其他已验证组件保留；新包未 ready；继续后完整校验并只给新任务使用，旧任务可读回 |
| C12 模型透明度与路径 | 首装进入 /models，查看五行用途和大小；下载至中途暂停/重启，复制一行暂存路径并在文件管理器打开；完成后复制正式绝对路径并与磁盘文件核对；再自行改坏一个已装文件并重开 | 五行状态/已接收字节与签名清单、model_download_items、真实文件一致；暂存和正式路径有明确标签；传输 100% 但未校验时不显示可运行；坏文件标“需修复”且整包不 ready；点击修复后按 §4.2 暂存校验并替换同哈希版本；隐私文案准确说明清单检查/下载可能联网而推理离线 |
| C7 证据阅读 | 完成任务打开纪要，点一条决定引用，确认仅定位而未自动播放，再主动播放并返回纪要原条目；切连续发言、点每块来源段，再切逐段稿 | 所见文本与 transcript/minutes/readable_blocks JSON 一致，发言块来源 `seg_id` 恰覆盖逐段稿；speaker 未知/重叠、近似时间戳可见；无原音时文本仍可读且播放禁用 |
| C8 静音与损坏产物 | 导入静音文件；另故意改坏一个已完成 Markdown，在 /result 点击“重新验证”，再用原音新建任务 | 静音有三份明确空文档且不伪造引用；坏哈希进入 repair_required，不继续显示可信完成；重验不能凭按钮恢复成功，重新处理产生新 job_id，旧诊断/目录保留 |
| C9 历史与升级 | 软件升级后打开旧双文件 Demo run 和旧三文件任务，再建新任务 | 旧 Demo run 不被自动导入任务库；独立 CLI 可读回；已登记旧任务按原契约读回，迁移前数据库备份可恢复；旧 worker 未退出时安装不能覆盖；升级后原 engine SHA 缺失的非终态任务变 blocked/ENGINE_INCOMPATIBLE，不能换新 core 续跑，用户可由受管原音创建新 job；旧软件读到新库仅只读提示 |
| C19 协议和路径拒绝 | 在 source/release 各让主进程调用四个固定 CLI 入口；故意传未知 schema_version、缺字段、错误 pack/binding SHA、越界 model_root、非法 JSONL/重复 seq、旧 revision、重复 command_id 的不同内容 | 不启动 worker 或停止呈现错误进度；返回稳定 reason_code；SQLite 和已提交结果不变；事件缺口后按 manifest 恢复，完全相同 command_id 返回原响应且只有一次副作用；旧 CLI 独立命令仍可用 |
| C20 下载与安装提交切点 | 本地 HTTPS/HTTP 故障夹具模拟错签名/回滚序号、未批准重定向、无强 ETag、Range 返回 200 或错 Content-Range、429/5xx、哈希错、目录软链接；在文件已改名而数据库未提交处强杀并重开 | 不发生未批准请求或目录越界；无可靠续传身份的当前文件从零重下；已验文件保留；未提交版本不 ready；重启按 asset_manifest、binding、逐文件哈希和核心 preflight 补提交或保留候选诊断，旧可用版本与任务不变 |
| C21 页面与领域身份隔离 | 同一 job 导入失败后重试并让旧复制回调延迟返回；运行中取消再重试并让旧 attempt 事件延迟到达；反复在 `/tasks`、`/models`、`/result` 间切换，播放/暂停/拖动音频 20 次，删除/修复正在读取的模型 | 旧 generation/attempt 不覆盖当前状态或文件；模型操作等待实际 reader 退出并给受影响任务提示；页面退出后无旧订阅、定时器、音频句柄或后台回调；结果仍由 manifest/SQLite 读回，旧模型文件不被误删 |
| C22 资源压力和释放 | 每平台最低目标 RAM 机器先做 2 次预热，再连续跑 10 次短音频、2 次 15 分钟与 1 次 60 分钟任务；其间注入持续超长 stdout/stderr、子进程卡死、下载中断、导入取消、磁盘满、强杀与重启，记录主进程/core/子单元 RSS、线程、句柄/FD、进程树和暂存大小 | §10.1 的稳态/峰值门槛通过；结束后无任务后代进程、活动下载流或仍被占用的临时目录，模型/结果可重新打开或删除；stdout/日志有界且无音频正文/绝对路径；超预算任务有稳定失败码与可继续/新建/导出诊断入口，已提交检查点和旧结果保留 |
| C23 队列容量与公平性 | 在模型 ready 时依次导入 A、B、C 三份录音；A 运行中创建 D，关闭/重开窗口及强杀应用；另让 E/F 在模型缺失时先创建、模型就绪后批量入队；使 B 阻断后修复、A 中断后手动继续，并尝试从设置或环境变量放大运行槽 | 任一时刻最多一个真实 core 进程树；初次可运行任务按持久 queue_seq 排序，E/F 按 created_at/job_id 入队，已有 queued 不被插队；B 修复和 A 继续时取得新序号排到当前队尾；运行任务不被抢占，重启保持原 queued 顺序，UI 的前置任务数与 SQLite 一致；用户无并发/优先级控件，环境变量不能提升上限 |
| C10 干净平台包 | 各目标 OS/架构干净虚拟机或实体机安装精确发行物，不预装 Python/Node/JRE/FFmpeg/conda/模型 | 打开、下载、推理、播放、导出、重启全部通过；记录 OS、CPU、RAM、磁盘、安装包/模型大小与实测耗时 |
| C11 源码联调与发行同契约 | Nemotron 适配完成后，从 apps 开发命令启动 UI，对同一录音分别用独立 CLI 与 source EngineResolver 运行**同一 Nemotron 配置**；再在干净机以 release EngineResolver 跑同一契约 | 开发模式不需构建 engine；两模式请求/事件/schema、config_id、asset_binding 与 asset_manifest SHA、模型 SHA、三文件及 readback 一致；故意移走 .venv-demo、desktop-python 或 Nemotron 运行器时只报缺环境，不回退系统 Python/旧 speaker 模型 |

| 稳定原因码 | 用户所见与受影响对象 | 屏幕上的修复/退出 | 保留与限制 |
|---|---|---|---|
| MODEL_MISSING / MODEL_CORRUPT | 未安装包缺组件，或已安装版本的文件/哈希损坏；显示受影响版本与任务 | 未安装时 /models “下载模型/继续下载”；已安装损坏时“修复模型”按 §4.2 同哈希重取；/tasks/:id 给原版本修复入口 | 录音和已完成结果保留；没有 ready 不启动 |
| MODEL_BINDING_MISMATCH / DEV_MODEL_ASSET_MISSING | engine 绑定与签名资产集合不等，或源码视图缺必需文件；显示具体组件与受影响版本 | /models 查看详情；开发环境按缺件清单补齐本机研发资产并重建只读视图 | 不拿旧 speaker 或其他版本文件补位；release 的 binding 不得由下载清单改写 |
| MODEL_CATALOG_INVALID / MODEL_SOURCE_UNAVAILABLE | 清单签名/版本不对或源站不可达 | /models “重试检查”，可返回任务列表 | 已验证的旧包可继续离线用；不安装未验清单 |
| MODEL_ACCESS_REQUIRED | 当前来源返回 401/403 | /models 显示“当前包发布异常”，可重试检查；发布团队更换为免登录资源 | 不要求用户注册；无可用旧包时无法开始新处理 |
| DISK_INSUFFICIENT / OUTPUT_NOT_WRITABLE | 指明受影响卷、还需/余量/可用空间及路径；若录音复制中才耗尽则标 import_failed，若模型下载中耗尽则暂停该候选版本 | 模型页“选择模型存储位置/清理/继续下载”，任务数据不足时 /settings 查看存储并回 /tasks/new 或 /tasks/:id 重试导入 | 模型已校验文件与可续传块、原任务按校验结果保留；不足时不发新模型文件请求，不删用户文件 |
| MODEL_ROOT_INVALID / MODEL_VOLUME_MISSING | 指明所选模型根不可写、卷不在或路径不合规；列出受影响安装版本和任务 | /models 或 /settings “重新连接磁盘/选择模型存储位置”；重连后“重试检查” | 旧版本/任务绑定不改，不自动回退同名目录或联网重下；未就绪版本不能启动新任务 |
| INPUT_INVALID / INPUT_NO_AUDIO / INPUT_VIDEO_STREAM / INPUT_TOO_LONG / INPUT_TOO_LARGE / INPUT_MULTIPLE_AUDIO_STREAMS / INPUT_DURATION_INVALID | 被选文件和探测拒绝原因 | /tasks/new “更换文件”；无模型时探测仍可用 | 原文件不改；提交前拒绝不创建 job/run；只读预览不宣称完整解码通过 |
| INPUT_SOURCE_CHANGED / INPUT_COPY_FAILED / INPUT_REPROBE_FAILED | 具体源路径、导入阶段及受影响 job_id | /tasks/:id 的“重试导入/重新选择文件/删除任务”；若当前源仍可用，重试会从头复制并复探测 | `import_failed` 与标题/日期持久保留；临时副本清理，worker 不启动；原文件不改 |
| RUN_FAILED / WORKER_MISSING / ENGINE_MISSING / ENGINE_INCOMPATIBLE / RESUME_MISMATCH | 阶段、运行单元/协议版本、受影响任务 ID | /tasks/:id “重试阶段”或“用当前版本重新建任务”；发行包缺运行单元时 /settings “检查安装完整性”并提示重新安装官方包 | 原 run 只读保存；不同模型/代码不混用，旧记录可删；开发模式专用 DEV_CORE_ENV_MISSING 指向项目虚拟环境，不回退系统 Python |
| RESOURCE_INSUFFICIENT / WORKER_RESOURCE_EXHAUSTED / WORKER_PROTOCOL_INVALID | 显示受影响任务、阶段、所需/可用 RAM 或资源超限类别；不能泄露原始模型输出 | /tasks/:id “关闭其他程序后重试/用当前版本重新建任务”；/settings “导出诊断”；内存不足时不启动 worker | `blocked` 或 `failed` 的持久原因可读回；已提交检查点和原音保留，未确认进程树退出不得再调度；协议超限不把部分输出当结果 |
| RESULT_CORRUPT / RESULT_FOLDER_MISSING / AUDIO_MISSING | 具体缺文件、哈希、原始输出目录或原音 | /result “重新验证/用原音重新处理”；仅缺音频时可阅读文本并“定位原音” | 结果目录/文件失效进 repair_required，不把坏文件标完成；无可用音频则禁播 |
| RESULT_FOLDER_OPEN_FAILED | 三文件有效但系统文件管理器未能打开，显示该任务原始绝对路径 | /tasks 或 /result 保留“重试打开”；/result 可“复制原始路径”后手动定位 | 任务仍是已完成，不重算、不导出、不跳到其他任务目录 |
| CANCEL_PENDING / DELETE_PENDING | 当前停止/清理阶段 | /tasks/:id 显示等待，结束后返回列表 | 禁止并发启动或再次删除；重启继续对账 |
| MODEL_CATALOG_EXPIRED / MODEL_REPAIR_FAILED | 说明清单过期或同哈希修复未能通过，列出版本、文件与是否保留暂存 | /models “重试检查清单/修复模型”；无有效清单时仅允许查看结果和等待发布者恢复，不能执行未经批准的文件请求 | 原安装记录/失败诊断保留；相关任务 blocked，不自动换版 |
| EXPORT_TARGET_EXISTS / EXPORT_TARGET_UNWRITABLE / EXPORT_SPACE_INSUFFICIENT | 导出新目录的目标路径、冲突/权限/目标卷余量 | /result 重新预览新序号目录、选择其他位置、重试或取消 | 原始三文件与任务状态不变，失败无 export_history 成功行 |
| DATA_ROOT_LOCKED / DIAGNOSTIC_EXPORT_FAILED | 当前根路径与禁改原因，或诊断 ZIP 保存目标及失败原因 | /settings 首次使用前选择内置卷；已有记录只能保持原数据根，后续迁移属 P1；诊断可换位置重试/取消 | bootstrap 指针失败回滚；诊断失败无成功文件，不上传或附带原始日志 |
| COMMAND_ID_REUSED / INVALID_STATE | 同一命令 ID 携带了不同请求，或动作不符合当前状态 | 刷新状态后由新用户动作生成新 command_id，按允许的按钮重试 | 不沿用旧命令造成第二次副作用；任务与文件不变 |
| CONFLICT / TASK_NOT_FOUND | 当前任务 revision 或 ID 已变化 | 刷新当前任务或返回 /tasks | 幂等命令不重复执行；不显示过期操作成功 |

## 10. 验证计划、运营指标与发布门槛

### 10.1 测试层与可观察证据

| 能力/风险 | 最低验证层 | 通过证据 |
|---|---|---|
| 清单、下载、空间与版本安全 | 单元 + 本地 HTTP/卷空间故障注入 + 三平台真实 UI/文件源读回 | 错签名/路径越界/401/429/断线/坏哈希均无法激活；C15 默认根、目标卷空间公式、无请求阻断、换卷、暂存转移及拔盘恢复与 SQLite/磁盘一致；C18 损坏版本同哈希修复、过期清单阻断和任务恢复通过；每组件名称/用途/字节/状态/路径与清单一致；C12 可复制/打开实际目录并经核心 preflight |
| 已有音频导入与新建任务 | 核心独立 probe 契约 + 主进程文件/SQLite 故障注入 + 真实 UI 纵切 | C3/C13：无模型仍能探测，拒绝文件不建 job；提交后单 command_id 仅一 job，真实复制/哈希/复探测后可排队，源移动后仍处理副本；中途磁盘满/源变化/取消/重启有持久可恢复状态，无麦克风或上传请求 |
| 协议与 IPC 边界 | source/release CLI 合同测试 + 主进程 IPC/路径故障注入 | C19：四个固定 argv 返回预期 schema/退出码；输入选择令牌不能被任意路径代替；未知 schema、路径越界、SHA 不符和重复不同请求无副作用；事件断流以 manifest 对账，旧 CLI 回归保持 |
| 队列、取消和恢复 | SQLite/worker 集成 + 真实 UI 纵切 | C4–C6/C23 的关窗、睡眠/唤醒、明确退出、强杀、重启、重复命令、取消/删除 pending 均能对账；§5.1.1 状态和筛选一致，状态不与磁盘相矛盾 |
| 原音—文字—纪要 | 核心契约测试 + UI 真实音频测试 + 人工听审 | 逐段来源 ID/时间合法、发言块来源 ID 恰好覆盖逐段稿、引用存在、三文档和发言块 JSON 哈希一致；人工核实代表性 2 人/重叠/中英混说段 |
| 完成任务原始结果定位 | 主进程路径/哈希检查 + 三平台真实 UI 与 OS 文件管理器纵切 | C14：三个完成终态的列表按钮和结果页按钮均打开同一 job 的原始目录、三份 Markdown 可见且可复制；复制路径/重启读回一致；缺失/损坏和 OS 打开失败按不同状态修复 |
| 结果导出与设置诊断 | 真实 UI、目标卷/SQLite 读回与诊断 ZIP 字段检查 | C16/C17：取消/同名/只读/磁盘满不产生成功副本；导出成功三文件哈希与原件一致，export_history 只记成功；缺 engine 明示重装，ZIP 无私有字段 |
| 安装闭包 | 每个目标 OS/架构干净机实测 | 从未装依赖的环境走 C1/C10；离线安装软件可打开，模型下载后断网跑完整任务；无 PATH/Homebrew/开发机缓存依赖 |
| 双模式调用与构建闭包 | 核心独立 CLI + apps source 纵切 + 锁定 engine/release 纵切 | C11：开发调用实际项目解释器，发行调用 extraResources 的 core；两者从同一请求读到同一三文件契约与 asset manifest/binding，冻结包含桌面推理子单元及所需库；缺件不回退系统 Python 或旧 speaker |
| 下载器语义与安装提交 | 本地故障服务器 + 文件/SQLite 断点注入 + 目标平台真实源抽样 | C20：强 ETag/Range/Content-Range、URL 跳转白名单、签名序号、同版冲突、路径与目录边界均可拒绝；文件改名到 DB 提交的每个切点重启可对账；已安装旧版始终可用 |
| 领域身份与资源释放 | 主进程/核心/原生子单元的真实纵切 + OS 进程/线程/句柄观测 + UI 反复操作与故障注入 | C21/C22：旧 import_generation/attempt_id 回调被拒；正在读取的模型不可被修复/删除；子进程树退出后才释放租约；页面订阅、音频请求与下载流可取消；产品日志和 JSONL 有界且不含私人内容。每平台最低硬件先预热 2 次，再连续 10 次短任务，任务结束 30 秒后采样：主进程与 renderer 的 RSS 相对第 3 次不持续上涨超过 `max(64 MiB, 第 3 次 RSS 的 10%)`，句柄/FD 不超过第 3 次 +16，线程不超过第 3 次 +4；无活动任务子进程或无主下载流。另测 2 次 15 分钟和 1 次 60 分钟峰值，必须低于 S1 **在测试前**按最低支持 RAM 登记的进程私有内存预算，且不得触发 OS OOM/强制回收。已知固定池须逐项列明且数量不随任务增长；超出任一值不发布，先复现和修复再复测 |
| 模型法律与质量 | 发布负责人保存逐文件许可证/许可链；两位评审按旧评测协议复核 | 发布清单每个文件有权利记录，评测集与阈值预登记、质量报告可重算；不由下载可用性推断授权 |
| 隐私与安全 | 网络观测、IPC/Markdown 注入、诊断包审查及 /models 文案核对 | 推理期间无非授权出站；录音/结果/路径未进入下载请求和诊断包；/models 明示用户主动下载/更新会联网及模型实际本机位置，不把已收文件误报为可运行；诊断 ZIP 仅含 §6.2.7 字段白名单，用户导出到可同步目录前有提示；模型文本不能执行脚本或访问任意本地文件 |

四问实施就绪核对：

| P0 组 | 接受判据 | 权威上下文 | 最小验证 | 安全切片与恢复 |
|---|---|---|---|---|
| P0-1/P0-6 安装与核心 | C10/C11 真机干净安装、双模式同契约、旧 CLI 回归 | 本文目标架构、现有 run/CLI 契约、engine.lock/manifest | 三平台真实 15 分钟录音、无开发环境；源码与冻结两模式比对 | S0→S1；失败不发布平台包，旧 CLI 可继续 |
| P0-2/P0-3 模型 | 清单验签、目标卷空间预检/自选根/跨卷暂存转移、逐文件哈希、逐组件真实进度/用途/大小/路径、核心 ready、断网推理；最终获批配置可匿名取得且有逐文件权利记录 | signed catalog.components/files + SQLite model_downloads/items/installations + 主进程实际卷容量/路径 + 核心 preflight + 逐文件权利记录 | C1/C2/C6/C12/C15/C18、故障注入、三平台真实匿名下载/换卷/拔盘及发布审查 | S2；不足时无文件请求，切换失败保留旧暂存/旧包与任务，权利未过不发布 |
| P0-8 已有音频导入 | 仅文件选择/单文件拖入；只读预览不建任务；提交后复制/哈希/复探测、导入失败修复与重启读回；无麦克风/实时翻译 | 旧 PRD §2.1 输入边界 + 本文 §5.1/§6.2.2 + 核心 probe_input.v1 + 主进程 SQLite/受管副本 | C3/C13：UI→IPC→主进程→核心探测→SQLite/文件→刷新读回，含拒绝、断盘、重复命令与取消 | S0 交付独立探测；S3 交付单任务导入；失败保留原文件、清理临时副本并允许同 job 重试 |
| P0-4 结果 | 三文件/manifest/JSON（含发言块来源覆盖）/音频引用读回一致；每条完成任务可从列表和结果页打开三文件原始目录 | 核心产物 schema、jobs.output_dir + manifest.output_dir 一致性与目录边界，UI 只消费已校验结果 | C1/C7/C8/C14/C16 的真实 UI→主进程→OS 文件管理器/文件读回；含来源段、缺失、打开失败及导出副本 | S3；失败保留原音、run 和诊断，不把原目录当导出副本 |
| P0-5 长任务 | 固定一个运行槽、持久 queue_seq FIFO、不抢占、重试/恢复入队尾；状态、租约、进程树与磁盘对账；取消/删除无幽灵任务 | SQLite 任务权威 + 核心 manifest 阶段权威 | C4/C5/C6/C23 关窗、睡眠/唤醒、明确退出、强杀、重复动作、重启和 pending 状态读回 | S4；故障暂停新任务，已完成结果可读 |
| P0-9 隐私、导出与诊断 | C16/C17：内容处理无出站、目录同步风险可见、外部副本原子导出、诊断只含字段白名单 | §1.2/§6.2.6–6.2.7、原始三文件哈希、engine_manifest、SQLite export_history | 网络观测 + UI→主进程→目标目录/ZIP→刷新读回，含取消/只读目录/缺件 | S3；失败不改原结果或任务状态，缺件阻断运行但保留结果 |
| P0-10 身份与资源 | C21/C22 的旧回调不写新状态、模型读者保护、内存/线程/句柄/子进程归零和有界日志 | §3.7–3.8 对象所有权，§5.3 jobs/import_attempts/runs/run_attempts/lease，OS 资源计数与核心 manifest | 三平台最低硬件真实 UI/worker 重复任务、页面播放、故障注入，采样阈值及诊断白名单如上 | A0 定协议上限与分块；A2 下载流；A3 UI/播放；A4 恢复；A5 最低硬件压力门槛，失败停调度保留结果 |
| P0-7 发布责任 | 固定文件许可、签名、公证和质量报告齐全 | 模型权利记录、平台发行物、预登记评测协议 | 人工法律/产品审查 + C10/质量报告 | S5；不通过则对应模型包/平台不公开 |

成功指标按本地、用户自愿分享的测试记录统计，不默认遥测上传：首次安装到三文件可读的完成率、首次模型下载成功率、**有效文件导入完成率与失败后同任务恢复率**、任务成功/恢复率、每 15 分钟音频的总耗时、进程私有内存/RSS 峰值、任务后句柄/FD/线程与孤儿进程数、暂存/日志残留字节、包大小、人工认为纪要可用的比例。私测目标：三平台的**全部**干净机发行物通过安装闭包；代表性测试任务 100% 无假完成/丢失；下载故障恢复夹具 100% 不损坏旧包。体验阈值（例如 15 分钟录音处理时限及用户可接受安装包大小）在首轮真机/PC 基准与 5–10 名目标用户试用后固定，再决定公开发布；不能使用现有 Intel Mac 单样本外推 Windows 或 Apple Silicon。

### 10.2 发布包与兼容矩阵

| 发行物 | 包内必须有 | 发布前必须证明 |
|---|---|---|
| Windows x64 每用户安装器 | Electron UI/主进程、原生 SQLite 模块、锁定 core + desktop-inference、Nemotron 原生运行器、FFmpeg/FFprobe、llama.cpp 及 VC 运行库、若采用 Job Object 所需的随包原生绑定/辅助程序；无权重 | 无管理员手工配置；干净机可启动、下载、断网运行；所有 DLL 可解析；签名/系统信誉策略检查 |
| macOS x64 DMG | 同架构的 UI、锁定 core + desktop-inference、Nemotron 原生运行器及其依赖；无权重 | Intel Mac 干净用户安装与公证验证；旧开发机 .venv/deps_store 不在查找路径 |
| macOS arm64 DMG | arm64 构建的同一组件集合；无权重 | Apple Silicon 实机干净安装、推理与播放；不以 Rosetta 当作默认依赖 |

Windows/macOS 的最低系统版本、最低 RAM、实际磁盘需求和每平台支持的音频容器，由目标机基准实测后写入发行说明和清单 min_app_version。模型包缺失不等于安装失败：应用必须正常打开并提供明确下载入口；启动不联网，进入模型页才检查清单元数据，下载/更新/继续/修复须由用户明确触发。下载完成但任一原生推理依赖缺失则属于**发布失败**，不得让用户自行安装补丁。

本期**不提供应用内自动升级，也不在用户数据根复制旧 engine 实施双版本并行**。用户手动安装新版前须退出旧应用；安装器/应用在可控范围内检测仍运行的主进程或 worker 并提示先退出，不能在活动工作进程上覆盖 engine。新版首次启动先备份 SQLite，按明确的 `schema_version` 顺序事务迁移并验证旧完成结果；升级失败回滚数据库指针并以只读错误页保留原数据。已完成旧任务继续按其原 manifest/文件读回，不因模型权重删除而丢文档。未完成任务只有在**完全相同的 engine_manifest SHA、config/binding、asset manifest、输入与模型哈希**仍可取得时才允许同 run 续跑；若安装器已替换 engine，改为 `blocked/ENGINE_INCOMPATIBLE`，详情显示旧版本和“用当前版本重新建任务”，从仍在的受管原音创建新 job_id，不抹去旧 run 或自动改绑。`waiting_for_models` 尚未绑定旧 engine 的任务按新版本兼容包重新评估并保持原音。回滚旧软件只有数据库版本可读时才开放写入；否则只读提示安装兼容版本，禁止用旧代码改写新库。S4/C9 须真实验证升级前运行/排队/完成三类记录、安装中断和回退读回。

## 11. 实施切片、原型决策与开放问题

### 11.1 可独立验收的切片

| 切片 | 真正交付的纵向结果 | 验收与回退 |
|---|---|---|
| S0 核心可移植接口 | CLI 的可配置目录、**无需模型的只读 probe_input.v1**、readable_blocks.v1 结构化输出、结构化预检/事件、Windows import 修正；apps source EngineResolver 直连两套项目环境；旧命令/旧 run 可用 | 旧测试、C3 的无模型/拒绝输入探测、既有录音的发言块 JSON/Markdown 来源段一致性、C11 的 macOS 实际录音与 Windows 小音频命令通过；新接口可关闭，不影响旧 CLI |
| S0a Nemotron 全链路打通 | 在 `timely_record` 加入 NeMo-Speech.cpp 本地 speaker 适配器，登记新的 `config_id`，转换重叠/未知说话人到现有产物协议；独立 CLI 跑通五组件全链路 | Q8 文件哈希与匿名获取、短音频及 15 分钟无网运行、speaker_turns.json/三文件/manifest 读回、耗时/RAM 记录；失败则不进入 S1/S3 的 Nemotron 发行纵切，不改用旧配置冒充通过 |
| S1 发行 engine 纵切 | Mac x64/arm64、Windows x64 各有不含模型的 core、desktop-inference、Nemotron 原生运行器及 FFmpeg/llama 工具，apps 按 engine.lock 整合 | 三平台干净机先由测试人员离线放入经哈希核对的内部模型包，验证短音频、15 分钟真实录音与 C11 双模式契约；此时只证明 engine 闭包，C10 的用户匿名下载留 S2/S5；构建清单确认无旧 speaker 权重或自动回退依赖；失败保留开发 CLI，不对外发布 |
| S2 模型管理纵切 | 一张真实模型页到签名清单、默认/自选模型根、目标卷空间预检、五组件元数据/逐文件进度、跨卷暂存转移、实际路径/占用、下载、哈希、preflight、删除/更新 | C1/C2/C6/C12/C15/C18：UI 动作经主进程到 SQLite/真实卷/文件，重启读回；不足时无文件请求、换卷不改旧任务安装 ID、拔盘后显式阻断；无 mock 成功；任何模型权利问题使公开清单保持停用 |
| S3 单任务与证据阅读 | 从已有音频选择/预览 → 本机副本导入与持久任务 → 后台执行 → 三结果阅读/播放/打开原始目录/导出；/settings 安装检查和白名单诊断，真实 SQLite 与 worker | C1/C3/C7/C8/C13/C14/C16/C17 通过；OS 文件管理器打开真实原始目录，绝非模拟成功；可隐藏在私测通道，旧 CLI 不变 |
| S4 多任务与故障恢复 | §5.1.2 的固定单运行槽和 queue_seq FIFO、取消、重启对账、升级兼容、存储清理及 §5.1.1 状态筛选 | C4–C6、C9、C23 通过；失败时暂停公开扩量，保留已完成结果 |
| S5 发布候选 | 签名、公证、许可、质量与干净机门槛 | C10 和质量报告满足预登记门槛；任一平台失败则该平台不发布，其余已通过平台可单独发布 |

**Prototype decision：**

| 字段 | 本期决定 |
|---|---|
| 决定与问题 | 用低保真流程/纸面分镜解决从已有音频选择、拒绝、复制失败到任务详情的连续性及窄窗口层级；另用隔离的可交互 `/models` 原型检验五行信息、默认/自选模型根、空间不足换卷、旧/新版本路径和失败后的下一动作 |
| 工件与场景 | 流程分镜覆盖 /tasks、/tasks/new、/tasks/:id、/result 的 C1/C3/C5/C7/C8/C13/C14/C16；`/models` 与 /settings 隔离原型覆盖 C1/C2/C6/C12/C15/C17/C18 的首装、默认路径/空间预检、选择新卷、下载中暂停/换卷、旧版可用且新版在新卷、拔盘、长路径及窄窗口 |
| 数据模式 | 静态/合成示例数据，与正式应用隔离，显著标“原型、无真实下载或持久任务”；不连接生产模型源或伪装为真实安装成功 |
| 能证明什么 | 导航、标签、信息层级、组件行和不同版本的可理解性、键盘/窄窗口交互；不能证明真实下载、路径存在、持久状态、播放、推理或删除 |
| 时间盒与决策记录 | 流程分镜最多两小时，隔离模型/设置交互样例最多一个工作日；只解答入口、信息层级、失败下一步与窄窗口可理解性，超时未决项记录责任人并转真实纵切。评审后把选择的标签/布局/状态动作回写 §5–6，记录被放弃的交互及原因；原型不得自行增加生产入口 |
| 停止与退出 | 两位项目相关人员能从无模型入口走通 C1/C2/C3/C7/C12/C13/C15，准确说出当前模型目标卷、还缺多少空间、如何换位置、旧版为何仍在旧卷、何时联网及下一动作；结论和修改回写本 PRD 屏幕合同 |
| 覆盖记录 | `/tasks/new` 的空态/有效预览/拒绝/无模型/导入中/导入失败：C1/C3/C13 分镜；取消/删除 pending 与结果修复：C5/C8 分镜；排队位置、等待模型和重试回队尾文案：C23 分镜；完成任务列表按钮、结果工具栏/路径与文件夹缺失/导出提示：C14/C16 分镜；模型五行正常/失败：C1/C2/C12；旧版与新版并存：C6；空间不足/选卷/拔盘：C15；安装缺件/诊断字段：C17；损坏修复：C18；长路径/窄窗口：C12/C13/C14/C15/C16。真实容量测量、跨卷暂存转移、拔盘读回分配给 S2 实际纵切，复制/结果定位/导出/诊断分配给 S3，取消删除持久恢复分配给 S4；C21 的页面切换/播放资源释放、C22 的长任务压力和 C23 的真实 FIFO 顺序只由真实纵切及 SQLite/OS 计数证明，不用原型截图替代 |
| 后续真实证据 | S2/S3 用真实 UI→主进程→SQLite→worker/文件→刷新读回的纵切验收；A3/A4 另按 C21/C22 观察订阅/句柄/进程树；不建立模拟成功 API |

### 11.2 开放问题与阻塞归属

| 问题/责任人 | 影响与关闭标准 | 可先做的范围 |
|---|---|---|
| **逐文件权利与匿名下载（发布负责人/必要时权利方）**：SenseVoice 转换件、Nemotron Q8、Qwen 量化件、ForcedAligner 和 NeMo-Speech.cpp 运行器各自允许什么分发方式？五组件能否匿名下载？ | 保存 license/访问条件/来源与可审计结论；不明确则取得书面许可。未经通过不把该配置放入对外清单，不把团队 token 交给客户端 | S0/S0a/S1 可做内部验证；公开 S2/S5 不可过门 |
| **本期模型质量与时间定位（产品/评测）**：Nemotron-3 Q8 全链路能否在中文/英文/混说、多人和重叠语音上达到用户可用结果？ | 先完成 S0a 短音频与 15 分钟端到端，再做预登记的 24 份独立样本及人工说话人与纪要复核，按 §4.1.2–4.1.4 的绝对指标验收，冻结唯一 config_id；未通过则阻断公开发布并重新决策 | S0a/S3 可用明确“内部配置”验证流程；公开 S5 只接受获批配置 |
| **Windows/macOS 版本与硬件下限（发布工程）**：实际 worker 能否在各架构稳定加载 native 库并满足用户等待时间？ | S1/C10 实测后固定 OS、CPU、RAM、磁盘与包大小；C22 的进程私有内存预算须在压力测试前登记，低于最低 RAM 扣除系统保留空间，不能只看构建成功或测试后回填阈值 | Mac x64 本地接口与 UI 骨架可先做 |
| **免费源站可靠性（发布工程）**：HF/GitHub 匿名下载能否覆盖目标地区和初期下载量？ | 三地区/网络环境真实下载、断线续传、429/403 测试；若目标用户可用性不足，决定合法镜像/付费分发预算后再公开扩量 | 签名清单与下载器故障注入可先做 |
| **压缩来源与逐组件进度（发布工程/模型负责人）**：SenseVoice 等来源若只提供归档，正式清单怎样给出可核验的传输字节、解包后文件闭包与合法来源？ | 公开 S2 前取得合法逐文件 URL，或升级清单版本定义压缩工件、解包清单、传输/安装大小及逐文件哈希；UI 的五行进度和大小经真实下载核对，不用研发代表文件代替 | S2 可先用直接文件来源与本地 HTTP 故障夹具实现通用组件投影；压缩来源闭包未解决不得发布该模型包 |
| **首发日期和是否支持 Windows 10（产品）** | 未给定硬截止；在 S1 后基于可用性与安全维护成本固定系统版本 | 架构与 Windows 11 x64 纵切不受影响 |

### 11.3 实施就绪结论

本稿已把 **A0 的核心协议与无模型探测**收敛到可立即编码和验证；A0a 的 Nemotron 全链路、A1 的发行 engine、A2 的模型管理、A3 的单任务/结果/设置及 A4 的队列恢复已有切片合同与可观察验收，但必须按 §11.4 的前置条件逐卡推进。A2 的下载机制可先用合法本地故障夹具独立编码，公开模型包仍另过发布门槛。**文档就绪不等于功能完成**。`probe_input.v1`、`readable_blocks.v1.json`、Nemotron 适配器、主进程模型/任务队列、UI 和三平台包均尚未实现或验收；S0a 的权重及全链路实测也未完成。S2 的机制可用本地夹具先做，**公开模型包**仍被五组件全部文件权利链、合法匿名来源和压缩工件合同阻断。**S5 公开发布尚未就绪**，还须跨平台运行单元冻结、绝对质量/性能门槛和干净机真实任务通过。不得把模型公开可下载、Electron 窗口可启动、或一台 Intel Mac 的旧 Demo 输出当成发布验收。

### 11.4 Vibecoding 施工卡与交接规则

每次只接一张施工卡；先读取 §0 的权威、对应的 §3–6 合同与 §9 场景，再改代码。产物提交时附**改动文件、实际命令、退出码、可复核的 JSON/SQLite/文件路径、未通过项**；不能写“已实现”却只给窗口截图。`timely_record_apps` 目前是空目录，以下模块名是新建时的**责任边界**：主进程 EngineResolver、ModelManager、JobManager、SQLite Repository、受限 preload 与只读 renderer；允许改文件名，但不允许把主进程权限转给 renderer。新增版本化 schema/夹具进仓库，真实权重、开发模型视图、私钥、用户录音和 `.local-dev-data` 不进仓库。涉及项目 Python 的命令从 `timely_record/` 根以 `./.venv-demo/bin/python` 执行；ForcedAligner 环境用 `./deps_store/desktop-python/bin/python`；模型下载环境仅用于下载，不能充当推理或打包环境。

| 施工卡/前置 | 本卡必须落地的代码与数据 | 完成 oracle、故障反证和下一卡门槛 |
|---|---|---|
| A0 协议骨架；无模型亦可做 | 在核心加入四个 §3.3 固定 CLI 入口及其版本化 JSON schema；修正 Windows `resource` 可选导入；无模型只读 probe；`readable_blocks.v1.json` 与 Markdown 同源。保留旧 CLI 和旧 `schema_version=1.0` run 读取分支。建立 `asset_binding.v1`/`asset_manifest.v1` schema、source EngineResolver 与仅开发使用的视图生成器；产品 CLI 输出改流式有界 JSONL，旧 `command()` 的全量 PIPE/原始日志不得进入产品路径；视图缺件须失败，不能调用旧 speaker。 | 从 `timely_record/` 运行 `./.venv-demo/bin/python -m unittest discover -s tests -v`；用无模型文件夹验证 probe 返回 `accepted` 而不创建 run，用坏 schema 验证 exit 2；旧 CLI 回归通过。A0 允许因缺 Nemotron 权重而无法完成真实新配置 preflight，但不能报告 ready。 |
| A0a Nemotron；依赖 A0 和**本机已有并核对的 Q8 文件** | 实现新 config_id 的绑定字面路径、NeMo-Speech.cpp 适配、speaker turns 转换与 run_manifest.v2；用文件打开追踪确定五组件完整资产闭包，冻结 binding 和完整 source asset manifest；产品音频路径按 §3.8 分块，不把整段 WAV 同时放入多个模型数组。只在新配置读取版本目录，旧配置继续走旧路径。 | 独立 CLI 对短音频和 15 分钟录音全链路运行，记录实际模型 SHA、输出三文件/JSON/hash、时间/RAM；断网仍通过。当前 Q8 文件与适配器缺失时本卡保持未完成，禁止以旧 speaker 的成功输出替代。 |
| A1 engine 包；依赖 A0a | 各目标 OS/架构用指定环境冻结 core 和 desktop-inference，加入 Nemotron/FFmpeg/llama 原生运行器、进程树约束所需的本平台绑定/辅助程序、动态库、binding、配置、LICENSES；产出不可变 engine 归档、engine_manifest、engine.lock 和哈希/依赖报告；在各平台冻结推理线程上限及最低 RAM 的进程私有内存预算。 | 在移走仓库和开发环境的干净目标机，由测试人员**离线放入内部核验模型包**后跑短音频及 15 分钟任务；故意删一 DLL/运行器应报 ENGINE_MISSING。这里不宣称用户下载体验通过；C10 的端到端首装留 A2/A5。 |
| A2 模型管理；A0a 的完整文件清单已知，界面机制可先用合法本地故障夹具 | 实现 catalog 语义校验、版本化 asset manifest、§4.3 下载器、SQLite 逐文件记录、卷预检/换卷、preflight 与 `/models` 五行 UI。当前 `model_catalog.v1.schema.json` 只负责结构验证，另写签名、序号、闭包、路径和 URL 策略。真实公开 catalog 只由发布侧在逐文件权利与匿名来源审查通过后签发。 | C1/C2/C6/C12/C15/C18/C20/C21 经 UI→主进程→磁盘/SQLite→重启读回；坏签名/路径/哈希不 ready，已运行旧版本不被覆盖。实际源站无强 ETag 时当前文件重下，测试应记录该降级；不以本地夹具成功宣称公开下载已可用。 |
| A3 单任务纵切；依赖 A0a，A2 至少已有经核对的本机模型安装记录 | 实现 selection_id/import_generation、导入受管副本、jobs/runs/run_attempts/SQLite/manifest 读回、一个 worker、分页三视图/流式播放/引用、原始目录定位、导出、设置/诊断；UI 只经 preload IPC。先只让一个任务完整闭环，后续队列留 A4。 | C1/C3/C7/C8/C13/C14/C16/C17/C19/C21 实际 UI 动作、OS 文件管理器、SQLite、核心文件和刷新读回；关窗口后仍由主进程监督。原型、模拟 API、硬编码“成功”状态均不算。 |
| A4 恢复与升级；依赖 A3 | 实现多任务按 queue_seq 排队、固定 max_active_runs=1、单槽租约、cancel.request、删除 pending、启动对账、SQLite 迁移/备份及升级兼容；逐个注入文件改名后 DB 未提交、worker 强杀、睡眠/唤醒、安装替换 engine。 | C4/C5/C9/C19/C20/C21/C22/C23 通过；取消请求已提交后不误判中断，旧 engine 不在时不借新 engine 续跑，同命令只产生一次副作用；失败可停调度而仍能读旧结果。 |
| A5 发布候选；依赖 A1–A4 | 汇总每平台精确安装器、获批签名 catalog/许可证、真实匿名来源、质量与性能报告；固定最低系统/硬件及大小阈值。 | 每个发布平台独立通过 C1–C23 的适用场景与 C10 干净机完整下载/断网推理；任何授权、来源、平台闭包或预登记质量门槛未过，仅阻断对应公开包，不伪造完成。 |

每卡开始先把上卡产物的 schema/hash/命令保存为夹具或锁文件；不得靠聊天记录里的临时路径、截图或开发机 PATH 作为接口。改动跨卡合同（字段语义、文件相对路径、状态转移、下载来源）时先更新本 PRD/版本化 schema，再更新生产者、消费者与对应场景；不允许两端各自“兼容”出另一套协议。A0/A0a/A1 的测试可在没有正式签名 catalog 时使用清楚标记的内部资产，A2/A3 的私测可用本机夹具；**用户下载和公开发布只认获批签名 catalog、真实源及 C10**。

## 12. 本次修订审查记录

审查模式为**文档到现有核心代码/配置对照**，不是运行中的 PC 产品验收。审查包包括本稿 v0.9–v1.0、旧 Demo PRD、后台可行性文档、模型下载手册、`src/timely_record.py`、模型锁/实验台账和 `model_catalog.v1.schema.json`；本次没有重新核查外部来源的最新许可或价格。按九遍协议先列用户承诺与 P0，再检查结构、跨节矛盾、端到端追踪、首装/取消/损坏/升级场景、门槛比例、代码现状、发现修复及独立复查。v1.0 修复状态动作、连续发言 UI 数据、联网与主动导出、已装模型损坏、数据根变更和诊断白名单；**v1.1 补齐协议字段、资产路径绑定、下载器语义、命令去重/租约、升级边界与施工卡；v1.2 补齐领域对象身份、资源所有权、泄漏反证与发布门槛；v1.3 固定单运行槽、持久 FIFO 排队和重试入队规则**。现有核心仍在 `model_paths()` 使用 `ROOT/model_store`，旧 run manifest 是 `schema_version=1.0`，文件顶层导入 POSIX `resource`；`command()` 把 stdout/stderr 整段收进内存并写原始 argv/日志，`samples()` 与 `desktop_inference.audio_samples()` 整段读 WAV；这些证明**产品路径存在未受控资源/隐私风险**，不证明已经观察到泄漏；产品四个固定 CLI 入口、Nemotron 适配、`readable_blocks.v1.json` 与桌面壳仍待开发。本机 Nemotron 目录尚无 Q8 权重，`timely_record_apps` 仍为空目录。§7 的 M1–M9 各有生产输入、权威、UI 消费、缺失处理及验证；§9 的 C1–C23 覆盖主要正反路径、资源释放与调度公平性。A0–A4 指可按依赖开始实施，A5 公开发布未就绪。

| 发现 | 发现的风险 | 本稿修订与证据 | 剩余门槛/责任 |
|---|---|---|---|
| F3 阻塞公开发布：选定模型尚未打通 | 旧文档仍让开发者准备受限 speaker 模型并做跨模型比较，与本期只用 Nemotron 的决策冲突 | §0、§2、§4.1.1–4.1.4 和 S0a 固定唯一 Nemotron 组合，先验短音频和 15 分钟全链路，再做绝对质量门槛；P0-2 固定匿名下载和权利 oracle | 核心负责人完成 adapter/CLI，发布负责人核对五组件与运行器；未过门槛不公开 |
| F11 阻塞：任务状态与动作未闭合 | 取消/删除 pending、repair_required、模型等待和列表筛选只散见于正文；实现可能让已取消任务继续跑或让坏结果仍归完成 | §3.2.1、§5.1.1、§6.2.5、§9 C5/C8 统一持久状态、合法动作、重启与筛选；新任务不覆盖旧 run | 桌面端 S3/S4 用真实 SQLite/worker、取消/删除故障与刷新读回验证；文档修复已完成，运行证据未有 |
| F1 高：发行依赖漏项 | 只写“冻结 worker”，但本期 ForcedAligner 需独立 Python 子单元，Nemotron 还需原生运行器；只打 .venv-demo 会在用户机缺依赖 | §2、§3.4–3.5、§10–11 明确 core、desktop-inference、Nemotron 原生运行器、engine.lock、extraResources、C10/C11 | 发布工程在 S1 实际冻结/重定位并用三种干净机验收 |
| F2 高：开发联调被发行流程隐含绑住 | 未给 apps 到源码的调用路径，容易用系统 Python 或每次先打包 | §3.4 的 source EngineResolver 指定 .venv-demo、desktop-python 及同一 runtime_manifest；§8/9 加 C11 | 桌面端负责人建立 apps 后实现命令和双模式对照 |
| F4 高：模型更新可能绕过质量/版本 | 签名清单有下载安全，但缺从 HF 候选到经评测版本的发布步骤 | §4.1.2 加固定 revision、评测、许可记录、签名、分版本原子更新和撤回；C6 覆盖断线 | 模型/评测/发布负责人在 S2/S5 留存真实审核与质量报告 |
| F5 高：研发资产清单被误当成可发布模型包 | 仅列 GGUF/权重代表文件会漏 tokenizer、配置、嵌套模型及运行器，客户端可能错误显示 ready | §4.1.4 明确 `pc_mvp_model_experiments.v1.json` 只含本期 Nemotron 组合且仅是内部台账，`models.lock.json` 为核心配置；对外清单须遍历完整文件闭包、签名并由核心 preflight 验证 | S0a 先完成 adapter/产物回归；S2/S5 由发布工程生成并验证全量签名清单 |
| F7 高：模型页无法证明本地部署和逐组件状态 | 旧 §6.2 只有整包版本/可用性，清单无用途字段，下载只记整包字节；用户看不出五个模型各自用途、大小、进度和真实位置 | §4.1.4/4.2、§5.1、§6.2.1、§7–11 与 catalog schema 对齐：签名用途、逐文件组件归属、持久进度、实际/计划路径、隐私文案、C12 和 S2 真实读回 | 发布工程补全全量文件清单与合法直链或版本化压缩工件合同；桌面端实现实际路径/进度投影并以三平台 C12 验收 |
| F8 高：录音采集与新建任务边界含混 | 旧流程写“用户选择录音并创建任务”，新建页只列字段，未区分选择/只读探测与已提交复制；导入失败、重复提交、源文件变化后下一步不可确定 | §0/1 排除应用内录音和实时翻译；§3.2.1/3.3、§5.1、§6.2.2、§7–11 固定已有文件选择→预览→持久 importing→受管副本→排队/待模型，C3/C13 及 P0-8 覆盖拒绝/重试/取消/读回 | 核心负责人在 S0 实现无模型独立 probe；桌面端在 S3 实现真实选择/复制/SQLite/刷新读回，三平台 C13 验收 |
| F10 高：模型空间与主路径规则不完整 | 旧 §4.2 只说下载前检查空间，§5.2 未给发行版默认绝对路径且把模型根与任务数据根混为一个设置；空间不足无明确换卷及旧版位置合同 | §3.2/3.4/3.5、§4.1.2/4.2、§5.1/5.2、§6.2.1/6.2.4、§7–11 固定 macOS/Windows 默认根、目标卷字节公式、预检阻断、用户选择新根、候选暂存迁移与逐版本安装路径；C15 覆盖失败/拔盘/重启 | 桌面端 S2 在三平台干净机真实验证可用空间、换卷迁移、已装旧版引用、外接盘断开/恢复；当前只有文档，尚无 UI/下载器实现 |
| F12 高：连续发言缺 UI 可消费契约 | 当前核心只把分组和来源写进 Markdown，而 UI 明令不解析 Markdown；两队实现可能各写一套分组规则 | §2、§3.3、§6.3、§7 M5、§10–11 固定核心产 `readable_blocks.v1.json` 与 Markdown 同源，manifest 校验且每段恰出现一次 | 核心 S0 生成真实 JSON 并与现有 Markdown/逐段稿比对；桌面端 S3 读回，当前代码未实现 |
| F13 高：隐私承诺与导出/联网时机含混 | “录音永不离开本机”与用户导出到同步目录不兼容；清单检查被写成启动、进入模型页及点击更新三种时机 | §1.2、§4.1/4.1.2、§6.2.1/6.2.6、§8–10 固定启动只本地预检、进入模型页可查清单、权重由用户触发；导出预览路径和同步风险 | S3/C16 网络观测及真实导出目录读回；无默认遥测；外部同步软件由用户控制 |
| F14 高：已安装模型损坏后的“重试下载”不明确 | 普通续传可能跳过存在但已损坏的文件，或在运行任务读取时覆盖同版目录 | §4.2、§5.1.1、§6.2.1、§9 C18 固定阻断新任务、同清单同哈希暂存修复、无 worker 读取时替换并保留原安装 ID | 桌面端 S2 故障注入、重启/清单过期/哈希/任务引用读回；未实施 |
| F15 高：应用数据根更改的前提与模型目录相冲突 | 仅写“无任务可改”会允许已有模型及下载记录时移动 SQLite，但模型文件仍在旧路径 | §5.2/§6.2.7 固定首次任务及首次模型下载前可改；跨卷复制核对后切换，失败回滚，已有记录时解释禁用；模型根另可改 | 桌面端 C17 首次设置、已有记录拒绝与重启读回；已安装模型迁移仍 P1 |
| F16 高：结果导出与诊断合并导致数据所有权不清 | 原表 M7 把三文件副本与“去内容化日志”合在一条，无法判定诊断是否泄露路径/文本 | §6.2.6–6.2.7、§7 M7/M9、§8 P0-9、§9 C16/C17 分开导出副本和字段白名单诊断；同名导出用新序号，不覆盖 | S3 实际文件/ZIP/SQLite 与网络检查，失败无假成功；当前无 UI |
| F6 中：跨平台任务主线在 PC 稿中分散 | 可行性文档 §7 有统一流程图，但本稿只分别描述进程、状态机和 UI，读者难以确认是否沿用，睡眠与明确退出也易混同 | §0 规定文档关系，§3.2.1 增 PC 流程图、权威/完成判据及不同中断行为；P0-5/C4 加睡眠、明确退出的读回 oracle | S3/S4 以真实 worker、SQLite、manifest、三文件及窗口/睡眠/强杀场景验收；尚无产品进程实测 |
| F9 中：完成任务的原始文件不易获取 | 旧结果页只提“打开结果文件夹”，列表没有每任务按钮，且未区分应用原件与用户导出副本；实现可能打开错误任务目录或只弹应用内提示 | §5.1、§6.2/6.2.3、§7–11 固定三个完成终态的列表/详情同名按钮、jobs.output_dir 与 manifest 一致、OS 文件管理器定位三份 Markdown 原件；C14 覆盖缺失和打开失败 | 桌面端 S3 在 Windows/macOS 实机完成 UI→主进程→OS 文件管理器→真实目录读回，校验刷新后路径及失败状态 |
| F17 阻塞开发：接口名称有了但调用形状未固定 | 两队可分别实现子命令/参数、把 ready=false 当异常、把旧 manifest 1.0 当新协议，导致联调失败 | §3.3–3.3.1 固定四个 argv、schema/退出码、run.request 示例、run/attempt/seq 身份及 IPC；C19/A0 验证。现有核心尚无产品入口，`src/timely_record.py` 仍产旧 1.0 manifest | 核心/桌面端 A0 同时交版本化 schema 与双模式合同测试；缺字段、事件乱序及旧 CLI 回归必须通过 |
| F18 阻塞全链路：模型目录与运行配置未贯通 | 核心 `model_paths()` 写死 `ROOT/model_store`，客户端版本目录即使下载完整也可能找不到文件；source 模式可能悄悄用旧 speaker | §3.4/3.6 固定版本目录 model_root、engine 随包 binding、逐文件 asset manifest、source 只读视图及无回退；C11/C19、A0/A0a 用同一 preflight 与实际文件打开记录验收 | 核心 A0a 在本机 Q8 权重齐备后跑短音频/15 分钟，发布工程核对完整闭包；当前权重未齐，不能宣称新配置 ready |
| F19 高：签名清单不足以定义安全下载 | 只有 JSON Schema/哈希并不能阻止旧清单回滚、恶意跳转、Range 拼错、同版变更或文件提交后 DB 未更新 | §4.3/5.3 定义语义校验、跳转白名单、强 ETag/Content-Range、单文件并发、原子安装与重启对账；C20/A2 有故障反证 | 桌面端 A2 实现本地故障服务器与断点注入；真实源的跳转/续传能力及合法性仍须发布工程审查 |
| F20 高：幂等和后台 worker 所有权原本不确定 | 双击建两个任务、强杀后重复启动、取消后误标中断、导出文件已生成但 DB 未记都会造成假成功或重复副作用 | §3.3 取消文件、§5.3 具体表/事务/租约/文件布局、C4/C5/C19/C20、A3/A4 固定读回 oracle | 桌面端 A3/A4 逐切点杀进程并重开验证；已完成结果可读，任何 pending 不显示完成 |
| F21 高：升级后续跑可能调用不同核心 | 手工安装新版覆盖 engine 后，旧 run 的模型/配置与新进程混用，或数据库升级阻止历史结果阅读 | §10.2 固定先退出、DB 备份/事务迁移、旧结果只读、完全相同 SHA 才续跑，缺旧 engine 则 blocked/ENGINE_INCOMPATIBLE；C9/A4 | 发布工程与桌面端 A4 实机验证运行/排队/已完成三类记录及旧软件回退的只读行为 |
| F22 高：切片门槛有循环依赖 | 旧 S1 要在干净机完成 C10 用户匿名下载，S2 才建下载器；Nemotron Q8 未落地时也可能把 UI/打包成功当全链路完成 | §11.1 将 S1 改为测试人员离线放入内部核验模型，仅证明 engine；§11.4 A0–A5 写明每卡前置、交付、失败反证，公开 C10 留 A5 | 项目负责人按卡验收；A0a 需本机权重和适配器，A5 需权利/匿名源/质量/平台门槛 |
| F23 阻塞实现：job/run/attempt 与导入重试身份混用 | 原 §5.3 只有 jobs、worker_lease，没有独立 run/attempt/导入 generation；旧回调可覆盖重试后的文件或 UI 进度，重做模型处理是否复用 job 也不确定 | §3.7、§5.3 固定一个 job 最多一个 run，导入单调 generation、每次 spawn 独立 attempt，历史快照冻结；C21/A3/A4 给延迟回调和读回反证。根因：领域身份/持久化。状态：文档已修复，代码待做 | 桌面端 A3/A4 完成真实 SQLite 迁移、任务重试及旧事件注入；旧 attempt 不产生新副作用 |
| F24 高：下载候选、安装记录和 ready 混为一体 | 传输 100%、已验签清单或旧 `ready` 缓存可能被误当可运行；同名不同卷模型或活动读者被删除/修复会让运行任务读错文件 | §3.7 固定 catalog/binding/manifest/download/installation 的身份及运行前实时 preflight、reader 引用；§4.2/5.3/C21 保留历史 tombstone。根因：对象所有权/状态。状态：文档已修复，代码待做 | 桌面端 A2/A4 在并发下载与推理、换卷、损坏修复和删除中验证 installation_id/哈希与实际打开文件一致 |
| F25 高：现有长任务实现有无界缓冲风险 | `src/timely_record.py` 的 `command()` 以 PIPE 收全量 stdout/stderr，`samples()` 整段读 WAV；`src/desktop_inference.py` 的 `audio_samples()` 也整段读 WAV。它们是确定的代码行为，但本次未实测出内存泄漏 | §3.8 要求产品路径流式事件、有界日志、分块音频/阶段进程退出；P0-10/C22/§10.1 规定峰值和重复运行门槛。根因：资源生命周期。状态：文档已修复，代码待做 | 核心 A0/A0a、发布工程 A1 在最低目标硬件做 15/60 分钟与持续输出故障，超预算不得放行 |
| F26 高：进程树、句柄、订阅与日志释放未成合同 | 旧 PRD 写“结束进程树”，未指定 Windows 后代约束、管道 drain、下载/文件关闭、UI 订阅/播放器释放；现有 `command()` 还把原始 argv 和 stderr 写入开发日志，若直接用于产品会泄露路径/内容 | §3.8、§3.3.1 的分页/受控音频 IPC、§6.2.6/C21/C22 定义创建者释放、去内容化有界日志与稳定错误码。根因：资源所有权/隐私。状态：文档已修复，代码待做 | 桌面端 A2–A4 与发布工程 A5 逐平台注入取消/强杀/切页/拖动/拔盘；无孤儿后代、句柄趋势或私人文本外泄才验收 |
| F27 高：推理并发数与恢复任务排位易产生实现偏差 | 旧 §3.2 写“默认一个”，§5.1.1 以 queued_at 时间排序，未明确等待模型批量就绪、重试/恢复与重启后的排位；开发者可能开放可改并发数、优先插队或用墙上时间重排 | §3.2、§5.1.2、§5.3 固定发行版 `max_active_runs=1`、单槽租约、事务分配 queue_seq、所有任务同优先级、重新入队尾；C23/P0-5/A4 给持久顺序与无抢占反证。状态：文档已修复，产品代码待做 | 桌面端 A4 在真实 SQLite/UI/worker 上注入批量待模型、阻断修复、手动继续和强杀重启；未来双并发另按 P1-4 评测 |

复查结论：保留原有首装、任务、模型、结果、发布范围；C16–C23 把隐私、导出、诊断、模型修复、协议拒绝、下载提交切点、旧回调隔离、资源释放与排队公平性变成可执行场景。正向链从 /tasks 空态 → /models（可查清单、手动下载）→ /tasks/new 导入 → SQLite/worker → /result 三视图和原件/副本读回；负向链覆盖无模型、空间不足、清单过期/回滚、Range/跳转异常、源变更、取消/删除 pending、模型损坏、结果损坏、外接盘缺失、导出目标失败、安装缺件、升级不兼容、音频/日志内存峰值、孤儿进程及句柄/订阅泄漏。M1–M9 的双表 ID 一一对应；核心已有 Markdown 分组但缺 `readable_blocks.v1.json`，桌面端尚无实际 UI/数据存储，因此真实界面、持久边界和三平台包的验收均未发生。§10 的四问对每个 P0（包括 P0-10）指明验收判据、权威、验证层和切片回退；公开发布仍由 §11.2 的权利、匿名源、质量和平台下限决定。

## 13. 资料与版本核对

本地证据：现有[核心 CLI](../src/timely_record.py)、[核心模型锁](../config/models.lock.json)、[本期唯一组合台账](../config/pc_mvp_model_experiments.v1.json)、[模型下载手册](../docs/model_download_and_offline_handoff_guide.md)、[跨平台后台处理可行性文档](../docs/local_offline_background_processing_feasibility_20261108.md) §7、[流水线现状](../docs/pipeline_strategy_status_20261108.md)、[评测记录](../docs/evaluation_protocol.md)、[旧 PRD](offline_recording_to_minutes_prd_and_technical_selection.md)。本次为**文档与现有代码对照审查**：现有独立 CLI 和旧配置的事实已核对；Nemotron 固定文件的官方匿名元数据/HEAD 已核对，但本机权重尚未下载，适配器、短音频/15 分钟全链路、Windows/macOS arm64 engine 和三平台应用验收均未完成。旧配置保留作代码兼容证据，不构成本期模型选型或效果对比。

外部技术事实使用截至本稿查阅的官方一手资料：[Nemotron-3 官方模型页](https://huggingface.co/nvidia/Nemotron-3-Diarization)、[Nemotron 固定文件树](https://huggingface.co/nvidia/Nemotron-3-Diarization/tree/f667ed73aee57d40cc39428eb768b4fd87a0a29e)、[NeMo-Speech.cpp](https://github.com/NVIDIA/NeMo-Speech.cpp)、[HF CLI](https://huggingface.co/docs/huggingface_hub/guides/cli)、[Electron 打包](https://www.electronjs.org/docs/latest/tutorial/tutorial-packaging)、[Electron ASAR 边界](https://www.electronjs.org/docs/latest/tutorial/asar-archives)、[Electron 安全](https://www.electronjs.org/docs/latest/tutorial/security)、[Tauri Windows 依赖](https://v2.tauri.app/distribute/windows-installer/)、[PyInstaller 打包边界](https://pyinstaller.org/en/stable/)、[HF 匿名请求与限流](https://huggingface.co/docs/hub/rate-limits)、[HF 文件下载与重定向](https://huggingface.co/docs/hub/models-downloading)、[GitHub Release 大小限制](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)、[Apple 公证](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)、[Microsoft 签名](https://learn.microsoft.com/en-us/windows/apps/develop/smart-app-control/code-signing-for-smart-app-control)。具体模型与运行器许可、文件清单和匿名下载可用性必须在发布前按固定版本重核。
