# 手机与个人电脑通信：优先复用开源项目的选型与落地方案

> 调研与修订日期：2026-11-08。本文件讨论手机把录音交给**自己的电脑**处理，再取回状态和三份 Markdown。它是下一阶段技术选型，**当前 `timely_record` CLI 尚无跨设备能力**。手机/PC 基础本地处理免费；官方云端账号和收费服务本期不开发。仓库与权益边界见[专项调研](cloud_identity_entitlements_device_link_and_repo_architecture_20261108.md)。

## 1. 先把三个“路径”和四类技术分开

家庭电脑通常只有私网地址。手机离开家中 Wi-Fi 后，不能凭 `192.168.x.x` 地址直接找到它。原文的三条路径是**跨网连通方式**，而 Syncthing、Tailscale、Paperless-ngx、tus 并不都属于“连通方式”。

| 项目/标准 | 它实际解决什么 | 对应原来的路径 | 能否直接完成本产品的任务？ |
|---|---|---|---|
| **[Syncthing](https://github.com/syncthing/syncthing)** | 开源的设备发现、身份验证、端到端加密、直连/必要时中继、双向文件同步；局域网和互联网均可用。[安全与发现](https://docs.syncthing.net/users/security.html) · [中继](https://docs.syncthing.net/users/relaying.html) | **内部相当于路径 2**，但由现成项目提供发现和中继，**不需要我们自建官方云端**。用户安装 Syncthing 后，它是一个外部同步工具；无需再叠加路径 1 的 VPN。 | 能自动传录音、状态 JSON、三份 Markdown；**不执行 ASR，也不理解任务状态**。还需要少量本地脚本处理“文件到齐 → 调 CLI → 写状态/结果”。 |
| **[Tailscale](https://tailscale.com/docs/reference/device-connectivity)** | 给用户设备建立加密覆盖网络；先直连，失败经中继；上层应用仍需自己提供文件/任务服务。 | 对本项目的部署是**路径 1：用户另装覆盖网络**；其服务内部使用类似路径 2 的协调与中继。 | **不能单独传会议任务**；手机和电脑有了可互访地址后，仍需 SFTP、Syncthing 或 Job API。其[核心客户端大多开源，但专有 OS 的 GUI 和官方控制面并非全部开源](https://tailscale.com/opensource)；[Headscale](https://github.com/juanfont/headscale)可替代控制面，组合仍需逐平台核对。 |
| **[NetBird](https://github.com/netbirdio/netbird)** | 开源覆盖网络，包含管理、信令、直连与必要中继，可[自托管](https://docs.netbird.io/selfhosted/selfhosted-quickstart)；有[Android](https://github.com/netbirdio/android-client)和[iOS](https://github.com/netbirdio/ios-client)开源客户端。 | 用户自行安装时是**路径 1**；若我们运营其服务而不自行编写穿透/中继代码，则是**复用开源实现的路径 2**。 | 与 Tailscale 一样只解决可达性；仍需文件传输与任务执行层。其[通用 OIDC 接入](https://docs.netbird.io/selfhosted/identity-providers/generic-oidc)值得未来和 Logto 做兼容性验证，**目前没有验证两者实际联调**。 |
| **[LocalSend](https://github.com/localsend/localsend)** | 开源、局域网内直接发送文件和短文字；官方列出 Windows、macOS、Android、iOS 等客户端，并提供[命令行发送方式](https://github.com/localsend/localsend#readme)。 | **只在同一局域网时不需要上述三条跨网路径**；若经 VPN 访问远端属于路径 1 的额外组合，须实测发现/手工地址行为。 | 很适合人工演示“手机发送录音”；缺少持续任务同步、电脑执行状态和自动回传的完整闭环，不能直接替代任务系统。 |
| **[Paperless-ngx](https://github.com/paperless-ngx/paperless-ngx/blob/dev/docs/api.md#posting-documents)** | 自托管文件处理产品：上传文档、返回异步任务 UUID、再查询任务状态。 | **不属于任一路径**；它是连通后的**应用层处理模式**。 | 可借鉴“上传 → 任务 ID → 查状态”，但把整套文档管理产品拿来运行会议模型会引入无关功能和适配成本。 |
| **[tus 1.0](https://tus.io/protocols/resumable-upload)** / [tusd](https://github.com/tus/tusd) | 可恢复 HTTP 上传协议及现成服务端实现。 | **不属于任一路径**；它只处理已有网络通道上的**大文件上传**。 | 可在未来 Job API 方案中复用续传实现；不提供设备发现、说话人识别、任务状态或结果下载。 |
| 直接开放家庭电脑公网端口 | 让手机直连电脑公开地址。 | **路径 3**。上表项目均不要求把本产品服务这样直接暴露公网。 | 不建议做默认产品路线；路由器、证书、地址变化和服务暴露都要用户维护。 |

**直接回答：**在本次核对的项目中，如果目标是最少写网络代码，**Syncthing 是同时覆盖“跨网连通 + 音频/文字/结果文件自动传输”的首选现成候选**。Tailscale/NetBird 覆盖“跨网连通”，Paperless-ngx 覆盖“异步任务设计”，tus 覆盖“上传续传”；把它们混为同一层会造成重复建设。

## 2. 重排优先级：先验证 Syncthing 文件队列，再决定是否需要 Job API

### 方案 A：Mac/Windows + Android 的低开发量原型，**首选验证**

用户在电脑和 Android 手机分别安装 Syncthing 兼容客户端并配对两个设备。电脑用现有 `timely_record` CLI 处理同步过来的录音；一个本地监听脚本写入状态与结果文件。Syncthing 负责传输，**我们不写 NAT 穿透、设备发现、中继、HTTP 上传或下载服务器**。它通过自己的全局/局域网发现与中继工作，传输内容受设备密钥保护；公共发现/中继仍可能看见连接元数据，具体隐私配置按 Syncthing 官方文档核对。[Syncthing 安全说明](https://docs.syncthing.net/users/security.html)

当前的安装现实要说清楚：Syncthing [官方 Android App 已于 2024 年末停止维护](https://github.com/syncthing/syncthing-android)；Android 原型需评估社区维护的 [Syncthing-Fork](https://github.com/Catfriend1/syncthing-android) 或其他兼容客户端，并核查其维护与发布状态。Syncthing 自身有桌面端。iOS 可用第三方 [Möbius Sync](https://mobiussync.com/faq)，但其官方 FAQ 明确称 **iOS App 本身未开源**，且不能持续在后台同步。原生 HarmonyOS 上**未核实有可直接采用的客户端/嵌入方式**。因此方案 A 能降低**原型**成本，不能现在写成 Android、iOS、鸿蒙统一的最终交付承诺。

```mermaid
flowchart LR
    M[手机共享文件夹<br/>录音 + request.json] <-->|Syncthing 自动同步<br/>局域网/互联网| D[电脑 inbox]
    D --> W[本地任务监听脚本]
    W --> E[现有 timely_record CLI]
    E --> O[电脑 outbox<br/>status.json + 三份 Markdown]
    O <-->|Syncthing 自动同步| R[手机结果文件夹]
```

**必须写的仍有：**电脑端任务监听/幂等/状态持久化、文件完整性校验、把现有 CLI 输出复制到结果目录；如果要做自己的手机 App，还需导入录音和展示状态/三份文档的 UI。这属于本产品的业务编排，任何通用同步项目都无法知道何时运行本项目模型。若只做技术验证，用户可以手工把 M4A 复制进同步目录，手机侧先用文件管理器查看回传文件，暂不开发手机 App。

### 方案 B：LocalSend 人工演示，**只用于确认局域网文件互传**

LocalSend 支持文件和短文字，桌面 CLI 还能向指定设备发送文件或文本；它的协议和应用已经开源。[LocalSend 项目与 CLI 说明](https://github.com/localsend/localsend) 但用户仍需打开接收端、处理接收确认和回传；任务进度不会自动出现，也没有跨互联网发现/中继。若目的是“把录音从手机手动递给电脑”，它比方案 A 更容易演示；若目的是**自动提交 → 后台处理 → 查看进度 → 自动取回**，方案 A 更贴近目标。不能把 LocalSend 的内部 REST 传输接口误当成可直接复用的会议 Job API。

### 方案 C：未来正式产品的备用路线，**复用覆盖网络 + 成熟传输组件**

只有当方案 A 在目标平台、后台同步或 App 内集成上不达标时，才启动这一条：先评估 [NetBird](https://docs.netbird.io/about-netbird/how-netbird-works) 的开源自托管控制面、客户端和中继；快速原型也可用 Tailscale；**不自行编写 NAT 穿透/中继协议**。在已连通的虚拟网络上优先复用标准 SFTP/HTTPS 组件，必要的大文件续传复用 [tusd](https://github.com/tus/tusd)。应用端仍需一层很薄的任务接口或文件队列适配，因为覆盖网络不认识录音任务。其 HarmonyOS 原生客户端与长期后台行为尚未验证，不能据此承诺全平台完成。

选择方案 C **不等于一定自建 `timely_record_cloud` 网络栈**。若运营官方云端，可以部署/集成成熟开源连接软件，并把 Logto 账号与权益放在独立服务层；[NetBird 支持通用 OIDC](https://docs.netbird.io/selfhosted/identity-providers/generic-oidc)，但账号映射、设备授权、成本与许可仍需专门联调。即使用户不采用官方服务，也可以自行搭建覆盖网络连接公开的任务协议。

## 3. 方案 A 的最小文件契约：把“文件同步”变成可靠任务

Syncthing 只保证文件最终同步，**不保证多个文件按业务顺序到达，也不保证电脑读到 `request.json` 时录音已经同步完成**。必须定义文件契约和校验，不能仅靠“目录出现了”就执行。

建议用两组方向明确的同步文件夹：[Syncthing 文件夹模式](https://docs.syncthing.net/users/foldertypes.html)允许手机的 `inbox` 为 send-only、电脑接收为 receive-only；电脑的 `outbox` 为 send-only、手机接收为 receive-only。电脑工作目录单独放在同步目录外，避免中间切片、模型日志、私密缓存被复制到手机。**这些模式要在原型实测删除和冲突行为，不能把它们当成权限控制**；设备配对、文件系统权限和目录隔离仍必须正确配置。

```text
phone/inbox/<job_id>/
  audio.m4a                 # 原始录音；先复制完成，再写 request.json
  request.json              # 参数、audio_sha256、audio_bytes、protocol_version

pc/outbox/<job_id>/
  status.json               # 电脑持续原子更新：queued/running/failed/completed
  meeting_transcript.md
  meeting_readable_transcript.md
  meeting_minutes.md
  result.json               # 终态清单；三文件名称/大小/SHA-256
```

`job_id` 由手机生成随机且不可预测的 ID；`request.json` 包含 `job_id`、`protocol_version`、原音频 SHA-256/大小、语言、预期说话人数（数字或未知）、模型方案和创建时间。电脑接收后先检查 `audio.m4a` 存在且**大小和 SHA-256 均匹配**；未到齐就继续等待，超时记录 `waiting_for_audio`，不启动推理。重复收到同一 `job_id` 和相同参数时返回原状态；同 ID 但不同哈希时拒绝，不覆盖既有任务。写任何 JSON/Markdown 都先写临时文件，再在本机同目录原子重命名；手机仅在 `result.json` 已到齐且三份文件哈希均通过后显示“完成”。[Syncthing 同步机制与临时文件](https://docs.syncthing.net/users/syncing.html)

```mermaid
stateDiagram-v2
    [*] --> waiting_for_audio
    waiting_for_audio --> queued: 音频大小与 SHA-256 通过
    queued --> running: 电脑本地 CLI 开始
    running --> completed: 三份 Markdown + result.json 落盘
    running --> failed: CLI/模型/导出失败
    waiting_for_audio --> failed: 超时或参数冲突
```

`status.json` 是**电脑写、手机读**的状态镜像；电脑本机持久任务库或 `pc/jobs/<job_id>.json` 才是权威。手机前台可以每约 5 秒读取本地同步来的 `status.json`，但文件不更新可能是同步中断，也可能是电脑休眠；用 `updated_at` 和 Syncthing 连接状态区分“上次已知状态”与“当前在线”，不把旧 `running` 当实时进度。手机后台无需持续轮询；再次打开后读取最新文件。取消/重试也用手机→电脑的独立 `command.json` 加唯一命令 ID，并由电脑回写明确结果；**原型首版可先不提供取消**，不能以删除同步文件冒充可靠取消。电脑处理完成不依赖手机是否在线。

**同步文件的删除会传播。**原型先保留输入和产物，禁用自动清理；正式方案再定义保留期限、删除确认与两端一致性。只共享专用 `inbox`/`outbox`，不共享整个 `data/`、`runs/`、`outputs/` 或用户其他目录。日志不得包含录音正文、纪要或访问密钥。Syncthing 的[本地 REST API](https://docs.syncthing.net/dev/rest.html)可供电脑进程读取同步健康度，但**不要把其 GUI/API 直接暴露到互联网**，也不要把它当本产品的任务 API。

## 4. 什么时候才需要 HTTP Job API、Paperless 思路和 tus

如果目标用户不愿安装/配置同步工具，或 iOS/鸿蒙客户端无法可靠共享 App 文件和后台同步，那么“同步文件夹”会变成产品障碍。此时保留第 3 节的**任务/产物语义**，把传输适配器换成手机↔电脑的版本化 API；之前的录音识别和三份文件生成逻辑无需重写。

[Paperless-ngx](https://github.com/paperless-ngx/paperless-ngx/blob/dev/docs/api.md#posting-documents)证明一种成熟交互：上传文件后立即给任务 ID，耗时工作异步进行，再按任务 ID 查询状态。本项目可**借鉴模式**，但不建议 fork 整套文档管理系统。对于大录音上传，优先集成 [tusd](https://github.com/tus/tusd) 或兼容 tus 的成熟客户端，而不是自行实现偏移续传；三份 Markdown 很小，结果可用普通 HTTPS 下载并按哈希验证。正式 Job API 的具体框架、设备配对和对象授权仍是产品代码，不能由 tus 或 Paperless 自动提供。[tus 1.0 协议](https://tus.io/protocols/resumable-upload)

应用层最小契约固定为：`job_id`、输入音频大小/SHA-256、参数快照、执行设备、状态、阶段、`revision`、错误码、三份结果的文件名/大小/SHA-256；传输适配器可以是 Syncthing 目录、SFTP 或 HTTPS。源数据始终在电脑本地，手机显示的是电脑状态的同步副本；官方云端不保管会议明文。HTTP 路线还要做逐 `job_id` 和逐文件授权，不能把知道 ID 当成可读权限。[OWASP API 对象级授权](https://api-security.owasp.org/editions/2023/en/0xa1-broken-object-level-authorization/)

## 5. 决策表：最大限度复用，但不隐藏集成成本

| 问题 | 此时建议 | 改变建议的证据 |
|---|---|---|
| 现在就要验证手机→电脑→三份文件的完整闭环？ | **方案 A：Syncthing + 文件队列 + 电脑本地监听脚本**；先用现有 Mac 与 Android 录音完成原型。 | 目标 Android 客户端无法稳定同步，或音频进出手机文件夹受限制。 |
| 只想人工把录音传到同一 Wi-Fi 的电脑？ | **方案 B：LocalSend**，不增加任务协议。 | 需要自动进度、自动回传或跨网时切回方案 A/C。 |
| 需要普通用户无额外同步 App 的跨网产品？ | 验证 **方案 C：NetBird/Tailscale 等现成连接栈 + 标准传输组件 + 最小 Job API**；优先评估开源自托管 NetBird。 | iOS/鸿蒙真机、商店规则、覆盖网络运维成本和账号联调结果。 |
| 需要 Mac、Windows、Android、iOS、原生 HarmonyOS 用同一个现成 Git 项目零开发？ | **目前没有找到经官方资料证实可同时提供这五端、后台任务、音频处理和三份结果自动交付的单一项目。**保留传输适配器边界，逐端验证。 | 找到并验证有明确许可、维护、原生客户端和端到端任务能力的项目。 |

**不推荐当前就自建 NAT 穿透、中继、设备发现或新的文件传输协议。**应先把方案 A 的真实成本和效果测出来。Syncthing 的跨网数据仍通过其生态的发现/中继服务；若未来要求完全自托管，可核对其自建发现/中继配置，运营成本与隐私元数据再单独评估。[Syncthing 中继](https://docs.syncthing.net/users/relaying.html)

## 6. 最小验证计划与明确未决项

| 切片 | 交付与检验 | 失败时怎么处理 |
|---|---|---|
| A1. 两设备传输 | Mac + Android 配对 Syncthing 兼容客户端；局域网和手机蜂窝网络各传一个授权测试 M4A，核对 SHA-256 与连接方式 | 客户端安装/权限不达标则停止方案 A，不写自研穿透补洞 |
| A2. 文件队列与执行 | 电脑监听一个 `request.json`，校验音频后**自动**调用现有 CLI，产出三份 Markdown 和 `result.json`；重复请求只运行一次 | 校验失败停在可观察错误状态；不处理半文件 |
| A3. 状态与恢复 | 手机前台读到阶段和终态；手机断网、电脑重启后可读取真实状态；重复/冲突/过期请求有确定处理 | 若同步延迟使状态无法满足产品体验，记录实测后评估方案 C |
| B/C. 跨平台门槛 | iOS、原生鸿蒙、Windows 分别验证客户端可用、文件访问、后台行为和安装成本 | 哪一端不达标就只替换该端传输适配，不改模型流水线和三份文件契约 |

**原型就绪范围：**方案 A 的 Mac/Android 跨设备实验在契约上已可开始；正式 App 的自动文件访问、iOS/鸿蒙支持、云端账号与商用中继均**未通过验证**。尚需产品决定：用户是否愿意安装独立同步/VPN App，以及是否接受 iOS 仅前台同步；这两项直接影响最终传输路线。上述建议不要求现在创建 `timely_record_apps` 或 `timely_record_cloud` 仓库，也不改变当前单命令 Demo 的输入输出。
