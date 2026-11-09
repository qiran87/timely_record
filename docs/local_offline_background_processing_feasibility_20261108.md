# 本地录音转写与纪要：跨平台后台处理可行性调研

> 调研日期：2026-11-08（America/New_York）  
> 目标平台：macOS、Windows、Android、iOS、原生 HarmonyOS 手机。  
> 产品前提：用户选择已有录音，所有 ASR、说话人识别、总结模型及推理均在本机完成；运行期间不依赖云端推理。本文研究后台运行资格与产品架构，**不估算具体模型处理时长或效果**。

## 1. 结论先行

**产品可以追求“用户发起处理后切换 App、锁屏，任务尽可能继续；若系统中断，下次可恢复”，不应承诺“一个独立程序永久常驻后台、无论系统和用户如何操作都不断运行”。**移动系统提供的是受场景、权限、资源和用户控制约束的任务窗口，不是普通应用的永久守护进程。[Android 前台服务概述](https://developer.android.google.cn/develop/background-work/services/fgs?hl=en) · [Apple 长任务](https://developer.apple.com/documentation/backgroundtasks/performing-long-running-tasks-on-ios-and-ipados) · [HarmonyOS 长时任务](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-Guides/continuous-task/)

| 平台 | 用户发起后切后台继续本地推理 | 能否承诺永远常驻 | 当前产品判断 |
|---|---|---|---|
| macOS、Windows | 可用普通本地进程/工作进程；仍受睡眠、关机和用户结束影响 | 否 | **可行**，需做任务恢复和本地模型打包。 |
| Android | 有前台服务；WorkManager 也明确支持长时本地 ML 工作，但使用前台服务并受系统配额约束 | 否 | **可行性较高**；要选真实业务对应的服务类型、显示通知，并处理时限与用户停止。 |
| iOS 26 及以上 | `BGContinuedProcessingTask` 支持前台由用户启动、切后台后继续的长任务 | 否 | **有条件可行**；系统可能排队、过期或终止，后台 GPU 还取决于授权和设备支持。 |
| iOS 25 及以下 | `BGProcessingTask` 可由系统在设备空闲时调度，无法保证“用户启动后立即持续处理” | 否 | 对**立即后台继续**的承诺不合适；可做前台处理、延迟处理和断点恢复。 |
| 原生 HarmonyOS 手机 | 存在“特殊场景处理”长时任务及媒体处理子类型，但需受限 ACL 权限和场景审核 | 否 | **条件未证实**：官方示例是后台导出媒体文件，尚不能据此认定“录音转文字＋纪要”会获准。应先申请/确认，再决定后台承诺。 |

这里的“可行”指**有官方支持的实现路径**，不是已经在本项目真机通过。本项目现有 mobile/PC Demo 都是在 Mac `target=host` 上验证的模型方案；`mobile` 不等于 Android App，更不等于 iOS 或 HarmonyOS 原生程序。[当前管线快照](pipeline_strategy_status_20261108.md)

## 2. 先拆开三个常被混为一谈的问题

1. **模型能否离线运行？**这取决于目标平台是否有对应的模型运行器、算子、内存和加速器适配。当前 `run_demo.sh` 使用项目 Python 环境；不能把这份 Python/Intel Mac 二进制直接搬到 iPhone 或原生 HarmonyOS 手机。[当前启动脚本](../run_demo.sh) · [当前模型配置](../config/models.lock.json)
2. **用户离开 App 后，系统是否给计算时间？**这是本文重点。三端规则不同；后台资格必须匹配真实业务，不由“模型已经放在本地”自动获得。
3. **任务被中断后能否从进度继续？**这是产品能否可靠交付的独立问题。即使拿到后台执行资格，也必须设计持久化状态、取消、重试、模型资源释放和原子输出。

“主程序非常驻、每 5 秒检查后台程序”可作为**界面在前台打开时**的交互策略：打开立即读一次，之后可按需订阅状态或每 5 秒刷新。界面关闭/挂起时，不应要求它每 5 秒被唤醒；真正执行任务的组件写入持久化进度，并用平台通知、Live Activity 或实况窗向用户报告。重新打开 App 时再读取当前状态。UI 和执行器可以是同一 App 的不同组件，**不要求、也不依赖一个系统外的永久后台守护进程**。

## 3. Android：有明确的后台处理路线

### 3.1 可用机制

用户在界面内点击“开始处理”后，可启动与业务匹配的 **Foreground Service（前台服务）**，在通知栏持续显示任务状态。Android 官方将 `mediaProcessing` 描述为对媒体资产做耗时处理的服务类型；`dataSync` 的说明也包含本地文件处理。因此两者是需要按最终业务和发布要求核对的**候选类型**，不能仅凭名称认定“音频 ASR＋纪要”必然获准，更不能伪装成正在播放或录音。[服务类型与适用说明](https://developer.android.google.cn/develop/background-work/services/fgs/service-types?hl=en)

官方的 **WorkManager 长时 Worker** 文档明确把“本地 ML 模型计算”列为示例，允许超过 10 分钟的工作；其实现仍在底层使用前台服务并展示通知。因此它解决了作业编排与状态管理问题，**没有绕开前台服务政策**。[WorkManager 长时任务](https://developer.android.google.cn/develop/background-work/background-tasks/persistent/how-to/long-running?hl=en)

### 3.2 限制与产品影响

- 从 Android 12 起，普通应用在已经处于后台时启动前台服务受到限制。最清晰的入口是**用户在可见界面中主动开始**，随后切后台；不能设计为任意时刻悄悄拉起重模型任务。[后台启动限制](https://developer.android.google.cn/develop/background-work/services/fgs/restrictions-bg-start?hl=en)
- 面向 Android 15 及以上目标版本，`mediaProcessing` 与 `dataSync` 各有**每 24 小时累计 6 小时的后台前台服务时限**；超时必须及时停止。这是系统配额，不是本项目模型耗时估算。[前台服务超时](https://developer.android.google.cn/develop/background-work/services/fgs/timeout?hl=en)
- Android 16 还对 JobScheduler/WorkManager 等作业增加运行配额约束，即使作业同时使用前台服务也要考虑。若采用 WorkManager，须把这一配额与前台服务自身的时限**分别验证**。[Android 16 作业配额](https://developer.android.google.cn/about/versions/16/behavior-changes-all?hl=en)
- 用户可在系统“活跃应用”界面停止整个应用，系统不会保证给应用停止前的回调。因此必须依赖提前落盘的检查点，而不是只在服务退出时才保存。[用户停止前台服务](https://developer.android.google.cn/develop/background-work/services/fgs/handle-user-stopping?hl=en)

**判断：**Android 是本项目首先做产品级后台验证的合理平台。首轮可分别试验直接前台服务与 WorkManager 长时 Worker，但要以**真实的录音处理场景和当前目标 SDK**核对服务类型及发布政策。对普通消费者，不应把 root、设备管理特权或关闭系统保护当作必要步骤。

## 4. iOS：iOS 26 带来关键能力，但仍不是常驻进程

### 4.1 iOS 26 及以上

Apple 的 `BGContinuedProcessingTask` 从 **iOS 26** 起提供：应用在前台响应用户操作提交长任务，用户切到后台后可继续执行，包括 CPU 密集型处理；系统可立即开始，也可能因资源紧张排队。系统通过 Live Activity 展示进度，用户可以取消；任务可能因资源限制被终止，因此应用要提供真实进度和过期处理。用户在 App 切换器中关闭 App 时，运行中的此类任务会被取消，且不保证收到取消通知。[API 可用版本与终止行为](https://developer.apple.com/documentation/backgroundtasks/bgcontinuedprocessingtask) · [完整使用方式与强制关闭行为](https://developer.apple.com/documentation/backgroundtasks/performing-long-running-tasks-on-ios-and-ipados)

这条路线与“用户选一个录音并点击开始，之后锁屏/切 App”**在任务形态上匹配**。但这只是系统提供执行机会，不能据文档保证任意长度的 ASR＋说话人识别＋LLM 总结都必然一次跑完；必须允许排队、取消、资源回收和继续处理。

后台 **GPU** 需 `Background GPU Access` capability/entitlement，且设备运行时报告支持该资源；不能以“手机有 GPU”推断后台 GPU 可用。先以 CPU 可运行作为兼容基线，再对实际目标机型验证后台加速能力。Apple 的文档另列“Background Inference”能力，但相关资料标为 **Beta**；不能把该测试期能力当成当前稳定版统一承诺。[后台 GPU 条件](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.developer.background-tasks.continued-processing.gpu) · [后台推理 Beta 说明](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.developer.background-tasks.continued-processing.inference)

### 4.2 较旧 iOS 的退路

`BGProcessingTask` 能由系统在后台安排较长的数据处理，但**只在设备空闲时运行**，用户开始使用设备时系统可终止任务；它适合“稍后处理”，不适合保证“点开始、立刻切后台、持续跑到完成”。`beginBackgroundTask` 只是在 App 退后台时争取额外收尾时间，也不是任意时长的推理许可证。[BGProcessingTask](https://developer.apple.com/documentation/backgroundtasks/bgprocessingtask) · [短暂延长后台运行](https://developer.apple.com/documentation/uikit/extending-your-app-s-background-execution-time)

**判断：**若产品要承诺“用户发起后立即切后台继续”，应把 **iOS 26+** 作为首个明确验证目标；旧版本提供前台处理、系统允许时延后处理，以及中断后的续跑体验。用静音播放或伪造录音来获得后台音频模式既不符合真实业务，也与 Apple 对后台模式用途的审核规则冲突。[App Store Review Guidelines §2.5.4](https://developer.apple.com/app-store/review/guidelines/)

## 5. 原生 HarmonyOS 手机：能力已出现，准入仍是关键风险

### 5.1 官方机制和边界

HarmonyOS 的**长时任务**允许真实、用户可感知的业务在切后台后继续运行，并绑定通知；系统会核对所申请类型与实际业务，通知被用户移除或任务与声明不符时可停止、挂起或终止任务。[长时任务类型与校验](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-Guides/continuous-task/)

对本产品最相关的两类是：

- `TASK_KEEPING` 是计算任务，但手机普通应用**不能默认使用**。新版文档注明，非 PC/2in1 设备需获得 `ohos.permission.KEEP_BACKGROUND_RUNNING_SYSTEM` 这一受限 ACL 权限；官方受限权限列表给出的可申请示例是商家版应用自动接单，**没有直接列本地录音转写**。[长时任务类型](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-Guides/continuous-task/) · [受限开放权限](https://developer.huawei.com/consumer/cn/doc/harmonyos-guides/restricted-permissions/)
- 从 API 22 起，Phone/Tablet 有 `MODE_SPECIAL_SCENARIO_PROCESSING` 特殊场景类型及媒体处理子类型；官方给出的示例是**后台导出媒体文件**，并有视频导出、锁屏后继续、展示实况窗的完整最佳实践。从 API 24 起，使用该类型需申请 `ohos.permission.KEEP_BACKGROUND_RUNNING_SPECIAL_SCENARIO` 受限 ACL 权限。该权限需在开发者中心按**具体应用场景**申请和审核，发布 Profile 也要包含它；用户授权和后台通知仍是另一个层面的要求。[特殊场景最佳实践](https://developer.huawei.com/consumer/cn/doc/best-practices/bpta-video-background-export/) · [后台任务 API](https://developer.huawei.com/consumer/cn/doc/harmonyos-references/js-apis-resourceschedule-backgroundtaskmanager/) · [ACL 申请流程](https://developer.huawei.com/consumer/cn/doc/app/agc-help-apply-acl-0000002394212138/)

**关键未决点：**“解码已有音频并生成文字、纪要文件”与“导出媒体文件”有相似的媒体输入和重计算过程，但**输出不是媒体文件**。截至本次查阅的官方说明，没有找到直接确认该场景属于特殊场景媒体处理、且可取得该 ACL 的条款。因此不能把视频导出的成功路径直接当成本产品的发布许可；需向华为确认或以真实用途提交权限申请，并在目标手机上验证。官方 ACL 文档也强调，获批权限的使用场景超范围会影响调试或上架。[特殊场景可申请范围](https://developer.huawei.com/consumer/cn/doc/harmonyos-guides/restricted-permissions/) · [ACL 管理](https://developer.huawei.com/consumer/cn/doc/app/agc-help-apply-acl-0000002394212138/)

延迟任务适合系统择机调度的数据处理，但官方最佳实践写明单次回调有时长上限，**不能直接替代长时连续推理**。申请播放、录制或数据传输类型来掩盖纯 ASR/LLM 计算也不可靠：系统会校验真实业务，后台负载持续高于该类型典型负载时可挂起或终止。[后台任务合理使用](https://developer.huawei.com/consumer/cn/doc/best-practices/bpta-use-of-background-tasks/) · [长时任务运行限制](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-Guides/continuous-task/)

**判断：**原生 HarmonyOS 的手机后台连续处理是**有路径但尚未获证实**。先完成 ACL 场景确认和小型真机原型；若未获准，仍可做**本地前台处理＋自动保存进度＋返回时续跑**，或保留 PC 本地方案作为用户选择。不要把鸿蒙手机和 Android 兼容层混为同一个实现目标。

## 6. PC：后台限制较少，但仍需可靠作业管理

macOS 和 Windows 可运行本地进程完成离线模型推理，不需要移动端那种按业务类型申请后台任务资格。仍需处理系统睡眠、关机、用户退出、模型文件缺失及跨进程恢复。macOS 的 `ProcessInfo` 活动提示和 Windows 的 `SetThreadExecutionState` 可在适当范围内提示系统当前有用户请求的工作，但都不构成对主动关机或用户强制结束的保证。[Apple ProcessInfo](https://developer.apple.com/documentation/foundation/processinfo) · [Windows 睡眠规则](https://learn.microsoft.com/en-us/windows/win32/power/system-sleep-criteria)

本项目已经证明当前 Intel Mac 上有可运行的 PC 候选；**Windows 的依赖、模型运行和打包尚需单独验证**。Mac 的现有 Python 环境、二进制和路径不能直接作为 Windows 交付物。[当前管线快照](pipeline_strategy_status_20261108.md)

## 7. 建议的统一产品架构

将“**任务状态**”作为跨平台契约，将“**如何获得后台执行机会**”做成各系统适配器：

```mermaid
flowchart LR
    U[用户选择录音并点击开始] --> Q[持久任务记录 / 输入文件快照]
    Q --> P{平台任务适配器}
    P --> A[Android 前台服务 / 长时 Worker]
    P --> I[iOS 26+ Continued Processing]
    P --> H[HarmonyOS 获准的长时任务]
    P --> D[macOS / Windows 本地工作进程]
    A --> E[本地推理执行器]
    I --> E
    H --> E
    D --> E
    E --> S[分阶段检查点 / 进度数据库]
    E --> O[原子提交三份文档]
    S --> V[前台界面读取或订阅状态]
    S --> N[系统通知 / Live Activity / 实况窗]
    O --> V
```

### 7.1 最小任务状态契约

每个作业保存 `job_id`、输入文件副本/可靠引用、输入哈希、配置与模型版本、`queued/running/paused/failed/cancelled/completed` 状态、当前阶段、已处理音频块数、`updated_at`、错误码、检查点路径和三份输出路径。进度应以**完成的阶段或音频块**为准，不用循环增长的假百分比；写入须保证中途被杀后仍可读回。

执行器按可恢复单元处理音频并提交检查点，释放阶段模型资源；重启后先核对输入和模型版本，再跳过已提交阶段。三份 Markdown 仍遵守现有的共同源数据和原子输出契约。[现有阶段与导出实现](../src/timely_record.py) · [现状文档](pipeline_strategy_status_20261108.md)

### 7.2 进度显示与用户预期

- **界面打开时：**立即读取任务状态，然后通过平台事件订阅或按约 5 秒刷新。若系统已杀掉执行器，应显示“已暂停，可继续”，不能只看旧进度误报为“仍在运行”。
- **界面不在前台时：**由实际在运行的任务更新系统允许的通知、Live Activity 或实况窗；不依赖一个被挂起的主界面定时器。
- **完成或中断时：**写最终状态、输出文件或恢复点；用户再次打开即能读回。用户主动取消时尊重取消，按平台规则清理；对系统终止应能恢复，不承诺强制关闭后仍持续运行。

## 8. 最小验证路线与决策门槛

现阶段**不需要先把三套完整模型全部移植完**，应先用真实平台 API 验证后台资格：

1. **Android 原型：**一个由用户点击启动的本地计算任务，走拟采用的前台服务类型；切 App、锁屏、熄屏、返回界面并读取进度，测试用户通过系统停止和系统配额触发后的恢复。对比直接前台服务与 WorkManager 长时 Worker。
2. **iOS 原型：**在 iOS 26+ 真机用 `BGContinuedProcessingTask` 运行本地计算及进度上报；测试切 App、锁屏、资源受限、用户从 Live Activity 取消、App 切换器强制关闭。分别检查 CPU 路径及目标机是否真正支持后台 GPU；旧版 iOS 单列降级行为。
3. **HarmonyOS 准入先行：**以“已有录音转文字＋纪要，全部本机计算”为真实描述，核对 `KEEP_BACKGROUND_RUNNING_SPECIAL_SCENARIO` 的申请资格与特殊场景媒体处理的适用性。获准后再做原生手机上锁屏/切屏的长时任务原型；未获准则不把后台连续处理写进手机承诺。
4. **端到端随后验证：**把实际模型执行器接入通过资格验证的原型；核对断点恢复、文字/说话人/纪要完整性、三份输出一致性、无运行期网络访问，以及不同电源状态和目标机型。此处定义的是测试场景，**不预设处理时间门槛**。

通过门槛应是“在官方支持的正常条件下，用户发起的任务能在后台完成，或被中断后不丢输入、不重做已提交单元、可由用户继续，并最终只交付一组完整文件”。系统或用户**主动结束**任务不能算作必须继续运行的验收条件；必须正确呈现暂停/取消及恢复状态。

## 9. 尚待回答的问题

1. HarmonyOS 官方/审核方是否认可“本地语音转文字和纪要”属于 `specialScenarioProcessing` 的媒体处理场景？该 ACL 能否给计划发布的应用类型和账号获批？**这是鸿蒙后台承诺的首要门槛。**
2. iOS 的目标最低版本和目标机型是什么？所需模型在后台是否仅用 CPU 即可运行，或依赖设备实际支持的 GPU/其他加速能力？
3. Android 最终采用哪个与真实用途一致的前台服务类型，目标 SDK/分发渠道对该声明有哪些要求？
4. 各端原生推理运行器及模型格式如何适配？这与后台 API 是两道独立的验收关口；当前 Mac 上的 Python Demo 不代表已完成移动端移植。

## 10. 主要一手资料与研究边界

| 平台 | 官方资料 | 对本报告的作用 |
|---|---|---|
| Android | [前台服务类型](https://developer.android.google.cn/develop/background-work/services/fgs/service-types?hl=en)、[超时规则](https://developer.android.google.cn/develop/background-work/services/fgs/timeout?hl=en)、[WorkManager 长时任务](https://developer.android.google.cn/develop/background-work/background-tasks/persistent/how-to/long-running?hl=en)、[Android 16 作业配额](https://developer.android.google.cn/about/versions/16/behavior-changes-all?hl=en) | 确认可用机制及运行/配额约束。 |
| Apple | [iOS 长任务](https://developer.apple.com/documentation/backgroundtasks/performing-long-running-tasks-on-ios-and-ipados)、[BGContinuedProcessingTask](https://developer.apple.com/documentation/backgroundtasks/bgcontinuedprocessingtask)、[BGProcessingTask](https://developer.apple.com/documentation/backgroundtasks/bgprocessingtask)、[后台 GPU 条件](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.developer.background-tasks.continued-processing.gpu) | 区分 iOS 26+ 用户发起的连续任务、旧版延迟任务和加速器限制。 |
| HarmonyOS | [长时任务](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-Guides/continuous-task/)、[视频后台导出实践](https://developer.huawei.com/consumer/cn/doc/best-practices/bpta-video-background-export/)、[受限权限适用范围](https://developer.huawei.com/consumer/cn/doc/harmonyos-guides/restricted-permissions/)、[ACL 管理](https://developer.huawei.com/consumer/cn/doc/app/agc-help-apply-acl-0000002394212138/) | 确认存在条件化路径，同时识别场景审核空白。 |
| PC | [Apple ProcessInfo](https://developer.apple.com/documentation/foundation/processinfo)、[Microsoft 睡眠规则](https://learn.microsoft.com/en-us/windows/win32/power/system-sleep-criteria) | 确认本地长作业仍受睡眠与用户控制。 |

研究方法：先核对项目当前代码、PRD 和运行记录，再于 2026-11-08 检索并读取上述官方资料。Android 官方主站在当前网络下连接超时，改用 Google 的 `developer.android.google.cn` 官方镜像；HarmonyOS 官网正文由前端动态加载，使用免费的网页索引读取官方页面。未使用付费搜索、付费抓取或第三方博客作为关键结论依据。**本文为文档研究，不替代目标设备、权限审批及应用发布审核的实测。**
