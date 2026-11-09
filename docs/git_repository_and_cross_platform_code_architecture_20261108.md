# 离线录音产品的 Git 仓库与跨平台代码架构建议

> 调研日期：2026-11-08。适用目标：macOS、Windows、Android、iOS、原生 HarmonyOS；音频、转写和纪要在选定执行设备上本地处理。本文是下一阶段的架构决策建议，不代表移动端原生构建、后台权限或机型适配已经通过真机验证。

> **后续决策更新：**用户已明确手机和 PC 的基础本地处理及官方 App 基础功能免费；`timely_record_apps` 可在安全审查后整体开源，官方云端仍单独管理 Logto、权益、支付和远程连接。最新边界见[账号权益与三仓库专项调研](cloud_identity_entitlements_device_link_and_repo_architecture_20261108.md)，连接、文件传输与任务状态细节见[手机—电脑协议专项调研](phone_pc_connection_transfer_and_job_protocol_20261108.md)。

## 1. 决策摘要

**端侧仍建议两个并列仓库：拟公开的 `timely_record` 推理核心，可先私有开发、审查后整体开源的 `timely_record_apps` 手机和电脑产品仓库；官方云端进入开发时，再增加独立私有仓库 `timely_record_cloud`。**`apps` 在同一仓库内放 `mobile/android`、`mobile/ios`、`mobile/harmony`、`desktop/macos`、`desktop/windows`，以及共用的手机—电脑任务协议。三个目录并列放在 `/Users/qiran/LLM_Proj/microlayout/timely_record_workspace/` 下；上一级只是本机工作区。现有 `timely_record` 已搬到该工作区内，本报告不要求再次搬动，也不因本报告直接公开。

**手机还需要在不同网络下，通过互联网访问用户自己电脑上的私有服务。**手机与电脑的 Peer Job API 由 `apps` 维护；官方账号、权益、连接协商及必要中继则由未来的 `cloud` 维护。各组件分别构建和部署。

这比“全部放在当前仓库”更便于独立发布核心、端侧产品和生产云端；比“推理核心、Android、iOS、鸿蒙、Mac、Windows 各一仓库”更适合目前产品协议和任务流程仍会一起变化的阶段。GitHub 的团队访问权限按**仓库**分配，因此不能把同一公开仓库里的 `mobile/`、`desktop/` 目录当成可靠的私有边界。[GitHub 仓库权限说明](https://docs.github.com/en/organizations/managing-user-access-to-your-organizations-repositories/managing-repository-roles/managing-team-access-to-an-organization-repository)

**代码共享应以“源代码、数据契约和测试样例”为目标，不承诺一个 Python 包或一个二进制直接运行在五类系统上。**当前工程是 Mac 上的 Python 命令行流水线；`mobile` 目前表示模型方案，不能理解为已经有 Android、iOS 或 HarmonyOS App。[当前策略现状](pipeline_strategy_status_20261108.md) · [跨平台后台可行性](local_offline_background_processing_feasibility_20261108.md)

## 2. 当前工程的真实边界

当前 `run_demo.sh` 调用 Python 编排音频输入、VAD、ASR、时间对齐、说话人归属、总结和三份 Markdown 导出；配置及模型选择在 `config/`，中间产物在 `runs/`。三份用户文件是 `meeting_transcript.md`、`meeting_readable_transcript.md` 和 `meeting_minutes.md`。这些阶段、权威 `transcript.json` 和可插拔模型约束已经有基础，适合作为未来公共核心的起点。[现有 PRD](../prd/offline_recording_to_minutes_prd_and_technical_selection.md) · [当前实现](../src/timely_record.py)

但当前代码同时依赖本机解释器、FFmpeg 和按平台编译的第三方运行器，不能将现有 Mac 环境复制进手机 App。Python 官方文档说明 Android/iOS 的 Python 要**嵌入 App**；iOS 对子进程与二进制扩展还有明确限制。故“纯 Python 让所有手机用同一个包”不是本项目可直接采用的产品路线；可以继续保留 Python 作为 PC 参考实现和评测工具，再逐阶段验证移动端可复用的原生实现。[Python on Android](https://docs.python.org/3.13/using/android.html) · [Python on iOS](https://docs.python.org/3.13/using/ios.html) · [移动平台 API 可用性](https://docs.python.org/3.13/library/intro.html#mobile-availability)

本地盘点时当前目录**尚未初始化为 Git 仓库**。因此“拆仓”目前是确定公开/私有边界和后续初始化路径，并非已有仓库的大规模历史迁移。

## 3. 仓库方案比较

| 方案 | 优点 | 主要代价与风险 | 判断 |
|---|---|---|---|
| 一个仓库：当前目录加 `mobile/`、`desktop/` | 改动最少、端到端联调方便 | 核心与端侧产品发布节奏耦合；若云端也放入，则生产权限与历史审查复杂 | **不选**；即使核心和端侧都开源，仍可分别发布 |
| **三个目标仓库：公开核心 + 可公开端侧产品 + 私有官方云端** | 端侧联调便利；账号/权益/收付款的部署与访问权限可独立管理 | 需要版本化两类接口，并做跨仓兼容测试 | **更新后的目标结构；云端本期不建** |
| 三个仓库：公开核心 + 私有 mobile + 私有 desktop | 两端独立权限和发布周期 | 局域网协议、账号策略和集成测试需要第三处所有权；协议变更易产生版本错配 | 等团队和发布流程真正分离后再考虑 |
| 每个 OS 一个仓库 | 各平台完全自治 | 重复维护公共行为、契约漂移和兼容矩阵膨胀 | 当前不选；机型差异不构成拆仓理由 |

推荐的本机布局：

```text
/Users/qiran/LLM_Proj/microlayout/timely_record_workspace/ # 工作区，不是 Git 仓库
├── timely_record/                         # 将来公开：推理核心及参考 CLI
│   ├── src/                               # 现有 Python 参考实现，逐步模块化
│   ├── config/                            # 模型配置、能力描述；不放权重
│   ├── contracts/                         # 未来：版本化转写/运行结果格式
│   ├── portable/                          # 未来且经过验证后：可移植的原生模块
│   ├── tests/                              # 不含真实用户录音的测试
│   └── docs/
├── timely_record_apps/                    # 可先私有开发、审查后整体开源：产品组件
│   ├── mobile/
│   │   ├── android/                       # Kotlin：界面、任务、JNI/模型桥接
│   │   ├── ios/                           # Swift：界面、后台任务、模型桥接
│   │   └── harmony/                       # ArkTS：界面、长任务、Node-API 桥接
│   ├── desktop/
│   │   ├── macos/                         # Mac 宿主、安装和本地任务管理
│   │   └── windows/                       # Windows 宿主、安装和本地任务管理
│   ├── shared/peer_job_protocol/          # 手机 ↔ 电脑的任务协议
│   └── integration_tests/                 # 真机/PC、离线、跨版本联调
└── timely_record_cloud/                   # 本期不建；未来私有：官方云端
    ├── identity/                          # Logto 部署与账号映射
    ├── entitlements/                      # 统一权益
    ├── payments/                          # 支付渠道接入与对账
    └── connection/                        # 设备目录、连接协商与必要中继
```

这是**目标所有权布局**，不是要求现在就创建所有空目录。`timely_record_cloud` 到云端开发时再建。模型文件、用户录音、转写结果及私有密钥都不进入任一仓库。端侧仓库通过明确的发行版本/提交哈希消费公开核心；云端与端侧通过版本化 API 协作。

```mermaid
flowchart LR
    C[公开核心仓库<br/>阶段契约、模型适配、参考 CLI] --> P[可公开产品仓库<br/>固定核心版本]
    P --> M[Android / iOS / HarmonyOS<br/>各自构建本地执行组件]
    P --> D[macOS / Windows<br/>各自构建本地工作进程]
    M <-->|配对后局域网直连或远程连接| D
    P <-->|版本化账号 / 权益 / 设备 API| A[未来独立的云端仓库<br/>Logto、权益、支付、连接协商]
```

### 3.1 两个端侧仓库各自负责什么

| 边界 | `timely_record`（拟公开） | `timely_record_apps`（可公开候选） |
|---|---|---|
| 核心能力 | 音频规范化、流水线、模型适配器接口、转写/纪要生成、参考 CLI、离线评测 | 调用核心并管理本机任务、权限、生命周期、进度、取消/恢复 |
| 对外契约 | `transcript.json`、模型与运行 manifest、三份文档格式、错误码、版本兼容规则 | UI 状态、设备配对、手机—电脑 Job API、云端账号/权益客户端 |
| 平台代码 | 与 UI/账号无关且**实际移植成功**的推理内核或桥接示例可进入核心 | Android 前台服务、iOS BackgroundTasks、HarmonyOS 长时任务、各 OS 包装与签名 |
| 测试数据 | 已获许可的公开/合成小样例与契约测试 | 私有录音、真实设备矩阵、账号和局域网安全测试 |

`timely_record` 是**能力所有者**，不必被定义成所有系统可直接链接的一个“万能执行器”。产品里的本地执行器可由公开内核和各端私有宿主组合：Android 的 JNI、iOS 的原生库调用、鸿蒙的 Node-API 桥接、Mac/Windows 的本地工作进程，最终是各平台分别构建和测试的产物。Android 官方支持用 NDK 将 C/C++ 编译为 App 内原生库并由 Kotlin/Java 通过 JNI 调用；鸿蒙官方也明确给出 ArkTS 与 C/C++ 通过 Node-API 交互的路径，但其 NDK 不覆盖全部 ArkTS 系统能力。[Android NDK](https://developer.android.google.cn/studio/projects/add-native-code?hl=en) · [HarmonyOS NDK](https://developer.huawei.com/consumer/en/doc/harmonyos-guides-V5/ndk-development-overview-V5/) · [HarmonyOS Node-API](https://developer.huawei.com/consumer/en/doc/harmonyos-guides/napi-introduction/)

电脑端可先沿用 Python 推理工作进程，但 macOS 与 Windows 必须分别锁定依赖、编译或下载对应平台运行器，并分别做离线启动与恢复测试；Mac 的现有 Intel 环境不是 Windows 安装包。只有某个阶段在三端都证明可移植、且维护收益明显时，才把该阶段下沉为公共原生库。平台桥接层仍归产品仓库管理。[电脑端现状与验证边界](local_offline_background_processing_feasibility_20261108.md)

## 4. 手机技术路线：共享到哪一层

| 路线 | Android / iOS 复用 | HarmonyOS 适配 | 对本项目的判断 |
|---|---|---|---|
| 原生 Kotlin + Swift + ArkTS | 界面代码复用少；可共享契约及经过验证的 C/C++ 推理模块 | 原生支持、可直接接系统能力 | **首轮验证默认路线**：后台任务和推理适配的行为最可观察，代价是更多界面代码 |
| Kotlin Multiplatform（KMP） | 官方把 Android、iOS、Desktop JVM 列为稳定的代码共享目标；可考虑共享纯业务规则 | HarmonyOS 不在官方稳定目标表内，不能预设同一份 KMP App 可发布 | 等 Android/iOS 的任务状态、权限和错误处理稳定后，抽取**确实重复**的纯逻辑；后台任务仍逐端实现 |
| Flutter | 官方支持 Android、iOS、macOS、Windows；界面复用较多 | HarmonyOS 不在 Flutter 官方支持平台列表内；社区移植须另做维护与发布评估 | 可作 UI 开发速度的备选；原生后台任务、模型执行仍要桥接，且当前 Intel Mac 需注意官方的 macOS x64 支持变化 |
| 嵌入 Python | 可以复用部分纯 Python 编排/格式化逻辑 | 未找到可作为本产品依据的官方 HarmonyOS Python App 交付路线 | 继续用于 PC Demo 和研究；**不作为三端统一打包的基础假设** |

KMP 共享代码不等于共享平台 API；Flutter 官方同样把原生能力经平台通道/绑定交给宿主实现。最需要保障的后台任务、模型推理、系统通知、文件访问和局域网权限恰恰属于这部分。UI 框架选择也不应被误当成 ASR 推理速度选择：只要模型在同等原生运行器中执行，主要性能差异应由模型、量化、算子和设备决定；Flutter/KMP 的桥接和生命周期成本仍须实测。[KMP 支持矩阵](https://kotlinlang.org/docs/multiplatform/supported-platforms.html) · [Flutter 支持矩阵](https://docs.flutter.dev/reference/supported-platforms) · [Flutter 平台通道](https://docs.flutter.dev/platform-integration/platform-channels)

**建议先用原生壳验证 Android/iOS/HarmonyOS 的任务与模型最小闭环，再决定是否引入 KMP 共享业务层或 Flutter 共享界面。**如果未来选择 KMP，可以在端侧产品仓库新增 `mobile/shared_kmp/`，而不改变公开核心与私有产品的仓库边界。若 Flutter 团队和界面复用收益更强，也只改变端侧仓库内部实现，公开核心的契约不受影响。鸿蒙端在得到官方支持与真机结果前保持 ArkTS 原生路径，不把社区跨端实现写入交付承诺。

## 5. 本地任务、局域网与账号的边界

**任务平台首先是每台设备内部的持久任务管理器，不等同于一个必须在线的中央服务器。**手机或电脑收到用户发起的任务后保存输入引用/快照、任务状态和检查点；具体后台执行机会由各 OS 适配器提供。界面回来时读同一份持久状态。该设计与[后台处理可行性报告](local_offline_background_processing_feasibility_20261108.md)一致，也避免以“永久守护进程”作为架构前提。

局域网连接是**可选的跨设备执行/查看通道**：例如手机把任务交给用户已配对的电脑，电脑返回进度和三份文档。它不改变“在选定设备上本地推理”的原则；必须在产品上明确显示执行设备，不能把手机本地和电脑代处理混成同一种模式。跨设备**任务与结果契约**由端侧产品仓库统一拥有，避免 mobile 与 desktop 各自定义一套。首个 Mac/Android 原型优先用 Syncthing 同步文件队列，复用现成发现、加密与跨网同步；HTTP Job API 是同步工具在目标平台或体验上不达标时的备用适配。契约字段包括 `protocol_version`、`job_id`、输入哈希、执行设备、模型/配置、状态、阶段、错误码与三份结果清单。详见[开源项目复用选型](phone_pc_connection_transfer_and_job_protocol_20261108.md)。

Logto 适合管理**在线账号身份**；官方云端的自有权益服务再把各支付渠道的已核实交易映射为可用能力。Logto 的原生应用流程通过系统浏览器登录，并要求 PKCE。如果“完全离线也可处理本机录音”仍是产品承诺，首次登录、权益刷新或令牌过期时的网络依赖必须被单独设计，不能让账号服务成为免费本地推理的隐含前置条件。设备配对和任务授权还需有独立机制。细节见[账号权益专项调研](cloud_identity_entitlements_device_link_and_repo_architecture_20261108.md)。[Logto 原生登录说明](https://docs.logto.io/concepts/sign-in-experience) · [Google Play 跨端权益生命周期](https://developer.android.google.cn/google/play/billing/lifecycle?hl=en)

### 5.1 跨互联网访问：同仓开发，分开部署

手机不在家、跨互联网访问自己的电脑时，应拆成三件事：**身份**（谁在用手机）、**连通**（手机如何找到并接通电脑）、**授权**（这台电脑允许此身份/设备做什么）。Logto 解决账号登录和部分 API 授权基础，但不会自动穿透家庭 NAT、唤醒已休眠电脑，或替电脑判断某个 `job_id` 的归属。Logto 将原生 App 视为无法保守客户端密钥的 public client，要求 PKCE；其 API 文档也要求服务端检查签名、签发者、受众、有效期和权限。即使这些均通过，电脑端仍要逐作业判断访问权，不能只凭“已登录同一个账号”或客户端传来的作业 ID 放行。[Logto 客户端类型](https://docs.logto.io/integrate-logto/application-data-structure) · [Logto 令牌验证](https://docs.logto.io/authorization/validate-access-tokens) · [OWASP 对象级授权](https://api-security.owasp.org/editions/2023/en/0xa1-broken-object-level-authorization/)

| 远程连通路线 | 适合阶段 | 对本产品的取舍 |
|---|---|---|
| Syncthing 自带发现、直连/中继与文件同步 | **Mac/Android 首个跨设备原型** | 不写新网络服务；电脑只需文件队列监听脚本。官方 Android App 已停维护，iOS 要用第三方 App，原生鸿蒙仍待验证，不能直接定为全平台产品方案。[详细选型](phone_pc_connection_transfer_and_job_protocol_20261108.md) |
| 用户自行安装 NetBird/Tailscale 覆盖网络，手机访问电脑上的任务服务 | **备用原型/产品候选** | 复用现成穿透与中继，但仍需标准文件传输和任务适配；原生鸿蒙支持待验证。[NetBird 架构](https://docs.netbird.io/about-netbird/how-netbird-works) |
| 官方运营连接服务 | **未来候选** | 优先部署/集成成熟开源连接栈（如自托管 NetBird），不预设自写穿透/中继协议；账号、设备授权和权益仍由官方服务负责。 |
| 让用户把电脑服务端口直接暴露到公网 | 只适合有能力自行管理公网入口的高级用户 | 路由器、动态地址、证书、更新和暴露面均由用户/产品承担；**不作为消费级默认路径**。 |

推荐顺序是：先用 Syncthing 文件队列验证局域网和跨互联网完整链路；若目标系统或后台体验不达标，再评估 NetBird/Tailscale 加标准传输组件；不把自建网络协议作为默认后续步骤。电脑离线、休眠或用户关闭服务时，手机应明确显示不可达与可重试状态，不能把“账号登录成功”显示成“电脑已连接”。远程访问需要网络，但**模型推理仍可只在用户手机或电脑本机进行**；如使用中继，需明确其可见的内容与元数据。

**更新后的仓库边界：**手机—电脑任务契约及 Syncthing 文件队列/未来 HTTP 适配由 `timely_record_apps` 维护；未来若官方运营设备目录、连接服务或中继，其集成、账号和权益由 `timely_record_cloud` 维护，优先复用开源连接栈。云端本期不建。详细理由与支付渠道见[专项调研](cloud_identity_entitlements_device_link_and_repo_architecture_20261108.md)。

## 6. 开源、安全与商业化

**开源本身不构成局域网或 Logto 的安全漏洞；闭源也不保证客户端逻辑和凭据安全。**移动端二进制可被逆向分析，不能把“看不到源码”当成授权、付费或加密的安全边界。公开核心可增强外部审查、模型适配贡献和透明度；端侧产品仓库保留 UI 与设备集成节奏，未来云端仓库独立管理账号权益和收付款，是合理的商业选择，而非局域网安全的必要条件。[OWASP 移动端逆向说明](https://mas.owasp.org/MASTG/0x04c-Tampering-and-Reverse-Engineering/)

无论产品代码是否公开，局域网通信都需要：首次配对时让用户核对设备身份；每次连接认证对端和操作权限；音频/转写传输加密并校验完整性；服务端限制可访问的作业和文件范围；令牌能撤销，防止重复提交和越权读取；设备发现不等于自动信任。具体 TLS/配对方案要在威胁模型与真机原型中选择，不能把网络层默认明文或把长期私钥硬编码在 App 里。iOS 的局域网访问另有系统隐私权限要求。[OWASP MASVS 网络安全](https://mas.owasp.org/MASVS/08-MASVS-NETWORK/) · [Apple 局域网隐私](https://developer.apple.com/documentation/technotes/tn3179-understanding-local-network-privacy)

部署上，电脑端局域网服务默认只监听本机；用户主动开启“允许手机连接”并完成配对后，才开放经认证的局域网入口。手机端的账号令牌及设备私钥放系统安全存储，电脑端使用系统凭据库；公开仓库与 App 包均不得包含 Logto 管理密钥或固定的服务端私钥。公开协议细节也不会代替这些运行时控制。

拟公开仓库前必须做**内容与历史审查**。本工程 `data/test/20240430_095504.m4a`、`runs/`、`outputs/` 可能包含真实会议内容；`model_store/`、`deps_store/` 则含大文件和各自许可证。它们都不应随公开 Git 提交。检查文档中是否引用了私密转写片段、用户名/本机路径或账号信息；测试改用获授权的脱敏或合成样例。`.gitignore` 只防止之后的误加入，不能删除已进入历史的内容；GitHub 明确说明删除文件后敏感数据仍可能在 Git 历史里。由于当前目录还不是 Git 仓库，优先从**审查后的干净首个提交**开始，而不是先把整个工作区 `git add .`。[GitHub 敏感历史处理](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository)

开源许可证需在发布前结合第三方依赖及模型各自许可决定。公开源码的许可证**不会自动授予模型权重或第三方库的再分发权**；核心包应发布软件物料与模型来源清单，模型权重继续独立下载/校验。若端侧 App 在公开前一段时间私有开发，仍须评估其与公共核心许可证的兼容性。

### 6.1 手机、电脑是否开源：免费基础能力与云端安全分开判断

**核心审查后开放；手机 App 与电脑服务基础功能免费，并可在安全审查后整体开源；官方生产云端独立保持私有。**端侧先私有开发只是发布准备状态，不是保护云端调用的安全机制。原生 App 不能保守客户端密钥；云端必须独立校验令牌、权益与设备，电脑还须逐任务和逐文件授权。[Logto 客户端类型](https://docs.logto.io/integrate-logto/application-data-structure) · [OWASP 对象级授权](https://api-security.owasp.org/editions/2023/en/0xa1-broken-object-level-authorization/)

| 端侧仓库发布选择 | 可能的收益 | 需要接受的代价与前提 |
|---|---|---|
| 核心先开放，`apps` 暂时私有开发 | 先建立安全、跨平台与协议测试 | 私有只是开发阶段选择；不能用它保护云端密钥或把本地基础能力收费 |
| **手机和电脑一起开放，官方云端独立私有** | 用户可审查录音流向、贡献设备适配；同仓保留端到端协议联调 | 要审查历史、第三方许可和构建配置；云端逐请求验权并维护公开协议兼容性 |
| 只开放手机或电脑一端 | 可分阶段发布 | 需要拆分端侧仓库或建立独立发布历史，维护跨仓协议兼容性 |

在基础本地能力免费的既定前提下，**手机和电脑端一起开源**是合理目标候选。公开 Peer Job API 后，用户可自行用覆盖网络跨网提交任务；官方若收费，应针对其实际运营的设备发现、连接协商、中继、通知或支持，不能把所有远程操作本身当作不可绕过的付费边界。详见[连接与任务协议专项调研](phone_pc_connection_transfer_and_job_protocol_20261108.md)。决定云端安全性的关键是服务端验权、电脑逐对象授权、配对撤销、加密与更新，而非客户端闭源。[Tailscale 设备连接](https://tailscale.com/docs/reference/device-connectivity) · [OWASP 移动网络安全](https://mas.owasp.org/MASVS/08-MASVS-NETWORK/)

未来若只公开手机或电脑其中一部分，**不要把整个 `timely_record_apps` 仓库直接切为 public**；先把将公开的组件及其依赖整理为独立仓库，从清理后的代码建立公开历史。若两端共同公开，可保留单仓，但发布前仍须审查完整历史。官方账号权益、付费和中继实现属于独立云端仓库，可保持私有。GitHub 改变仓库可见性会使工作流历史/日志等内容对公众可见，不能依赖目录名或 `.gitignore` 控制已提交内容。[GitHub 可见性变更说明](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility)

## 7. 机型差异：代码放哪里

机型被系统限制后台执行时，优先调整端侧产品仓库中的**平台策略适配器和能力表**，不为每个手机型号新建 Git 仓库，也不复制推理核心：

```text
mobile/android/background/      # 前台服务、长时 Worker、前台限定降级
mobile/ios/background/          # Continued Processing、旧版前台/延迟模式
mobile/harmony/background/      # 获准长时任务、未获准时的前台模式
mobile/*/capabilities/          # 系统版本、设备资源、可用加速器与实测结果
integration_tests/devices/      # 机型/系统版本/模型/后台行为矩阵
```

能力决策按“系统版本 → 官方 API/权限 → 当前设备资源 → 已测配置”逐级判断；对未验证设备保守降级为**前台处理、可暂停恢复或电脑代处理（用户明确选择）**。用户在界面看到当前执行模式及其限制。只有当特定芯片/ABI 必须单独构建原生模型库时才增加构建变体；即便如此仍保留同一仓库和版本化适配器接口。不要用不受支持的保活技巧绕开系统限制。Android、iOS、HarmonyOS 的后台机制和未证实边界见[专项调研](local_offline_background_processing_feasibility_20261108.md)。

## 8. 跨仓契约与升级规则

1. **公共核心定义稳定输入/输出。**至少版本化音频输入描述、`transcript.json`、运行 manifest、模型配置/能力描述、三份 Markdown 的生成规则和错误码。公开契约只含匿名 speaker、时间戳、阶段与结果，不含账号或局域网授权字段。
2. **端侧产品定义手机—电脑任务协议。**`start/get/cancel/resume` 等产品动作映射到核心执行请求；持久任务记录由电脑/手机执行端负责。以后若希望第三方客户端接入，可单独公开协议规范。
3. **官方云端定义账号、权益与设备目录 API。**云端负责支付事件及能力判定，不接收会议明文；其 API 需要支持旧版手机/电脑客户端。云端本期不建。
4. **每次集成都固定版本。**端侧仓库记录公共核心的 tag/commit、构建平台、模型/配置 ID、契约版本和校验值；接入云端后再固定 API 兼容窗口。旧任务恢复时先核对输入、模型和检查点版本。
5. **独立验证、联合验证都要有。**核心 CI 验证格式契约与模型适配器；端侧 CI 验证各端构建与任务管理；联合测试验证同一公开样例从手机/电脑入口到三份文件、离线运行、取消恢复、未授权设备拒绝与跨版本兼容。云端阶段还需验证支付通知重复/乱序及权益撤销。当前 Mac 上的 `target=host` 不能替代各手机真机和 Windows 验证。

若后续手机和电脑团队拥有独立发布节奏，且局域网协议已经稳定，可再把 `timely_record_apps` 拆成两个私有仓库，并将协议发布为独立、固定版本的私有包。**拆分触发条件是权限、团队所有权或发布节奏真实分离，不是出现某个特殊机型。**

## 9. 最小落地顺序与决策门槛

| 切片 | 可交付结果 | 必须通过的检查 |
|---|---|---|
| A. 公开边界准备 | 清点现有代码、测试音频、文档、依赖及许可证；确定干净的公开提交范围 | 无真实会议文件、衍生文本、权重、账号凭据进入拟公开 Git 历史 |
| B. 核心契约固定 | 从当前 JSON/CLI 提炼版本化 schema、错误码及兼容样例；保留现有命令可运行 | 旧的三份 Markdown 与 `transcript.json` 行为不因拆分回退 |
| C. 端侧产品骨架 | 并列建立 `timely_record_apps`，先接 Android 和 Mac；固定公共核心版本 | 两端可读取同一任务/结果契约，离线本机任务不依赖 Logto 登录 |
| D. 原生端可行性 | 在 Android、iOS、HarmonyOS 分别打通“加载小模型/处理短音频/任务可恢复”最小原型 | 用真机确认运行器、内存、后台 API 与系统权限；失败可前台或用户选电脑模式 |
| E. 局域网协作 | 在端侧仓库定义配对、授权、传输和跨版本测试 | 未配对或越权设备不能读取录音/纪要；断网时本机任务行为符合产品承诺 |
| F. 官方云端与收费 | 当产品进入该阶段，创建 `timely_record_cloud`，接入账号、设备目录、权益和适用的支付渠道 | 云端故障不阻断承诺免费的本地能力；跨端权益、退款和设备撤销能验证 |

**现在的具体建议：先维持当前目录，完成公开清单与核心契约整理；新增并列的端侧产品仓库时再放 mobile、desktop 代码。** 不要为了未来开源而提前把现有 Python 全部重写成 C++，也不要把“跨端 UI 框架”当作“三端本地模型运行器”的替代。首个必须用真机回答的门槛是各平台上实际可用的推理运行器与后台任务组合；仓库结构允许失败时仅替换对应适配器和执行模式。

## 10. 证据范围

本报告复用了本项目 2026-11-08 的[后台处理调研](local_offline_background_processing_feasibility_20261108.md)，并在同日核对 Python、KMP、Flutter、Android、HarmonyOS、Logto、OWASP、GitHub 的官方文档。上述链接为关键一手来源。鸿蒙文档正文在普通 HTML 抓取中由脚本动态加载，因此以官方页面索引的正文核对其 NDK/Node-API 路径；这仍需 DevEco Studio 原型验证。仓库数量、端侧产品单仓、原生壳优先及协议所有权是**基于来源和当前项目状态作出的架构推论**，不是任何平台厂商强制的唯一实现。
