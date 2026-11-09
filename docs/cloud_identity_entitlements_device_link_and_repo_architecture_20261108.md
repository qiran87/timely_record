# 账号权益、手机—电脑通信与三仓库边界：前期调研

> 日期：2026-11-08。此文回应新增设想：未来由**官方云端**托管 Logto 账号、统一权益及收付款；手机与用户自有电脑在局域网和互联网两种情况下协作。**本期 Demo 不开发账号、支付或官方云端。**用户已决定：手机和 PC 的基础本地处理、官方 App 基础功能免费。其他付费项、支付渠道和发行地区未定；文中的功能代号和路线是供后续验证的建议，不是价格表或法律结论。连接与传输详见[手机—电脑协议专项调研](phone_pc_connection_transfer_and_job_protocol_20261108.md)。

## 1. 结论与对先前建议的修正

1. **保留 `timely_record_apps`，手机 App 与用户电脑服务放在同一个产品仓库。**两者共同定义配对、音频上传、电脑执行、进度回传及结果读取协议，早期在一处做端到端变更更稳。它们仍是**不同安装包和进程**。端侧仓库可先私有开发、通过安全和历史审查后整体开源；开放端侧不要求开放官方云端。若未来只公开其中一端或团队/发布节奏分离，再考虑拆仓。
2. **增加第三个并列的架构边界：`timely_record_cloud`。**当官方账号与远程服务进入开发时，建议建独立的**私有 Git 仓库**，维护 Logto 部署/配置、账号映射、设备登记、权益、支付适配、连接协商和必要中继。不要把 Logto 本身 fork 进项目，也不要把支付密钥写进仓库。由于本期不做云端，**现在确定边界即可，不必创建空仓库或部署服务**。
3. **云端是身份、权益和连接控制面，不是音频推理服务。**默认音频、转写和纪要留在用户选择的手机或电脑；跨网传输优先设备间加密，必要中继只转发密文。云端可记录最小的账号、设备和授权元数据；如将来决定云存储音频，应另立明确的产品与隐私契约。
4. **手机和 PC 的基础本地处理、官方 App 基础功能免费。**拟公开的 PC CLI 允许自行运行，本机推理无法可靠成为付费边界。收费候选集中在官方实际提供的在线服务或增值体验，例如跨互联网连接/中继、托管模型分发与支持；局域网协作建议先免费验证。云端将各来源购买归一成能力，不把 `is_pro` 散落在 UI、推理和网络代码里。这个模式与 Stripe 的产品—功能权益映射以及 Google Play 建议由后端维护跨平台权益的做法一致。[Stripe Entitlements](https://docs.stripe.com/billing/entitlements) · [Google Play 购买生命周期](https://developer.android.google.cn/google/play/billing/lifecycle?hl=en)

```mermaid
flowchart LR
    C[公开候选：timely_record<br/>离线推理核心 / CLI / 结果契约] --> A[可公开候选：timely_record_apps<br/>手机 App + 用户电脑服务]
    A <-->|账号、设备、权益、连接协商 API| H[私有候选：timely_record_cloud]
    H --> L[Logto：身份提供者]
    H --> P[支付渠道：Web / App Store / Play / 鸿蒙]
    M[手机：音频与操作] <-->|局域网直连 / 跨网直连 / 加密中继| D[用户电脑：任务与结果]
    A --> M
    A --> D
    H -.必要时仅转发密文.-> M
    H -.必要时仅转发密文.-> D
```

## 2. 业内做法：没有唯一的收费与开源模板

| 官方案例 | 可核实的做法 | 对本项目有用的启示 | 不能直接照搬的地方 |
|---|---|---|---|
| [Obsidian 定价](https://obsidian.md/pricing) | 本地使用可不注册账号；跨设备 Sync 是可选付费服务 | “本地基础能力免费、连接/便利性收费”有清晰先例 | Obsidian 是笔记产品，不涉及本项目的本地 AI 模型及自托管电脑执行 |
| [Plex 套餐](https://www.plex.tv/plans/)与[远程观看说明](https://support.plex.tv/articles/remote-watch-pass-overview/) | 个人媒体服务可在本地网络使用，远程观看有按账号或服务端管理者订阅的选项 | “同一用户自己的服务端，付费解锁远程使用”是实际存在的模式；权益归属需要明确是**手机账号**还是**电脑所有者账号** | 流媒体的版权、带宽与会议音频处理不同，不能据此推断本项目应采用同一价格或渠道 |
| [Joplin 官网](https://joplinapp.org/)与[云端方案](https://joplinapp.org/plans/) | 客户端开源，同时销售云同步/协作，也提供自托管选择 | 客户端开源与云端收费并不冲突；开源范围是商业策略，不是通信安全的先决条件 | Joplin 的同步场景不等于手机指挥电脑执行重模型任务 |

这些是一手产品实例，**只能证明多种模式可行，不能证明哪种定价最受本项目用户欢迎**。本项目最终应通过用户访谈、转化实验与远程服务成本验证付费点。当前产品决定是**手机和电脑的基础本地能力免费且不依赖官方云端**；远程连接与托管便利性可作为付费候选。局域网协作建议先免费，以免基本协作依赖不稳定的离线权益校验。

## 3. 身份、购买、权益、设备授权必须分层

| 层 | 建议所有者 | 负责什么 | 不负责什么 |
|---|---|---|---|
| 账号身份 | Logto，部署在官方云端或采购其托管服务 | 注册、登录、OAuth/OIDC 身份、账号 `sub` | 收款事实、退款状态、家里电脑是否在线、某个会议文件的归属 |
| 支付来源 | 应用商店/网页支付渠道 | 购买、续费、退款及其原始交易记录 | 跨渠道统一功能判定 |
| **官方权益服务** | `timely_record_cloud` 的自有代码/数据库 | 将多个支付来源的已核实状态映射为账号能力；版本化、过期与撤销 | 音频推理、替电脑保存会议原文 |
| 设备所有权与配对 | 局域网本地配对 + 跨网时云端设备登记；手机/电脑各自持密钥 | 离线局域网验证电脑和手机；在线时将用户账号绑定电脑、支持远程撤销 | 用“同一账号登录”代替电脑端授权 |
| 任务与文件授权 | 用户电脑服务 | 校验当前连接、设备、账号/能力、`job_id`/文件归属；执行并持久保存 | 盲信手机 UI 隐藏了付费按钮 |

Logto 官方将原生 App 视为**不能保守客户端密钥的 public client**，推荐 PKCE；API 服务须验证令牌的签名、签发者、受众、有效期和权限。Logto 可表达登录及 API 角色，但购买、退款、跨商店恢复等是一个独立的账务/权益生命周期，**不建议只靠一个 `pro` 角色直接充当支付账本**。[Logto 客户端类型](https://docs.logto.io/integrate-logto/application-data-structure) · [Logto 令牌验证](https://docs.logto.io/authorization/validate-access-tokens) · [Logto 授权模型](https://docs.logto.io/authorization)

建议先用内部能力键描述功能，并区分**已决定免费**与**仍待验证的付费候选**：

```text
mobile.local.basic        手机本地基础处理（免费、无需云端验权）
desktop.local.basic       PC 本地基础处理（免费、无需云端验权）
device.link.lan          局域网设备协作（建议首版免费）
cloud.connection.managed 官方托管的跨网设备发现/连接服务（候选权益）
cloud.relay.managed      官方加密中继服务及配额（候选权益）
peer.job.submit          手机向已配对电脑提交任务（基础协议，不凭路径收费）
model.catalog.managed    官方模型目录、校验和更新服务
```

免费基础能力由端侧直接提供，不向云端询问是否可运行；云端仅为官方增值服务维护 `product / plan / payment_source → capability` 映射和生效时间。手机查询能力主要是为了正确展示界面；**官方收费连接/中继服务自身还需独立校验权益**，电脑服务始终做设备和任务授权。过期、退款、重复事件、同账号多台电脑、设备转赠和账号删除都应有明确状态。Stripe 明确提供“产品—功能—活跃权益”模型；其 Webhook 可能乱序或重复，接入时要验签、按事件 ID 去重并对账。[Stripe Entitlements](https://docs.stripe.com/billing/entitlements) · [Stripe Webhooks](https://docs.stripe.com/webhooks)

### 3.1 离线使用与撤销无法同时达到绝对实时

手机和 PC 的基础本地处理免费，应允许用户不注册或断网使用，不能把 Logto 登录、权益刷新或云端可用性设为隐藏前置条件。远程连接本来需要网络，更适合在线校验官方服务权益。若未来把某项**离线增值功能**设为付费能力，仍须定义签名授权、宽限期和撤销延迟；不能同时承诺永久离线与即时撤销。局域网协作建议用本地配对授权，首版免费。

**关键商业约束：**如果 `timely_record` 将来以允许他人自行使用的开源许可发布，并继续提供 PC CLI，那么用户可以绕过官方 PC App 自行运行本地推理。官方可以销售托管模型目录、官方远程连接/中继和支持等**另有实际交付的服务**，但很难把“任何人都不能在自己的电脑上转写，除非付费”当成可靠且与开源目标一致的边界。模型本身若来自第三方公开许可，也不能仅因官方 UI 设有购买按钮，就宣称拥有模型权重的独占使用权。这是**基于计划中的开源与本机执行机制得出的产品推论**。

**更新后的明确边界：**`timely_record` CLI、官方手机 App 与官方 PC App 的**基础本地录音处理免费**。这是一项产品决定；不能再把 PC 基础推理或 App 安装本身列为待定收费项。官方跨网连接、中继配额、托管模型管理和高级服务仍是待验证的收费候选。免费 App 可以与收费云服务并存，端侧代码是否开放不决定云端收费的安全性。

**远程收费也必须按服务而非抽象能力定义。**若 Peer Job API 与端侧 App 公开，用户可自行配置 VPN/覆盖网络跨网连接电脑；很难把“任何形式的远程提交任务”可靠地设为付费边界。可收费候选是**官方运营的**设备目录、自动连接协商、中继带宽/流量、托管通知和支持。用户自建连接而不使用这些官方资源时，基础任务协议仍可运行。这是基于开源客户端与网络可替换性的产品推论，最终是否收费及价格仍待验证。[Tailscale 连接方式](https://tailscale.com/docs/reference/device-connectivity)

## 4. 手机与电脑如何通信

> 本节给出边界；**设备发现/配对、局域网与跨网连接、文字/音频/三份 Markdown 的传输、状态与断线恢复**已在[手机—电脑协议专项调研](phone_pc_connection_transfer_and_job_protocol_20261108.md)中重新选型。当前优先用 Syncthing 同步文件队列验证 Mac/Android 闭环；只有它在目标平台或体验上不达标时，才考虑覆盖网络加最小 Job API。原先自建连接控制面并非默认路线。

**“同一个 Logto 账号”只解决身份关联，不会让两台设备自动互联，也不能单独证明手机获准访问某个电脑任务。**建议以下顺序：

1. **安装与绑定：**用户在电脑端开启服务；局域网模式无需登录，电脑生成设备密钥与一次性配对码，用户在两端确认配对。跨网模式才将 `desktop_device_id` 绑定到登录账号。手机登录同一账号后仍须在电脑上确认配对（例如短码/二维码）；电脑把被允许的手机设备公钥加入本地授权记录，云端记录可撤销的关联。配对不应只靠扫描可复制的静态二维码。
2. **连接选择：**先评估 Syncthing 已有的局域网发现、跨网直连/中继和文件同步，复用其开源能力完成原型；若原生 iOS/鸿蒙或 App 集成不达标，再评估 NetBird/Tailscale 等覆盖网络与标准传输组件。官方未来若运营连接服务，优先集成成熟项目，不预设自建 NAT 穿透或中继协议。[复用选型与平台限制](phone_pc_connection_transfer_and_job_protocol_20261108.md)
3. **任务数据：**首个原型通过同步文件夹传录音、请求 JSON、状态 JSON 和三份 Markdown；电脑本地监听脚本校验完整录音后运行模型。若以后改用 HTTP Job API，再由服务返回 `job_id`。两条传输路线均须有稳定任务 ID、幂等和电脑端结果权威；使用官方远程服务时再校验其账号/权益。[文件队列契约](phone_pc_connection_transfer_and_job_protocol_20261108.md#3-方案-a-的最小文件契约把文件同步变成可靠任务)
4. **远程安全：**官方云端只负责身份、权益、设备目录和连接协商；若中继转发音频或纪要，优先使用手机—电脑之间的端到端加密，中继仅见必要元数据与密文。电脑服务按 `job_id` 做对象级授权；已登录或拥有某个 ID 不代表有权读取该录音。[OWASP API 对象级授权](https://api-security.owasp.org/editions/2023/en/0xa1-broken-object-level-authorization/) · [OWASP 移动网络安全](https://mas.owasp.org/MASVS/08-MASVS-NETWORK/)
5. **恢复与撤销：**电脑睡眠/关机时手机显示不可达；用户能从账号端移除失窃手机、解绑旧电脑。云端不可达时，手机与电脑各自的免费本地任务仍可运行；远程服务暂停并显示真实原因。已完成的局域网配对在离线时仍可使用；如未来改变局域网收费政策，须重新定义其离线权益规则。

手机 App 应提供**自己的任务界面**（选择音频、目标电脑、进度、下载结果），通过结构化 Job API 操作电脑，而不是镜像 PC 软件画面。Apple 对“镜像特定软件”的远程桌面客户端有特殊审核规则，其中包括局域网限制；本方案不设计为屏幕镜像，但最终 App 的功能形态仍需按届时审核规则核对。[Apple App Review Guidelines §4.2.7](https://developer.apple.com/app-store/review/guidelines/)

## 5. 收款渠道与统一权益：云端需要自己的一层服务

**统一账号权益，不等于统一支付入口。**如果日后在 iOS App 内销售数字功能，Apple 的现行规则原则上要求使用应用内购买；跨平台购买的权益可以被识别，但其多平台条款和地区例外要逐项核对。Google Play 发行的 App 对应用内数字功能也有默认 Play Billing 规则及地区/项目例外。HarmonyOS 则提供应用内数字商品/订阅能力。实际渠道取决于发行市场、上架方式和商户主体，不能现在写成“所有移动支付都跳官方网页”。[Apple 审核规则 §3.1](https://developer.apple.com/app-store/review/guidelines/) · [Google Play Payments](https://support.google.com/googleplay/android-developer/answer/18265346?hl=en) · [HarmonyOS 数字商品](https://developer.huawei.com/consumer/cn/doc/harmonyos-guides/store-iap-product/)

建议的统一流程：

```text
渠道下单/续费/退款
  → 渠道服务器通知或可验证交易
  → 官方云端验签、去重、查询渠道最新状态
  → 关联 Logto 用户 ID 与购买记录
  → 计算内部能力快照及生效期
  → 手机、电脑、远程连接服务按能力判定
```

Apple 有服务器通知与订阅状态 API；Google Play 明确建议后端维护购买生命周期和跨平台权益；Stripe 可用 Webhook/Entitlements 把网页支付映射到功能。可据此设计一个**支付渠道适配层 + 自有统一权益账本**，而不让 Logto、Stripe 或某个应用商店的商品 ID 直接渗透到 PC/手机业务代码。网页支付可采用支付服务商托管结账页，减少自行处理付款信息的实现范围；具体服务商及国家/地区可用性后续再定。[Apple Server Notifications](https://developer.apple.com/documentation/appstoreservernotifications/app-store-server-notifications-v2) · [Apple 订阅状态 API](https://developer.apple.com/documentation/appstoreserverapi/get-all-subscription-statuses) · [Google Play 购买生命周期](https://developer.android.google.cn/google/play/billing/lifecycle?hl=en) · [Stripe Webhooks](https://docs.stripe.com/webhooks) · [Stripe Checkout](https://docs.stripe.com/payments/checkout/how-checkout-works)

**本期不实现上述支付链路。**当前只需把未来能力键、账号可选、任务执行设备和网络错误分层；正式定价、商店内支付与退款策略进入产品化阶段再确认。

## 6. 重新判断 Git：三仓库是更合适的目标结构

```text
/Users/qiran/LLM_Proj/microlayout/timely_record_workspace/ # 普通本机工作区，不是总 Git 仓库
├── timely_record/                           # 未来公开候选：推理核心
│   ├── src/  config/  contracts/  tests/
│   └── docs/
├── timely_record_apps/                      # 可先私有开发、审查后整体开源：手机与电脑产品
│   ├── mobile/{android,ios,harmony}/
│   ├── desktop/{macos,windows}/
│   ├── shared/peer_job_protocol/            # 手机 ↔ 电脑 Job API
│   ├── shared/entitlement_client/           # 云端能力判定客户端
│   └── integration_tests/
└── timely_record_cloud/                     # 本期不建；进入云端开发时建私有仓库
    ├── identity/logto_deployment/           # Logto 版本、部署/配置；不 fork
    ├── accounts_devices/                    # 用户—设备绑定、撤销
    ├── entitlements/                        # 权益账本、能力计算、签名授权
    ├── payments/{web,apple,google,harmony}/ # 渠道适配、验签、对账
    ├── connection/                          # 在线状态、连接协商、必要中继
    ├── api_contracts/                       # 云端对手机/电脑的版本化 API
    └── infra/                               # 部署与监控定义；密钥在外部密钥库
```

**为什么云端单独一仓：**它与端侧软件有不同的部署节奏、数据库迁移、服务可用性、支付回调入口、生产权限和密钥管理；未来可以单独控制谁能改收款与生产部署。仓库隔离本身不能保护已泄露的密钥，但有助于把代码审查、CI 凭据和发布权限限制在需要的人与流水线。Logto 官方有独立的生产部署说明，也提示其快速体验的 Docker Compose 配置不应直接用于生产。[Logto OSS 部署入门](https://docs.logto.io/logto-oss/get-started-with-oss)

**为什么手机和电脑仍在同一 `apps` 仓：**用户操作跨这两个端，Peer Job API、任务状态、错误语义和设备权限必须一起演进。单仓能在一个 PR 内修改两端并跑完整集成测试；公开核心与云端则由版本化契约连接。若将来只开源手机或电脑其中一个，从产品仓库审查并抽取到独立公开仓库；若两端一起开放，可以保留单仓并审查完整 Git 历史。Joplin 的公开移动端、桌面端和服务端代码在一个仓库中，说明**当公开范围一致时**单仓也可行；但本项目的核心、客户端和官方收费云端公开范围预计不同，三仓更清晰。[Joplin 源码布局](https://github.com/laurent22/joplin/tree/dev/packages) · [GitHub 仓库可见性变更](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility)

协议所有权：`timely_record` 定义音频任务输入和三份结果的公共契约；`timely_record_apps` 定义手机—电脑 Peer Job API；`timely_record_cloud` 定义账号/设备/权益/连接 API，并发布固定版本的客户端 schema 或 SDK。`apps` 锁定核心版本，云端 API 通过兼容窗口支持旧版 App，不让三仓直接复制彼此的 `main` 分支源码。模型权重和用户录音均不入任何 Git 仓库。

### 6.1 是否开源手机/电脑/云端

| 组件 | 现在的建议 | 后续可变条件 |
|---|---|---|
| 推理核心 | 完成录音、依赖和许可证审查后开放 | 若选择的第三方模型或代码许可证限制再调整发布内容 |
| 手机 App、电脑服务 | 基础功能免费；可先私有开发，安全审查后**同仓整体开源** | 开源前检查密钥、测试录音、Git 历史、第三方许可和服务端验权；若只开放一端再拆仓 |
| 官方权益/支付/连接云端 | 私有部署及代码起步；公开 API 文档中需要被客户端核对的部分 | 即使日后开放源码，生产密钥、交易数据和部署权限仍必须独立保护 |

**开源客户端与销售官方远程服务可以同时成立**，Joplin 是公开客户端加付费云服务的例子。关闭 `timely_record_apps` 源码并不能保护与 `timely_record_cloud` 的调用：API 地址和请求行为仍可从程序和网络中观察。云端安全依赖服务端令牌/权益/设备/对象校验、生产密钥隔离与加密传输。公开客户端后，修改版客户端可以绕过本地 UI 限制，但不能因此获准使用需云端授权的官方服务；用户仍可自建覆盖网络使用公开的任务协议。基础本地能力本来免费，故不需要借助闭源限制其运行。[Logto 客户端类型](https://docs.logto.io/integrate-logto/application-data-structure) · [Logto 令牌验证](https://docs.logto.io/authorization/validate-access-tokens) · [OWASP 对象级授权](https://api-security.owasp.org/editions/2023/en/0xa1-broken-object-level-authorization/)

## 7. 反例、风险与尚待决策

| 风险或不同观点 | 判断与处理 |
|---|---|
| “一个产品仓库放所有端和云端更省事” | 技术上可行；这里推荐三仓，因为核心、端侧产品、生产云端的发布节奏、密钥和访问权限不同。端侧产品可与核心分别开源，云端继续独立私有。 |
| “把付费状态写在 Logto 用户角色里就够了” | 对简单原型可作为显示层缓存；退款、跨商店购买和账务追溯需自有权益账本，角色不能替代支付事实。 |
| “电脑本地推理只允许付费用户，且完全离线” | 已排除：核心 PC CLI 和官方 PC App 基础本地处理免费。付费候选须是实际提供的官方在线服务或清晰增值功能。 |
| “付费远程操作就让手机登录 PC 用户名密码” | 不建议把操作系统账号作为产品级远程凭据；采用官方账号、设备配对、电脑端逐任务授权，且支持撤销。 |
| “用户录音在云端处理更容易管权益” | 这改变了本地隐私定位和基础设施成本；当前无此需求。云端应只管理账号/权益/连接。 |
| “iOS 手机远程操作电脑就是远程桌面” | 如果只提交结构化任务并读取结果，产品形态与屏幕镜像不同；但 Apple 对镜像特定软件另有规则，需保持 UI 和审核材料准确，不预设任何审核结论。[Apple §4.2.7](https://developer.apple.com/app-store/review/guidelines/) |

已决定：手机和 PC 的基础本地处理、官方 App 基础功能免费，且不依赖账号。待定：① 局域网协作是否最终免费（建议首版免费）；② 官方跨网连接/中继是否为首个付费能力；③ 高级模型管理的具体增值范围；④ 远程权益的期限、撤销及商店支付渠道。

## 8. 分阶段落地与验证门槛

| 阶段 | 交付 | 可观察验收 |
|---|---|---|
| 当前 Demo | 维持 `timely_record` 的单命令三文档离线链路 | 断网处理已有录音，不依赖 Logto、支付或第三仓库 |
| 手机—电脑局域网原型 | `apps` 仓的手机/电脑组件；配对、提交、进度、结果 | 未配对设备拒绝；断网仍可用局域网；重试不重复执行 |
| 云端身份与设备目录 | 建 `timely_record_cloud` 私有仓，部署 Logto + 自有设备登记，不接支付 | 同一账号绑定电脑、撤销手机、电脑离线可识别；云端不接收会议明文 |
| 跨互联网原型 | 控制面协商连接；必要时中继；真实安全与可用性测试 | 不同网络传音频并取得结果；电脑休眠/离线状态准确；中继只见允许的元数据/密文 |
| 权益与支付 | 渠道交易验真、统一能力、退款/过期、商店审核 | 同账号跨端权益一致；重复/乱序通知及撤销正确；本地免费能力不被云端故障阻断 |

研究边界：以上结论依据 2026-11-08 可访问的官方产品、平台和开发文档；**没有**验证支付商户资格、最终发行地区规则、鸿蒙目标机型、真实网络穿透率或用户付费意愿。支付政策会变化，临近上架必须按目标商店与地区重新核对。本文的三仓划分和推荐付费方向是对证据与本项目开源目标的推论，不是厂商规定。
