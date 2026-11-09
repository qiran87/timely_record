# 离线录音转写与会议总结 Demo：PRD 与技术选型

> 版本：三文档交付与连续发言版修订稿 v0.8 · 2026-11-07（America/New_York）  
> 目标阶段：命令行 Demo，不开发或发布手机/桌面 App  
> 已确认偏好：Android 先行；首批目标用户以中文使用者为主，其次服务英语母语用户；中英混说也须可用。当前已有测试录音为中文。优先选择完全在手机本地运行的最终产品路线。前期两套方案均在当前电脑开发、联调和评测质量；手机用于移动方案的端侧一致性及性能验证。

## 0. 执行摘要与决策

**建议先做两条可互换的离线流水线，使用同一份输入、逻辑阶段契约、转写结构、总结格式和评测集。** 模型相关阶段必须通过适配器替换；完整架构约束见第 4.2 节。

**Demo 的直接交付：** `./run_demo.sh --pipeline <mobile|desktop> --input <本地录音> --output-dir <新目录>` 调用所选方案，在指定目录内生成 `meeting_transcript.md`（会议逐段转写稿）、`meeting_readable_transcript.md`（按时间顺序整理的连续发言稿）和 `meeting_minutes.md`（会议纪要总结稿）。内部 JSON、日志和指标保留在独立运行目录，供评测与恢复使用；输入输出细则见 §4.1.1。

| 路线 | 初版技术组合 | 用途 | 当前判断 |
|---|---|---|---|
| Android 本地基线与首轮 ASR A/B | Termux + FFmpeg/ffprobe + `whisper.cpp` 多语 `small` 作为工程跑通基线；`sherpa-onnx` 运行 SenseVoiceSmall int8（2024 轻量参照）及 FireRedASR2-CTC int8（2026 较新候选）；共用说话人分离及 `llama.cpp` 运行的 Qwen3-1.7B 量化文本模型 | 先验证完整录音到纪要链路，再在相同音频/下游阶段上选择移动 ASR | **三个 ASR 进入首轮**；默认配置在评测前保持 Whisper，不能凭发布时间或作者基准提前认定胜出；性能、许可和 Android 适配须实测 |
| 电脑对照方案 | FFmpeg + Qwen3-ASR-1.7B/ForcedAligner-0.6B + pyannote `speaker-diarization-community-1` + Qwen3-4B-Instruct-2507；当前电脑若内存预检不通过，使用标明身份的 CPU 备选模型组合 | 在当前电脑上获得中英双语质量对照，量化移动方案的质量差距 | **同步实现**；当前电脑为 16 GB RAM 的 Intel Mac，无 CUDA，模型组合必须先做内存预检，不能预设 GPU 可用 |
| 挑战方案 | 微软 VibeVoice-ASR-7B 或 VibeVoice-ASR-BitNet；谷歌 Gemma 4 E2B | 检验端到端模型、低比特 CPU 模型和新端侧模型是否改善关键弱项 | 在首轮 Whisper/SenseVoice/FireRed CTC 比较后按瓶颈做受控 A/B；不把公开基准当成本项目结论 |

这项产品任务需要的是 **ASR（语音转文字）**，不是 **TTS（文字转语音）**。微软 VibeVoice 仓库同时讨论 ASR 与 TTS，但当前范围只评估 ASR；其 TTS 代码曾被仓库移除，不能把 TTS 当成必需依赖。[微软项目说明](https://github.com/microsoft/VibeVoice)

**研究结论的边界：** 这些是截至本文日期从官方文档、仓库、模型卡和数据集说明核对的设计选择；尚未在目标 Android 手机和本项目测试音频上运行。文中性能数值若来自模型作者，均注明为“官方报告”，必须由同一批录音重测。

## 1. 用户问题、目标与范围

### 1.1 问题与目标用户

需要把手机已有录音在无云服务的条件下转成可追溯文字，并提炼会议要点、决定和待办。首批目标用户主要处理中文会议，其次是英语母语用户及中英混说会议；当前开发录音为中文。用户可能在隐私敏感、网络不稳定或不愿按分钟付费的场景使用。初版使用者是开发者/评测者，通过命令行处理本地文件；未来才考虑普通用户 App。

### 1.2 P0 目标与衡量方法

1. **单命令、三文档交付**：一次性安装依赖和下载模型后，运行时指定 `--pipeline <mobile|desktop>`、`--input <音频文件>`、`--output-dir <新目录>`；在当前电脑分别运行两套模型方案，移动方案还须在 Android 手机上离线运行。每次成功运行都在指定目录交付逐段转写稿、连续发言稿和会议纪要，不要求用户阅读内部 JSON。
2. **逐段可追溯且连续发言可读**：逐段稿中的每段文字有绝对开始/结束时间与匿名说话人标签；连续发言稿按时间顺序合并相邻、同一确定说话人的段，每个发言块也显示绝对起止时间和说话人，并可追溯到逐段稿；关键纪要条目可链接回相关转写段。
3. **中文优先、中英双语可用**：优先核查中文 CER 和中文会议事实完整性，同时分别报告英文 WER 和中英混说错误；三个语种/场景均需过自身验收门槛，不以整体平均数掩盖短板。现有一份中文录音只用于冒烟测试，不能据此确定最终模型。
4. **公平选型**：先在同一台电脑上用相同原始录音、标注规则、总结模板、输出 schema 和评审标准比较两套方案的质量；手机另测移动方案的输出一致性、耗时、峰值内存、磁盘和电量。
5. **完全本地推理**：准备阶段允许下载模型；正式运行阶段不要求网络，不上传音频、转写或纪要。

### 1.3 不做的事

- 实时录音、实时字幕、实时翻译、实时总结。
- TTS、语音克隆、声纹实名识别；`speaker_1` 只是本文件内的匿名标签。
- App、登录、同步、云端 API、多设备协同、在线备份。
- “自动生成准确无误的正式会议记录”的承诺；纪要必须标记待人工复核的低置信内容。
- 未经录音参与者授权的录音采集或传播。

### 1.4 使用者故事

- 作为评测者，我先在当前电脑上运行移动候选与电脑方案，得到同结构的转写、说话人、纪要和质量指标，以便快速迭代并公平比较。
- 作为命令行使用者，我指定 PC 或手机模型方案和一份录音，一次运行后得到可直接打开的逐段转写稿、带时间及说话人的连续发言稿与会议纪要，并能看出使用了哪套方案。
- 作为评测者，我再把移动候选方案放到 Android 真机运行，确认输出与电脑上的该方案一致到可接受程度，并测量真实端侧耗时、内存、电量和稳定性。
- 作为纪要审阅者，我能从每条决定或待办跳回证据时间段，并识别“未提及负责人/截止时间”而不是看到模型编造的值。

## 2. 输入文件与完整处理链

### 2.1 录音格式调查

Android 官方支持表列出了 AAC-LC（常见 `.m4a/.mp4/.3gp`）、AMR-NB/WB（常见 `.amr/.3gp`）、PCM/WAV、FLAC、MP3 和 Opus（`.ogg/.webm` 等，支持随 Android 版本与容器变化）；实际录音 App 的选择仍须由文件探测确认。[Android 支持格式](https://developer.android.com/media/platform/supported-formats) iPhone“语音备忘录”默认导出 `.m4a`；可编辑/分层导出是另一种情况，P0 只处理扁平化音频。[Apple 导出说明](https://support.apple.com/guide/iphone/export-a-recording-to-files-iph831c37815/ios)

| 输入类型 | P0 策略 | 需注意 |
|---|---|---|
| AAC-LC in M4A/MP4、WAV/PCM | 必测 | 文件扩展名不是编解码器；检查实际 stream、声道、采样率和时长 |
| AMR-NB/WB in 3GP/AMR | 必测 | 8/16 kHz 电话音质可能显著降低识别效果 |
| MP3、FLAC、Opus in OGG/WebM | 必测导入 | 容器/编解码器组合和设备内置支持不同；Demo 以本地 FFmpeg 解码能力为准 |
| 视频文件内音轨、多个音轨、加密或损坏文件 | P0 显式拒绝；P1 再评估 | P0 不猜测应处理哪个音轨；加密、不可解码或损坏文件不产生成功纪要 |

**P0 输入边界：** 只接收单音轨音频文件，时长大于 0 且不超过 60 分钟；文件大小上限暂定 2 GiB，转换采用流式读写而非整段载入内存。P0 必测六组输入：AAC-LC/M4A、AMR/3GP、PCM/WAV、MP3、FLAC、Opus/OGG 或 WebM。`ffprobe` 按实际 stream 判断，不能由后缀推断；没有音轨、多个音轨、含视频流、加密/损坏、超时长或超大小分别返回稳定错误码。M4A/MP4 即使可包含视频，P0 仅接受其中实际只有一个音频 stream 的文件。将音频解码为工作区内 `16 kHz / 单声道 / PCM s16le WAV`，保留原件、stream 元数据与哈希；P0 的单声道降混会损失空间线索，P1 再评估多声道策略。Whisper.cpp 当前示例 CLI 需要 16 位 WAV，官方文档也给出 FFmpeg 转换示例。[ffprobe](https://ffmpeg.org/ffprobe.html) · [FFmpeg](https://ffmpeg.org/ffmpeg.html) · [whisper.cpp](https://github.com/ggml-org/whisper.cpp)

### 2.2 比“ASR + 总结”更完整的阶段

```text
录音文件
  → 探测/校验与隐私登记
  → 解码、声道处理、采样率转换、音量/静音质量检查
  → VAD 与带重叠的长音频切块
  ├→ ASR + 标点/术语处理 + 时间戳
  └→ 说话人活动检测、嵌入提取、聚类（含重叠说话）
  → 时间轴对齐与匿名 speaker ID 稳定化
  → 逐段转写、错误标记与人工可修正中间件
  ├→ 从逐段转写确定性整理连续发言阅读稿
  └→ 分块证据抽取 → 全局总结/决定/待办合并
  → 引用检查、结构校验、三文档原子导出与离线评测记录
```

| 阶段 | 技术手段与必要性 | P0 可观察输出/失败方式 |
|---|---|---|
| 0. 文件探测 | `ffprobe`、文件哈希、大小/时长上限；避免按后缀猜 codec | `input.json`；无音轨/损坏/超限给 reason code，不生成伪纪要 |
| 1. 规范化 | FFmpeg 解码、重采样、单声道；保留原件和绝对时长 | `canonical.wav`（16 kHz、单声道、PCM s16le）、元数据；转换错误可重试原件 |
| 2. 质量检查/VAD | 检测空录音、静音、削波、噪声；VAD 减少无声计算并给切块边界 | `regions.json`；“无语音”是合法终态而非虚构文本 |
| 3. 长音频切块 | 以静音处为优先边界，10–30 秒片段、约 0.5 秒上下文重叠；保留全局偏移 | `chunks.json`；去重边缘转写，绝不丢最后一块 |
| 4. ASR | 多语模型、中文 CER/英文 WER；优先原语言转写，不在此翻译 | 模型原始分段与版本；若无足够精度的时间戳，交显式时间戳对齐器补足 |
| 5. 说话人分离 | speaker segmentation + embedding + clustering；允许人数未知、重叠区间；与实名声纹区分 | 时间区间和匿名 ID；不确定标记 `unknown`/`overlap` |
| 6. 对齐与清洗 | 以时间交集把 ASR 片段映射到说话人；标点、重复消除、术语词典只做有证据的修正 | 内部 `transcript.json`；可表达多人重叠与未知，冲突段标疑 |
| 7. 证据化总结 | 分块提炼主题/决定/待办，再合并；结构化约束、逐条来源 `segment_ids` | 内部 `minutes.json`；缺负责人/日期用 `null` |
| 8. 校验/导出 | JSON Schema、时间轴与证据引用检查；从已验证 `transcript.json` 确定性合并连续发言并渲染两种转写视图，从 `minutes.json` 渲染纪要，记录配置与资源 | `meeting_transcript.md`、`meeting_readable_transcript.md`、`meeting_minutes.md` 三份均读回且哈希匹配；部分失败只保留内部阶段产物 |

**顺序细节：** ASR 与 diarization 可以处理同一规范化音频，手机为限制峰值内存应顺序加载模型。全局 speaker 聚类应跨所有切块执行；同一文件内按首次发言顺序稳定命名 `speaker_1`、`speaker_2`，不能每 30 秒重新编号。ASR 句子与说话人区间粒度不同：共享对齐器计算每名说话人在该句有效语音区间的覆盖率；单人覆盖率达到默认 0.6 且未检测到重叠时归给该人，检测到可信重叠时保留全部重叠说话人，其余标为未知。0.6 是待评测调整的版本化参数，不是模型准确率结论；短插话须在评测集中单独检查。[sherpa-onnx 说话人分离文档](https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/index.html)

**阶段定义是产品与评测契约，不要求每个阶段恰好对应一次模型调用。** 例如 Whisper + sherpa 分别产生 ASR 与说话人结果，而 VibeVoice-ASR 一次推理可能同时产生文字、时间与说话人标签；两者都必须向后续阶段提供相同语义的结果。设备差异还可能涉及推理运行器、模型输入采样率、切块上限、线程和内存调度；这些差异须显式配置、记录和验证，不能藏在产品逻辑中。

## 3. 模型与推理框架调研

### 3.1 ASR / 时间戳 / 说话人

| 候选 | 官方证据 | 优点 | 对本 Demo 的限制/决定 |
|---|---|---|---|
| Whisper 多语 + `whisper.cpp` | 官方 C/C++ 实现支持 Android/iOS、CPU 和量化；`tiny/base/small` 文件约 75/142/466 MiB，示例内存约 273/388/852 MB；CLI 可输出 JSON。[项目](https://github.com/ggml-org/whisper.cpp) · [模型表](https://github.com/ggml-org/whisper.cpp/blob/master/models/README.md) | 跨端同一引擎，命令行成熟；有时间戳 | **工程跑通基线与首轮 A/B 参照**。必须选多语版本（不是 `.en`）；它不负责可靠的多人分离；中文、混说效果需实测 |
| SenseVoiceSmall int8 + `sherpa-onnx` | 2024 ONNX int8 文件约 228 MB，支持普通话/英语/粤语/日语/韩语；单个 checkpoint 不直接输出 speaker ID。[sherpa 模型说明与 CLI 输出示例](https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html) · [作者模型卡](https://huggingface.co/FunAudioLLM/SenseVoiceSmall) | 文件小、CPU/Android 路径成熟、复用 sherpa；作者报告其中文基准优势，不能视作本项目实测结论 | **首轮轻量参照**，不是因为发布时间早而推断质量更好。单次输入不超过 30 秒，长录音切块；sherpa 示例输出 token 时间戳，需验证绝对偏移和准确性。权重使用 FunASR 自定义许可，商业产品前审查。[模型许可](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE) |
| FireRedASR2-CTC int8 + `sherpa-onnx` | 2026-02 转换包约 520 MB 下载、740 MB ONNX，支持普通话、英语及多种中文方言，sherpa 提供 CLI/Android 示例和 token 时间戳。[sherpa 模型说明](https://k2-fsa.github.io/sherpa/onnx/FireRedAsr/pretrained.html) | 共用 sherpa 引擎；为中文优先产品加入较新的可部署对照 | **首轮较新候选**。该包只转换原 FireRedASR2-AED 的 CTC 分支，排除了注意力解码器；[作者对完整 AED/LLM 的 CER](https://github.com/FireRedTeam/FireRedASR2S)不能当作此 int8 包的分数。手机性能、会议中文/英语质量与权重许可仍须实测 |
| Qwen3-ASR-0.6B/1.7B | 官方 2026 版本支持 30 种语言及 22 种汉语方言；官方 Python 后端用独立 ForcedAligner-0.6B 获取精细时间戳。[Qwen 项目](https://github.com/QwenLM/Qwen3-ASR) `sherpa-onnx` 另有约 940 MB 的 0.6B int8 ONNX 转换包及 Android 支持。[sherpa Qwen3-ASR 文档](https://k2-fsa.github.io/sherpa/onnx/qwen3-asr/index.html) · [下载页](https://k2-fsa.github.io/sherpa/onnx/qwen3-asr/pretrained.html) | 中英与方言覆盖广；电脑端有较强可控对照，0.6B 具备端侧候选路径 | **电脑默认仍先测 1.7B**；0.6B ONNX 列为手机第二轮候选，避免首轮一次下载所有大模型。Android 支持不等于本项目 Termux 单命令、峰值内存或时间戳已通过；选用时另验证对齐方案 |
| 微软 VibeVoice-ASR-7B | 2026 发布；官方称单次可处理最多 60 分钟，联动输出 who/when/what、支持 50 多种语言。[项目文档](https://github.com/microsoft/VibeVoice/blob/main/docs/vibevoice-asr.md) | 减少跨模型时间轴拼接问题；适合长会 | **电脑挑战组**。7B 级别不作为手机基线；长录音性能/重叠发言仍须在本数据上验证 |
| 微软 VibeVoice-ASR-BitNet / VibeASR.cpp | 2026 官方 CPU 实现把权重由 4.62 GB 压到约 1.58 GB；作者报告相对原模型 WER 增加 1–4 个百分点，20 秒片段在桌面 CPU 上 RTF 可低于 1。[项目](https://github.com/microsoft/VibeASR.cpp) | 桌面 CPU fallback；探索更轻的端侧联合模型 | **电脑 CPU 挑战组/Android 探索项**。所给 RTF 来自桌面 CPU，不能外推手机；需验证 Android 编译、峰值 RAM、长录音和 speaker 输出 |
| 谷歌 Gemma 3n / Gemma 4 E2B | Gemma 3n 面向端侧并有音频输入；Gemma 4 E2B 的 LiteRT-LM 通用 `.litertlm` 下载文件约 **2.58 GB**，具体设备包大小不同；音频指南说明单个音频片段最多 30 秒。[Gemma 3n](https://ai.google.dev/gemma/docs/gemma-3n) · [LiteRT 官方模型说明](https://developers.google.com/edge/litert-lm/models/gemma-4) · [音频指南](https://ai.google.dev/gemma/docs/capabilities/audio) | 可能把短片段 ASR 和理解统一 | **实验组**。会议级 speaker ID 与一小时音频连续性没有 P0 现成保证，LiteRT-LM 手机接口集成工作高于纯命令行串接；不能把局部内存占用、下载文件大小和完整运行峰值混为一谈 |

**特别提醒：** `whisper.cpp` 的 `small.en-tdrz` 只做局部说话轮次标记，且是英文模型；不能替代此处的中英双语全局 diarization。[模型说明](https://github.com/ggml-org/whisper.cpp/blob/master/models/README.md)；模型仓库宣称的准确率、RTF、显存条件互不相同，不能横向直接排序。

**首轮 ASR 决策：** 先让 Whisper 多语 `small` 在现有中文录音上跑通音频输入与转写；SenseVoiceSmall int8 是低资源参照；在基础链路跑通后手工下载 FireRedASR2-CTC int8，纳入同轮较新模型对照。三者在相同规范化音频和 VAD 分段下只替换 ASR 适配器，先比较文字、时间戳、末尾覆盖和资源。说话人及纪要阶段在 S2/S3 接通后，三套配置再共用相同下游组件比较最终事实。开发集至少再加入独立中文、英文与中英混说样本，分别报告 CER/WER、语言切换和专名/数字错误。中文 CER 和中文会议事实优先决定调优方向，英文/混说仍是独立通过条件。单份现有中文录音只能证明能否运行和暴露明显错误；最终默认 ASR 要等第 6.1 节独立评测集及 Android 真机结果后确定。

**VAD 模型具体化：** P0 先在两套 pipeline 共用 [Silero VAD ONNX](https://github.com/snakers4/silero-vad/tree/master/src/silero_vad/data)，输入为规范化后的 16 kHz 音频；VAD 参数与权重哈希进入 manifest。若它漏掉短插话，需在同机评测中调整版本化阈值或替换 VAD 适配器，不允许静默裁掉尾部语音。模型文件与手工下载路径见[模型下载手册](../docs/model_download_and_offline_handoff_guide.md)。

### 3.2 说话人方案

| 方案 | 平台与来源 | 选择 |
|---|---|---|
| `sherpa-onnx` speaker diarization：segmentation + embedding + clustering | 项目支持 Android arm64 与离线说话人分离；官方示例组合 pyannote segmentation ONNX 与 3D-Speaker embedding ONNX，并提供 C API。[总览](https://github.com/k2-fsa/sherpa-onnx) · [C 示例](https://github.com/k2-fsa/sherpa-onnx/blob/master/c-api-examples/offline-speaker-diarization-c-api.c) | 手机 P0；需写一个薄的 `diarize_cli` 适配器，输出 JSON。样例程序目前把结果打印到 stderr，不能直接当稳定机器接口。**逐个核对权重来源、版本与许可** |
| pyannote `speaker-diarization-community-1` | Python/PyTorch，本地运行；模型卡显示 CC-BY-4.0，但下载需先接受条件与获取 token。[项目](https://github.com/pyannote/pyannote-audio) · [模型卡](https://huggingface.co/pyannote/speaker-diarization-community-1) | 电脑首选，**以当前 Intel Mac 的 PyTorch/torchaudio/torchcodec 依赖求解与短音频加载成功为前置条件**；只在准备阶段认证下载，正式运行用本地路径，无在线依赖 |

**术语：** diarization 回答“何时由哪个匿名人讲话”；speaker identification/verification 才涉及确认现实身份，P0 不做。单通道录音、短插话、远场、重叠发言和相近音色都可能造成 speaker 混淆；不要在评测中只数“识别出了几个人”。pyannote 公布的 AliMeeting、AMI 等 DER 基准可提供参考，但它的 H100 速度数据不能预测手机速度。[pyannote 项目基准与条件](https://github.com/pyannote/pyannote-audio)

**Intel macOS 依赖关口：** `deps_store/host-tools` 只提供 FFmpeg/CMake，不包含 PC 模型的 Python 推理依赖。`requirements-host.lock` 是旧的全 pip 方案占位文件名，当前不存在，也不一定是最终采用的锁文件形式，不能让用户执行引用它的 `pip download`。[pyannote.audio 4.0.7 元数据](https://pypi.org/pypi/pyannote.audio/4.0.7/json)要求 PyTorch ≥2.8、torchaudio ≥2.8、torchcodec ≥0.7；[PyPI 的 torch 2.8.0](https://pypi.org/pypi/torch/2.8.0/json)没有当前 macOS x86_64/Python 3.11 wheel，而 conda-forge 的 [pytorch 2.8.0](https://api.anaconda.org/release/conda-forge/pytorch/2.8.0)、[torchaudio 2.8.0](https://api.anaconda.org/release/conda-forge/torchaudio/2.8.0)、[torchcodec 0.7.0](https://api.anaconda.org/release/conda-forge/torchcodec/0.7.0) 分别列出 `osx-64/py311` 包。这只证明单包可取得，**不证明混合 conda/PyPI 环境已经求解或运行通过**。S0 应先锁定 conda 与 pip 两类依赖，让用户手工下载，再离线加载模型做短音频验证；失败时电脑 speaker 可改用已准备的 sherpa ONNX 适配器，并以新 `config_id` 标识。详见[模型下载手册 §3.4](../docs/model_download_and_offline_handoff_guide.md)。

### 3.3 总结模型与策略

| 候选 | 适用位置 | 选择理由与限制 |
|---|---|---|
| Qwen3-1.7B Q4_K_M GGUF + `llama.cpp` | Android P0 | 初版为减少手工下载量，使用[Unsloth 量化文件](https://huggingface.co/unsloth/Qwen3-1.7B-GGUF)，并在锁定清单中同时记录其仓库、SHA256 和[Qwen 官方基础模型](https://huggingface.co/Qwen/Qwen3-1.7B)；它不是 Qwen 官方发布的 GGUF。`llama.cpp` 的 [Termux 路径](https://github.com/ggml-org/llama.cpp/blob/master/docs/android.md)需实测。若要求全程官方来源，另从官方原始 Safetensors 转高精度 GGUF 后再量化；不把官方已量化 Q8 直接二次量化为 Q4，因为[量化工具提示质量风险](https://github.com/ggml-org/llama.cpp/blob/master/tools/quantize/README.md) |
| Qwen3-4B-Instruct-2507 Q4_K_M GGUF + `llama.cpp` | 电脑 P0 | 与手机使用同一提示词和运行器，但模型能力上限更高；原始权重来自[Qwen 官方仓库](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507)，初版下载的 Q4 文件来自[Unsloth 量化仓库](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF)，两者来源分别记录。当前电脑仍须预检内存与运行速度 |
| Gemma 4 E2B + LiteRT-LM | 手机挑战组 | 通用 LiteRT-LM 文件约 **2.58 GB**，不是“只需下载 1.1 GB”；需根据实际 Android SoC 选择对应单个文件，并验证命令行与音频链路。[LiteRT 官方模型说明](https://developers.google.com/edge/litert-lm/models/gemma-4) · [模型文件页](https://huggingface.co/litert-community/gemma-4-E2B-it-litert-lm) |

**纪要方法：** 不把整段一小时文字直接塞给小模型。先按 3–5 分钟或固定 token 窗口提取候选事实，再合并去重；每个候选事实必须保留 `segment_ids`，最终输出固定字段：`摘要`、`主题`、`已确认决定`、`待办（事项/负责人/期限）`、`风险与未决问题`。提示词要求只依据逐段原文，不以模型常识补会议信息；缺字段写 `null`，不能填“待定”以外的具体姓名/日期。结构校验可阻止字段缺失与无效引用，但**不能保证事实正确**，需人工抽样审阅。

**选型推断：** 本轮查到的微软、谷歌官方方案主要提供语音识别/音频理解或通用生成能力；没有将一个“手机端、命令行可直接运行、已证明中英多人会议纪要可靠”的专用模型纳入 P0。因此纪要阶段采用可替换的通用本地文本模型与证据约束，而非押注某个“会议纪要模型”名称。这个判断只针对本次检索到且满足本 Demo 约束的候选，不等于市场上不存在其他专用模型。[VibeVoice-ASR](https://github.com/microsoft/VibeVoice/blob/main/docs/vibevoice-asr.md) · [Gemma 音频能力](https://ai.google.dev/gemma/docs/capabilities/audio)

## 4. 两套离线 Demo 技术方案

### 4.1 共同契约

项目提供以下命令行入口。处理新录音时必填 `--pipeline`、`--input`、`--output-dir`：`mobile` 表示手机候选模型方案，`desktop` 表示 PC 对照模型方案；`--input` 是本地已存在的单个录音文件路径，`--output-dir` 是本次三份文档要写入的**尚不存在的目录**。

```bash
# 前期：在当前电脑上分别评估两套模型方案的质量
./run_demo.sh --pipeline mobile --input ./samples/meeting.m4a --output-dir ./outputs/meeting-mobile-host
./run_demo.sh --pipeline desktop --input ./samples/meeting.m4a --output-dir ./outputs/meeting-desktop-host

# 实机：在 Android 的 Termux 内运行同一套 mobile 方案
./run_demo.sh --pipeline mobile --input "$HOME/storage/shared/Recordings/meeting.m4a" --output-dir "$HOME/storage/shared/Documents/meeting-mobile-android"
```

`--pipeline` 选择**模型/阶段方案**，`--target` 选择**实际执行设备与二进制环境**；二者不能合并成一个 `android|desktop` 开关。`--target` 默认由运行环境识别：当前电脑为 `host`，Android Termux 为 `android`；可显式传入以复核，但与实际环境不符时预检拒绝。前期在当前电脑分别运行 `mobile+host`、`desktop+host`，Android 上运行 `mobile+android`；`desktop+android` 在 P0 拒绝。一次性 setup 从用户预先下载的本地模型目录注册权重：电脑为 `./setup.sh --target host --pipelines mobile,desktop --models-dir ./model_store`，手机为 `./setup.sh --target android --pipelines mobile --models-dir "$HOME/storage/shared/Documents/offline-minutes-models"`；setup 校验所需文件和哈希、安装或检查运行依赖，手机另检查共享存储权限，**不自动下载模型权重**。手工下载与拷贝步骤见[模型下载手册](../docs/model_download_and_offline_handoff_guide.md)。正式 `run_demo.sh` **不得触发下载或交互式授权**。如果某方案有多个已批准配置，使用 `--config configs/<config-id>.yaml` 显式选择；未指定时只使用该 pipeline 已锁定的默认配置，预检失败不得自动换一个较小模型继续运行。`--summary-lang` 默认 `bilingual`，可改 `zh` 或 `en`；若录音中出现相对日期，只有显式提供 `--meeting-date YYYY-MM-DD` 和 `--timezone <IANA 时区>` 才尝试换算绝对日期。Android 使用 arm64 原生可执行文件和 Termux 的 Python 做编排；Windows 可以先用 WSL2，原生 Windows 支持 P1。任何电脑命令都不参与手机正式推理。Termux + `llama.cpp` 的官方 Android 构建/运行文档可作为实现起点。[llama.cpp Android](https://github.com/ggml-org/llama.cpp/blob/master/docs/android.md)

```text
input.ext
  └─ common: ffprobe/ffmpeg → canonical.wav → regions/chunks
       ├─ mobile pipeline: whisper.cpp → sherpa-onnx C adapter → Qwen3-1.7B/llama.cpp
       └─ desktop pipeline: Qwen3-ASR/ForcedAligner → pyannote → Qwen3-4B/llama.cpp
                    ↓ common align/validate/export/evaluate
              内部 transcript.json + minutes.json + run_manifest.json
              交付 meeting_transcript.md + meeting_readable_transcript.md + meeting_minutes.md
```

前期在当前电脑上把两套 pipeline 跑通并作质量对比；移动 pipeline 的 `host` 构建应尽量与 `android` 构建使用**同一模型文件/量化、同一适配器源码版本、同一预处理与解码参数**。若 Android 无法使用完全相同的运行后端，必须在 manifest 标记差异，并以真机一致性测试确认电脑质量结论能否迁移。电脑上跑通 `mobile --target host` **不等于**已经证明手机可运行或手机质量相同。

**手机硬件起点（规划值，非官方最低要求）：** Android arm64、至少 8 GB RAM，优先 12 GB RAM、10 GB 可用存储；首个 10/30/60 分钟测试分别记录真实峰值。模型顺序加载/退出，限制线程与上下文；若 8 GB 设备被杀进程，降为 Whisper `base`、更小总结模型或缩短总结窗口，并保留降级标记。将单个测试机的 CPU/SoC、Android 版本和热状态写入报告。

**当前电脑的实际约束：** 本机检查结果为 `MacBookPro16,1`、Intel Core i7-9750H、16 GB RAM、AMD Radeon Pro 5300M 4 GB VRAM，没有 NVIDIA CUDA。前期两套方案都应在这台电脑上以 CPU 可运行路径开发和评测；各大模型阶段串行加载，先测峰值内存，再跑全量录音。Qwen3-ASR-1.7B/ForcedAligner、pyannote 与 Qwen3-4B 等组合的本机可运行性**尚未验证**。若预检或小样本运行失败，S0 需另建并命名 `desktop-cpu-v1` 配置，例如多语 Whisper `medium` + sherpa ONNX 说话人适配器 + Qwen3-4B 量化版，且由评测者显式选择；不得在同一个 `desktop-qwen-v1` run 内静默替换。备选模型也须先在本机实测可运行；其分数不能冒充 Qwen3-ASR 方案。未来若使用约 16 GB VRAM/32 GB RAM 的 GPU 电脑测试更大模型，应建立新的 target/设备记录和独立报告，不与当前电脑结果混写。当前电脑上的处理速度只作为研发成本，不代表最终电脑产品性能。

### 4.1.1 单命令输入与三份交付文档（P0）

**用户操作契约：** 对一份录音运行一次 `run_demo.sh`，显式传入方案、录音与输出目录；脚本按 `--pipeline` 读取已锁定的模型组合，按实际 `target` 选择对应运行器，依次完成解码、转写、说话人归属、连续发言排版和总结。运行成功后，标准输出分别以 `transcript=`、`readable_transcript=`、`minutes=` 打印三份文档的绝对路径，以及 `pipeline`、`target`、`config_id`、run 状态；不把日志正文混入文档。对同一测试音频分别运行 `mobile` 和 `desktop` 时必须指定不同输出目录，便于人工对照。

| 参数 | 规则 | 错误或默认行为 |
|---|---|---|
| `--pipeline mobile|desktop` | 必填；选择手机候选或 PC 对照模型配置，不表示程序一定在哪台设备上运行 | 缺失/未知值打印用法并非零退出；Android 不接受 `desktop` |
| `--input <文件路径>` | 必填；本地单个音频文件，按 §2.1 探测实际 stream；相对路径相对于命令当前目录解析 | 不存在、不可读、目录、URL 或不合输入边界时给稳定错误码；原件只读 |
| `--target host|android` | 可选；默认检测实际运行环境；记录到 manifest 和三个文档的元数据 | 无法识别环境时要求显式指定；显式值与实际环境不符则拒绝，不模拟手机实测 |
| `--output-dir <目录>` | **必填**；本次三份用户文档写入该目录；相对路径相对于命令当前目录解析，绝对路径原样使用。程序可创建不存在的父目录，但最后一级输出目录必须尚不存在 | 缺失时报 `OUTPUT_DIR_REQUIRED`；目录已存在时报 `OUTPUT_EXISTS`；父目录不可写或 Android 未获共享存储权限时报 `OUTPUT_NOT_WRITABLE`；均不覆盖旧文档 |
| `--config`、`--summary-lang`、`--meeting-date`、`--timezone` | 可选；分别用于显式模型版本、纪要语言与相对日期换算；其值写入 manifest | 不传则使用锁定默认配置、双语纪要、相对日期原文；非法组合在 preflight 拒绝 |

**输出位置就是命令中的 `--output-dir`，不会另选默认目录。** 以上三条示例命令成功后，文件分别位于：

```text
当前电脑（mobile）：./outputs/meeting-mobile-host/meeting_transcript.md
                    ./outputs/meeting-mobile-host/meeting_readable_transcript.md
                    ./outputs/meeting-mobile-host/meeting_minutes.md
当前电脑（desktop）：./outputs/meeting-desktop-host/meeting_transcript.md
                    ./outputs/meeting-desktop-host/meeting_readable_transcript.md
                    ./outputs/meeting-desktop-host/meeting_minutes.md
Android：$HOME/storage/shared/Documents/meeting-mobile-android/meeting_transcript.md
         $HOME/storage/shared/Documents/meeting-mobile-android/meeting_readable_transcript.md
         $HOME/storage/shared/Documents/meeting-mobile-android/meeting_minutes.md
```

`./outputs/...` 以执行命令时所在目录为基准。Android 示例使用 Termux 共享存储路径，首次 `setup` 须确认共享存储权限及父目录可写；若无权限，命令在预检阶段明确失败。实际成功时 CLI 输出解析后的**绝对路径**，便于直接打开。新 run 的用户目录只包含三份 Markdown 文档，文件名在两端相同：

```text
<本次输出目录>/
├── meeting_transcript.md            # 会议逐段转写稿，即用户所说的“会议原始文档”
├── meeting_readable_transcript.md   # 连续发言版：非总结性，按时间顺序保留全文
└── meeting_minutes.md               # 会议纪要总结稿
```

`meeting_transcript.md` 是对**原始录音内容的模型转写**，不是原始音频本身，也不宣称逐字无误。它按原始时间顺序列出每段 `seg_0001` 等稳定 ID、起止时间、`speaker_1` 等匿名说话人（重叠时列多人，无法判定时写“说话人未知”）、原语言文本和必要的不确定/重叠标记；保留问句、讨论、未形成决定的表述，不由总结模型改写。文档开头写录音文件名、时长、`pipeline/target/config_id`、转写状态和“自动转写，待人工核对”。每段用显式 `<a id="seg_0001"></a>` 锚点供纪要跳转；时间显示精确到秒，小数毫秒保留在内部 JSON，避免显示层舍入成为评测数据。

`meeting_readable_transcript.md` 是**逐段稿的非总结性连续发言视图**，由已校验的 `transcript.json` 确定性渲染，不调用总结模型，不把匿名 speaker 猜成真实姓名，也不删改或补写录音文字。每个发言块形如 `[00:00:04.574–00:00:09.774] speaker_2 · 来源：seg_0002、seg_0003`，显示原始时间轴上的首段开始和末段结束、匿名说话人及可跳到逐段稿的来源段链接。按时间顺序，只合并相邻且同一单人明确归属、没有时间重叠、段间间隔不超过 1.5 秒、合并后跨度不超过 30 秒且原文字符数不超过 300 的段；停顿、换人、未知、重叠或达到上限均断开。原始片段文字逐个保留，中文边界直接连接；两个 ASCII 词之间或 ASCII 标点后接 ASCII 词时仅加入显示空格，不更改原段内容。`speaker_status=unknown` 或 `overlap` 的每个原段独立成块，分别标“说话人未知”或“多人重叠、文字归属待核对”；即使重叠段列有两名 speaker，也不得把同一段文字复制成两人的发言。逐段 `seg_id` 在连续发言版中各出现一次且仅一次，顺序、文字与时间范围可回溯到 `transcript.json`。本版是给用户阅读和核对的派生视图；纪要仍直接读取 `transcript.json`，评测 CER/WER/DER 也只读取该权威产物。

`meeting_minutes.md` 是**基于上述转写的结构化草稿**，固定包含摘要、主题、已确认决定、待办（事项/负责人/期限）、风险、未决问题；双语默认在每条事实中同时呈现中文和英文，单语选项仅影响纪要。每条有内容的事实附原文段 ID、时间范围及到 `meeting_transcript.md#seg_...` 的相对链接；没有明确负责人/期限时显示“未提及”，内部 JSON 仍为 `null`；不得把“讨论”写成“已决定”。页首标“自动生成·待人工复核”，写 `pipeline/target/config_id` 和录音名；其来源是已校验的 `minutes.json`，而非再次独立调用模型生成 Markdown。Markdown 渲染差异不能改变字段、语言或证据引用的语义。

示意片段（仅表示输出格式，不代表任何模型实测结果）：

```text
meeting_transcript.md
  <a id="seg_0001"></a>
  [00:00:00.820–00:00:03.540] speaker_1 · seg_0001
  我们决定下周完成
  <a id="seg_0002"></a>
  [00:00:03.600–00:00:04.400] speaker_1 · seg_0002
  第一版。

meeting_readable_transcript.md
  [00:00:00.820–00:00:04.400] speaker_1 · 来源：[seg_0001](./meeting_transcript.md#seg_0001), [seg_0002](./meeting_transcript.md#seg_0002)
  我们决定下周完成第一版。

meeting_minutes.md
  已确认决定 / Decision: 下周完成第一版 / Complete the first version next week
  待办事项 / Action item: 完成第一版 / Complete the first version
  待办负责人 / Owner: 未提及
  期限 / Due: 下周 / Next week
  证据 / Evidence: [seg_0001 · 00:00:00.820–00:00:03.540](./meeting_transcript.md#seg_0001), [seg_0002 · 00:00:03.600–00:00:04.400](./meeting_transcript.md#seg_0002)
```

**交付完整性：** 常规成功和 `completed_with_warnings` 都必须有三份可打开的文件；警告状态在两种转写视图中标注说话人/时间疑点，纪要标注其引用或内容疑点。`completed_no_speech` 也交付三份文件：两种转写稿均写“未检测到语音”，纪要写“未检测到语音，未生成会议纪要”，不生成虚构条目。输入拒绝、模型缺失、阶段失败或中断时不得在用户输出目录留下“看似成功”的单份/半份文档；保留内部 run 供诊断和 `--resume <run-dir>`。三份文档先在临时目录生成、读回并校验，随后将临时目录整体提交为新输出目录；manifest 只有在三份文件都存在且哈希匹配时才标记完成。若提交与 manifest 更新之间中断，恢复时先核对三份文件哈希，再继续提交状态或重新导出。已有成功的旧版双文件 run 保持原样可读回；新 run 使用 `output_contract_version=2` 标明三文件契约，旧 manifest 缺此字段视为 v1。旧版未完成 run 因编排器变更不可跨版本续跑，应保留诊断产物并新建 run。

### 4.2 统一流水线与可插拔架构（P0）

**回答架构问题：两端共享同一条逻辑处理链；可替换的是实现该阶段能力的组件，而不只是模型权重文件。模型可插拔、可扩展和升级后兼容是 P0 架构约束。** `ffprobe/FFmpeg`、时间轴对齐规则、schema 校验、证据检查、导出与评测等确定性逻辑应尽量共用。ASR、VAD/说话人分离、总结等模型能力由适配器提供。Android 和 PC 可以使用不同运行器、模型专用预处理、线程数和内存策略，但任何差异都不得改变下游所见的数据含义。

```text
                    版本化 pipeline / target / 模型能力清单
                                     ↓
CLI → 统一编排器 → 原件/规范化音频 → 逻辑阶段计划 → 共享验证与持久化
                                          ├─ ASR 适配器 ─────────┐
                                          ├─ 说话人适配器 ────────┤→ 统一转写 → 总结适配器 → 统一纪要
                                          └─ 联合模型适配器 ──────┘
```

| 架构要求 | 必须遵守的契约 |
|---|---|
| 单一编排器 | `run_demo.sh` 只解析参数并调用共享编排器；编排器决定阶段依赖、状态、重试、缓存与产物路径。不能为 Android 和 PC 复制两套业务流水线。 |
| 版本化阶段输入/输出 | 原件和规范化音频、VAD 区间、切块、ASR 原始片段、时间戳补全片段、说话人区间、对齐转写、纪要分别有独立 schema 与版本；每个阶段读已验证的上游产物，写可读回的本地产物。模型私有输出另存，不能直接让下游依赖某家模型的字段。 |
| 模型适配器边界 | 每个适配器提供 `capabilities`、`preflight`、`run`、`normalize_output`；接受本地文件/时间轴和显式参数，返回标准产物或稳定错误码。不得在 `run` 阶段下载模型、调用云 API、修改原录音或写入其他阶段的私有状态。模型专用时间戳对齐可作为可选适配器。 |
| 模型注册与发现 | 通过本地模型清单按稳定 `model_id` 查找模型文件、权重 SHA256、适配器/运行器版本、输入输出能力、支持的 target 和许可；pipeline 配置只引用 `model_id`，不能把具体模型路径、特殊 token 或私有 JSON 字段写死在共享编排器中。 |
| 能力驱动执行计划 | 能力清单声明语言、平台/运行器、输入采样率、最长单次音频、是否产出时间戳/说话人/重叠信息、离线条件与模型文件。编排器在运行前检查能力并选择切块/对齐步骤；缺能力则明确失败或启用已配置的补足组件，不静默降级。 |
| 联合模型兼容 | 一次推理同时给 ASR、时间戳和 speaker 的模型可注册为联合适配器；把一次原始结果规范化为相同的 ASR/说话人逻辑产物。只有当输出通过对应阶段校验，才可跳过独立 diarization/对齐推理；仍分别计算 ASR 与 speaker 指标。 |
| 模型方案与执行设备正交 | `pipeline` 取 `mobile` 或 `desktop`，决定默认模型/适配器组合；`target` 取 `host` 或 `android`，决定二进制、设备路径及资源限额。模型名称可由 pipeline 配置覆盖，业务规则不得散落成按平台分叉的两套代码。P0 支持 `mobile+host`、`desktop+host`、`mobile+android`；`desktop+android` 不在 P0，预检须明确拒绝。 |
| 宿主工具定位与隔离 | `target=host` 时，`setup.sh`、`run_demo.sh` 与评测入口从自身位置确定项目根目录，并从已锁定的项目工具目录解析 `ffmpeg`、`ffprobe`、`cmake`；实际调用用绝对路径或仅在子进程中设置 PATH。不得依赖调用者当前目录、交互 shell 的 `~/.zshrc`/`~/.bashrc`、先前执行过的 `export PATH` 或系统 Homebrew。`target=android` 则解析 Termux 工具，不引用 macOS 的 conda 目录。缺工具在 preflight 明确报程序名、预期路径和安装手册，不自动联网安装；manifest 记录实际使用的程序绝对路径、版本及工具环境锁定信息。 |
| 可重复性与增量重跑 | 每个阶段的缓存键包含输入产物哈希、适配器/后端版本、模型文件 SHA256、参数、执行目标和 schema 版本。更换 ASR 只使 ASR 与其后继阶段失效；独立 diarization 的缓存可保留。联合模型更换则使其提供的全部能力及后继阶段失效。不同设备的缓存不得在未经校验时直接复用。 |
| 兼容升级与回退 | 新权重、新量化或新运行器必须作为新模型版本注册；旧版本在验证新版本前保持可运行。模型输出格式变化由适配器吸收，阶段契约变化须显式升版并保留旧读取/迁移路径；升级失败恢复旧清单与旧模型，不改写历史结果。 |
| 资源与故障隔离 | 手机可顺序运行并卸载模型，电脑可按资源并行；执行策略不能改变最终契约。某阶段失败要保留已完成产物、准确阶段状态及恢复入口，不能用上次成功文件伪装本次成功。 |
| 评测独立 | 评测器只读标准产物与 manifest，不读取某个模型的私有格式；相同标注和指标脚本可比较两个 pipeline、任意单阶段替换及联合模型。每条报告必须同时标出 pipeline 和 target，避免把 `mobile+host` 误写成 Android 实测。 |

**最低阶段接口（语义契约）：**

| 逻辑能力 | 标准输入 | 标准输出 | 必须保留的语义 |
|---|---|---|---|
| `vad` | 规范化音频及原文件时长 | `regions.json`、`chunks.json` | 语音/静音区间、块边界和绝对偏移；无语音的明确状态；模型专用分块策略可替换，但不能截断尾部 |
| `asr` | 音频视图、原文件绝对偏移、语言选项、切块清单 | `asr_raw.json` | 原语言文字、语言标签、来源块及模型实际给出的时间信息；若没有时间戳，字段为 `null`，不得伪造 |
| `timestamp_alignment`（按需） | 音频视图、`asr_raw.json`、切块映射 | `asr_timed.json` | 只补时间戳，不悄改原文；输入段与输出段的映射可追踪；每个输出转写段须有绝对毫秒起止点，只有整块时间而不能定位该段时返回 `TIMESTAMPS_UNAVAILABLE` |
| `diarization` | 音频视图、全局时长、可选人数范围 | `speaker_turns.json` | 每个匿名人讲话的绝对时间区间；重叠/未知可表达；ID 在一个文件内稳定，不承诺跨文件实名一致 |
| `alignment` | `asr_timed.json`、`speaker_turns.json`、切块映射 | `transcript.json` | 统一时间轴、多人归属/未知规则、冲突标记；规则由共享代码和版本控制，不随模型适配器私自改变 |
| `summary` | 已验证的 `transcript.json`、总结语言与结构化提示词版本 | `minutes.json` | 固定字段、每条事实的有效 `segment_ids`、缺值 `null`、待审标记 |
| `export` 中的连续发言排版 | 已验证的 `transcript.json` | `meeting_readable_transcript.md` | 只改变阅读分组，不调用模型、不修改或复制原段；每块保留时间戳、说话人状态和来源 `seg_id`，可跳回逐段稿；与另外两份文件同批提交 |

若 ASR 已提供每个输出转写段的绝对起止时间，且通过 `0 ≤ start_ms < end_ms ≤ duration_ms` 与切块偏移校验，编排器仍写一个经过校验的 `asr_timed.json`，记录 `timestamp_alignment` 阶段为 `passthrough`；只有块级边界或无时间戳时须调用已配置的对齐器。该文件只由时间戳阶段负责写入。若联合模型直接提供说话人结果，分别规范化为 `asr_raw.json` 与 `speaker_turns.json`，并只执行一次底层推理。这样每个标准产物只有一个写入所有者，不会因可选阶段产生双写或覆盖。

以 `canonical.wav` 作为不可变的共同音频基准；若某模型需要 24 kHz、不同声道或更短片段，适配器创建**派生音频视图**并记录转换参数及到原始时间轴的映射，不回写基准文件。这样能区分“模型效果差异”和“输入预处理差异”。严格的单模型 A/B 使用同一基准音频与同一非目标阶段配置；整套 Android/PC 比较则允许设备优化，但须在报告中列出差异。

**配置示例（计划接口，不代表文件已创建）：**

```yaml
pipeline: mobile
config_id: mobile-v1
pipeline_schema: "1.0"
vad: {adapter: silero_onnx, model: silero-vad-onnx}
asr: {adapter: whisper_cpp, model: whisper-small-multilingual}
diarization: {adapter: sherpa_onnx, model: pinned-segmentation-plus-embedding}
summary: {adapter: llama_cpp, model: qwen3-1.7b-q4}
offline: true
```

上例 `mobile-v1` 固定为 Whisper 工程基线。SenseVoice 使用独立 `config_id: mobile-sensevoice-v1`，FireRed CTC 使用 `config_id: mobile-firered-ctc-v1`；两者只改 `asr` 适配器/权重及各自时间戳能力和验证策略，三配置共用下游 schema、同一说话人和总结配置。未经同机质量与 Android 验证，不把任一 ASR 配置自动设为最终产品默认。`desktop` pipeline 的默认配置命名为 `desktop-qwen-v1`，只替换对应适配器/模型，并为 Qwen3-ASR 配置 `timestamp_alignment: qwen3_forced_aligner`；实际线程和内存限额由独立的 target 配置确定。更换电脑备选方案必须使用新 `config_id` 并写入 manifest。挑战 VibeVoice 时可将 `asr` 与 `diarization` 指向同一个联合适配器实例；计划器只执行一次推理，再分别验证两个逻辑产物。预检必须拒绝两种不同配置在一个 run 中争夺同一阶段的输出所有权。

#### 4.2.1 模型升级与扩展的兼容性规则

目标是**升级模型时共享编排器、其他阶段和已有结果仍可使用**。这不是保证任何未来模型都无需写代码：若新模型的推理 API 或原始输出格式改变，只修改或新增该模型适配器；只有产品要求改变标准阶段语义时，才升级共享契约并提供迁移/兼容读取。具体规则如下。

| 变更类型 | 允许修改的位置 | 对现有程序和结果的要求 |
|---|---|---|
| 同一模型的新权重/revision/量化版本 | 注册清单、`models.lock.json`、必要的模型参数 | 不改共享编排器或下游阶段；新旧权重均可按 ID 选择，已有 run 仍指向旧 SHA256 |
| 同类新模型或运行器升级（如另一 ASR） | 新增/更新对应适配器及其专用预处理、解码逻辑 | 仍输出当前 `asr_raw.json` 契约，时间戳阶段再产出 `asr_timed.json`；原 ASR 适配器和其他阶段继续工作 |
| 联合模型新增能力 | 新联合适配器、能力清单和执行计划映射 | 分别产出原有 ASR/说话人契约；旧的独立模型组合不受影响 |
| 标准字段/语义确需改变 | 新阶段 schema 版本、显式转换器或双版本读取器 | 不原地重解释旧产物；旧 run 可读、可复现；需要时由用户选择重新处理，不能静默把旧数据当新格式 |

**版本约定：** 阶段 schema 使用独立版本号。新增可选字段且旧读取器能够忽略时可保持兼容；字段重命名、必填性、时间单位、speaker 含义或证据引用语义改变时必须升主版本。升级过渡期保留旧版本读取器或确定性迁移器；若无法无损迁移，保留原始产物并要求用新 pipeline 重新生成，不伪造兼容结果。模型注册清单描述所有可选能力，`models.lock.json` 按 `config_id` 固定权重、适配器与运行器版本；每个 `run_manifest.json` 再快照该次实际使用的版本。保留旧权重及其可执行适配器/运行器包，才能按 manifest 重新执行旧配置；不同设备或后端的浮点/解码差异可能使输出文字不同，故“复现”指配置与来源可重建、结果通过约定评测容差，不承诺逐字节相同。不得只保留旧模型名称却删除实际文件。

**升级门禁与回退：** 先把新模型安装到独立目录并校验哈希/许可/离线能力；用阶段契约样例和中文、英文、混说、多人、长音频、无语音、损坏输入做适配器回归；再在当前电脑用固定评测集与旧模型并跑，记录质量和资源差异。若是移动模型，还要在 Android 验证可运行、输出一致性与性能。只有通过阶段 schema 校验、端到端单命令、历史 run 读回和已预设的质量/资源门槛，才把默认 pipeline 指向新版本；失败时恢复旧配置与旧权重。模型切换不自动删除旧版本，也不覆盖历史 manifest。上游新版本只使其阶段和后继阶段缓存失效。

**扩展性验收示例：** 将 `mobile+host` 的 Whisper ASR 换成 SenseVoice 适配器时，`diarization`、共享对齐、总结和评测器的代码不用改；新增模型如只能输出块级时间戳，能力预检要求配置时间戳对齐器，否则拒绝运行。未来加入新的说话人或总结模型，遵循同一注册、适配、校验与回退流程。

### 4.3 输出数据契约（两端完全相同）

```json
{
  "schema_version": "1.0",
  "input_sha256": "...",
  "duration_ms": 123456,
  "segments": [
    {
      "id": "seg_0001",
      "start_ms": 820,
      "end_ms": 3540,
      "speaker_ids": ["speaker_1"],
      "speaker_status": "assigned",
      "language": "zh",
      "text": "我们下周完成第一版。",
      "flags": []
    }
  ]
}
```

`speaker_status` 枚举：`assigned | unknown | overlap`，分别要求 `speaker_ids` 长度为 1、0、至少 2；如果模型检测到重叠但无法确定第二人，状态为 `unknown` 并加 `overlap_detected` flag，不凭空造 ID。`language` 枚举：`zh | en | mixed | unknown`。`start_ms/end_ms` 相对于**原始文件起点**，满足 `0 ≤ start_ms < end_ms ≤ duration_ms`；重叠发言允许不同 segment 的时间交叠。可选 `confidence` 只存模型真实提供且经过校准的值，不能把任意 logit 假装概率。

```json
{
  "schema_version": "1.0",
  "status": "draft",
  "languages": ["zh", "en"],
  "abstract": [{"claim_id": "claim_0001", "texts": {"zh": "...", "en": "..."}, "segment_ids": ["seg_0001"]}],
  "topics": [],
  "decisions": [],
  "action_items": [
    {"claim_id": "claim_0002", "task_texts": {"zh": "完成第一版", "en": "Complete the first version"}, "owner_text": null, "due_date_text": "下周", "due_date_iso": null, "segment_ids": ["seg_0001"]}
  ],
  "risks": [],
  "open_questions": [],
  "review_required": true
}
```

`abstract`、`topics`、`decisions`、`risks`、`open_questions` 均为同一种 `ClaimItem[]`：每项必须有文档内唯一的 `claim_id`、`texts` 和至少一个有效 `segment_ids`。`action_items` 为 `ActionItem[]`，每项必须有唯一 `claim_id`、`task_texts`、`owner_text`、`due_date_text`、`due_date_iso` 与至少一个有效 `segment_ids`；**缺少有效段 ID** 的候选不能进入最终数组。`--summary-lang` 取 `zh | en | bilingual`，默认 `bilingual`；`bilingual` 要求每条事实的 `texts`/`task_texts` 同时含 `zh` 和 `en`，单语只含所选语言键，不改变原语言转写。同一 item 的两个语言文本共用一个 `claim_id` 和同一组原文 `segment_ids`；两个语言文本若表达不同决定或责任人，视为纪要缺陷。`due_date_text` 保存原文的“下周”等期限表达；录音文件的创建/修改时间不能自动视作会议日期。仅在用户显式提供会议日期和时区，且相对期限能无歧义换算时才填写 `due_date_iso`，否则为 `null`；原文明确说出的绝对日期可直接保留并在日期无歧义时规范化。`owner_text` 只写原文明确指派的人或角色。所有有内容的纪要 `status=draft` 且 `review_required=true`，因为有效段引用只证明**可定位**，不自动证明该段支持该结论；事实支持性由第 6 节的人工评测核验。无语音时 `status=no_speech`，各条目为空、`review_required=false`，不生成虚构纪要。

**内部运行目录**为执行命令时所在目录下的 `runs/<input-hash-prefix>/<pipeline>/<target>/<run-id>/`，与 `--output-dir` 指定的**三文件用户输出目录**分开；CLI 另打印内部 run 目录的绝对路径，供评测和恢复使用。常规内部成功产物包含 `input.json`、`regions.json`、`chunks.json`、`asr_raw.json`、`asr_timed.json`、`speaker_turns.json`、`transcript.json`、`minutes.json`、`run_manifest.json`、`metrics.json`、`logs/`；新 run 用户输出目录只包含 `meeting_transcript.md`、`meeting_readable_transcript.md` 与 `meeting_minutes.md`。`completed_no_speech` 的内部产物只要求 `input.json`、`regions.json`、`status=no_speech` 且条目为空的 `minutes.json`、manifest 和资源指标；公开输出仍有三份显式无语音文档。ASR/说话人阶段标 `skipped`，不写伪造的空 JSON。失败运行只保留已完成内部阶段产物；manifest 是已提交产物和三份公开文档哈希的权威清单。模型私有原始输出置于 `raw/`，不供共享下游读取。`metrics.json` 在无人工参考时只记录耗时和资源；准确率需另用 `./evaluate.sh --runs runs/ --references annotations/` 计算。`run_manifest` 记录 git commit、pipeline、`config_id`/配置哈希、target、模型仓库/revision/文件 SHA256、运行后端、导出契约版本、二进制版本、预处理与解码参数、设备、开始结束时间、是否离线、各阶段状态与耗时、三份交付文件的绝对路径与 SHA256；不得包含用户音频正文或令牌。

### 4.4 状态、恢复与安全退出

| 状态/原因码 | 可观察结果 | 后续动作与保留物 |
|---|---|---|
| `INVALID_PIPELINE` / `INVALID_INPUT_PATH` / `TARGET_MISMATCH` | preflight 非零退出，指出错误参数或实际运行环境；不创建三份交付文件 | 用户修正 `--pipeline`、本地文件路径或 `--target` 后重新运行；原录音与历史 run 不变 |
| `INVALID_AUDIO` / `NO_AUDIO_STREAM` / `MULTIPLE_AUDIO_STREAMS` / `VIDEO_STREAM_PRESENT` | 命令非零退出并指明 stream 问题 | 原件不动；换单音轨文件重跑；不写成功纪要 |
| `INPUT_TOO_LONG` / `INPUT_TOO_LARGE` | 预检失败，显示时长或大小与 P0 上限 | 用户可裁剪/压缩后作为新输入重跑；原件不动 |
| `OUTPUT_DIR_REQUIRED` / `OUTPUT_EXISTS` / `OUTPUT_NOT_WRITABLE` | 未传输出目录、指定的交付目录已存在，或父目录不可写；preflight 非零退出，不创建成功文档、不覆盖旧文件 | 补全 `--output-dir`、改用尚不存在的新目录，或修复一次性存储授权后重试；已有 run 用 `--resume <run-dir>` 继续，旧目录、manifest 和录音不变 |
| `NO_SPEECH` | 终态 `completed_no_speech`，内部空纪要写 `status=no_speech`，对外三份文档均说明无语音 | 保留元数据和检测指标；允许人工确认后换输入 |
| `MODEL_MISSING` / `LICENSE_UNACCEPTED` | 运行前 preflight 失败 | 给出准确模型名和 `setup` 操作；不在正式运行暗中联网 |
| `TOOL_MISSING` | 运行前 preflight 失败，列出 `ffmpeg`/`ffprobe`/`cmake` 等缺失程序、target 和预期路径；不开始处理原录音 | 按模型下载手册 §3.3 修复 host 工具目录或 Android Termux 依赖，再运行相同命令；不改写原录音或历史 run |
| `OOM` / `TIMEOUT` / `THERMAL_LIMIT` | 标记阶段和资源快照 | 保留已提交阶段与 manifest；降低模型/窗口会生成新配置、新 run，原配置可直接恢复 |
| `DIARIZATION_UNCERTAIN` | 转写成功但部分说话人未知 | 允许生成有警示的纪要；保留源时间段，供审阅 |
| `SUMMARY_SCHEMA_INVALID` / `EVIDENCE_REF_INVALID` | 机器可判定的结构或引用失败；不写成功纪要 | 保留转写及失败候选；最多重试一次结构修复，仍失败则以新配置重跑总结或人工检查 |

**运行状态契约：** CLI 同步执行，不存在后台队列或需要手动启动的 worker。run 状态为 `preflight → running → completed | completed_with_warnings | completed_no_speech | failed | interrupted`；各阶段状态为 `pending | running | completed | skipped | failed`。每次阶段完成先以临时文件写入并校验，再原子替换正式产物、更新 manifest；中断时保留已确认完成的阶段，未提交的临时文件不能被 `--resume` 当成成功缓存。`DIARIZATION_UNCERTAIN` 进入 `completed_with_warnings` 并列出受影响 segment；人工发现“原文不支持纪要结论”记录在评测判定中，不能仅凭引用 ID 自动触发 `UNSUPPORTED_CLAIM`。

恢复入口为 `./run_demo.sh --resume <run-dir>`，从原 manifest 读取 `--output-dir` 的绝对路径，不另选新位置；只能在同一输入、配置和 target 上继续已有 run。P0 以**阶段级**产物为提交与恢复单位，中断于 ASR 时重新执行整个 ASR 阶段，不承诺块级断点续跑。`--resume` 复用阶段时必须检查输入哈希、阶段 schema、模型文件 SHA256、适配器/运行器版本和影响结果的参数；若不同，拒绝在该 run 内继续，改用原始录音创建新 run，并只从内容寻址缓存复用仍有效的独立上游产物。参数或模型变更创建新 run，旧 run 保持只读。默认本地保留原件与输出；`--delete-intermediates` 仅清理已成功提交且能从保留原件重建的规范化音频等中间文件，不能破坏该 run 的读回/评测，也永不自动删除用户原录音。

## 5. P0/P1 需求与验收

| ID/优先级 | 需求 | 可执行验收口径 | 验证负责人 |
|---|---|---|---|
| R1 P0 | 离线读取并规范化常见手机录音 | 当前电脑对第 2.1 节六组格式各至少一个文件完成探测/规范化，Android 对同一组做解码兼容验收；时长偏差 ≤100 ms，记录 hash、stream index 与 codec；多音轨/视频/损坏/超限文件非零退出且无成功纪要 | 工程 |
| R2 P0 | 长音频无截断处理 | 10/30/60 分钟测试音频各在末尾 30 秒放置人工标注的发言，确认其被转写；块偏移回原始时间轴且相邻块重复不形成双文本 | 工程/数据 |
| R3 P0 | 中文优先的中英原语言转写 | 现有中文录音先做功能冒烟；独立开发样本上分别运行 `mobile-v1`、`mobile-sensevoice-v1`、`mobile-firered-ctc-v1`，只替换 ASR，保留三者 CER/WER、语言切换、末尾覆盖和时间戳报告；最终在第 6.1 节独立评测集上与 `desktop+host` 比较，中文、英文、混说分别报告，不能仅凭单条录音、发布时间或合并平均分选默认模型 | 数据/产品 |
| R4 P0 | 匿名说话人归属 | 1/2/4 人及重叠样本输出稳定 ID；未知不强指；计算 DER、speaker-attributed WER/cpWER 与重叠召回 | 数据 |
| R5 P0 | 证据化结构纪要 | 每条摘要/主题/决定/待办/风险/未决问题含稳定 `claim_id` 和有效原文段引用；双语模式每项有中英两个意思一致的文本；缺负责人用 `null`、相对期限保留原文且不编造 ISO 日期；人工按第 6.3 节核查事实支持性 | 产品/数据 |
| R6 P0 | 单命令与离线 | 一次性 setup 后关网，当前电脑分别运行 `--pipeline mobile|desktop --input <同一音频> --output-dir <各自新目录>`，真机运行 `--pipeline mobile --input <同一音频> --output-dir <手机新目录>`；三个必填参数之外不需人工操作，每次打印三份文档的绝对路径和实际 `pipeline/target/config_id`，无下载或外传 | 工程 |
| R16 P0 | 新 shell 中可重复定位本机工具 | 在未把 `deps_store/host-tools/bin` 加入 PATH 的新非交互 shell 中，`setup.sh`/`run_demo.sh`/评测入口仍能解析并使用项目内 `ffmpeg`、`ffprobe`、`cmake`；不要求修改个人 shell 配置。工具缺失夹具触发 `TOOL_MISSING`，指出准确路径且不留下成功文档；manifest 记录实际程序路径/版本。Android 使用 Termux 工具，绝不调用宿主 conda 二进制 | 工程 |
| R15 P0 | 三份可读会议文档 | 对含中文/英文/混说、2 人及重叠发言的代表性录音，成功运行时程序在**所传 `--output-dir`** 只写 `meeting_transcript.md`、`meeting_readable_transcript.md`、`meeting_minutes.md` 三份文件，不另放到未知默认位置；逐段稿含时间、匿名 speaker、原语言文本与稳定锚点；连续发言稿按 §4.1.1 规则合并，同样逐块显示绝对起止时间与 speaker，含逐段稿来源链接，不跨换人/未知/重叠边界，不把一份文本复制成两人发言；纪要含固定栏目、双语文本与可跳回逐段稿的引用。三文件读回成功、连续发言稿来源 ID 恰好覆盖逐段稿且各出现一次、哈希与 manifest 一致。静音也交付三份明确的空状态文档；缺少/不可写/已存在的输出目录或运行失败时不留下部分成功文档 | 产品/工程 |
| R7 P0 | 可重复评测与恢复 | 中断后 manifest 为 `interrupted`，`--resume <run-dir>` 不复用未提交产物；同配置只重跑未完成阶段，模型/输入/参数/target 变更须创建新 run，并仅复用内容寻址校验通过的独立上游缓存；历史结果可读回 | 工程 |
| R10 P0 | 阶段可插拔与结果契约 | 同一录音仅替换 ASR 适配器，`asr_raw.json` 与 `asr_timed.json` 仍符合各自 schema，且说话人/总结/评测代码不变；仅受影响阶段重跑；仅替换总结模型时转写文件哈希保持不变 | 工程 |
| R11 P0 | 能力预检与配置兼容 | 缺时间戳且未配置对齐器、不支持目标语言、缺模型或双写同一阶段时，运行前返回准确错误码；有效替换不要求修改下游代码 | 工程 |
| R13 P0 | 同机质量比较与手机一致性 | 两套 pipeline 在同一电脑、同一原始录音和标注上产出可比较的质量报告；`mobile+android` 与 `mobile+host` 用相同中文/英文/混说、多人样本核对时间、文本、speaker 和纪要事实，按第 6.2 节预登记容差判定通过/需修复/需真机扩样；不把主机结果标为手机实测 | 工程/数据 |
| R14 P0 | 模型升级后向兼容与回退 | 升级一阶段模型后，旧 run 按原 schema 可读且保留模型/运行器哈希；留存旧包时可用旧配置重新执行，按 S0 预登记的同机重复性容差核对，跨设备差异另按 R13 评估；新版本不改共享编排器和无关阶段；故意提供不兼容输出时预检/校验拒绝，恢复旧配置后单命令成功 | 工程 |
| R8 P1 | 用户术语/说话人手工校正 | 可传本地词表或修订 JSON，修正被记录为人工来源，不悄改原始转写 | 产品/工程 |
| R9 P1 | 更多格式/双声道策略 | 评估独立声道、视频音轨及 iPhone 分层导出；明确各自成功/拒绝行为 | 工程 |
| R12 P1 | 联合模型兼容 | 以真实联合模型替换独立 ASR/说话人组合，只推理一次但产出两种通过校验的逻辑结果，并分别计算 ASR 和 speaker 指标 | 工程/数据 |

### 5.1 原型决策记录

这是命令行 Demo，P0 不包含新多页 UI、导航或状态工作台。**本阶段原型是可执行纵切脚本 + 三份固定 Markdown 交付文档 + 内部 JSON/manifest + 代表性音频集**；数据模式是真实录音和本地模型，不使用伪造成功的 mock。其有效期为 S0–S4 的实现与评测阶段；通过 R1–R7、R10–R11、R13–R15 的电脑与真实设备/文件验收，或明确终止该路线时结束。它验证完整文件处理与持久结果，不能证明未来手机 App 的导入、审阅、修改、可访问性或后台任务体验。若进入 App 阶段，应另做任务流/交互原型与真实端到端 UI 验收，不能用此脚本或截图推断 App 已完成。

## 6. 公平评测设计与决策门槛

### 6.1 数据集与标注

**开发起步样本**：现有中文 M4A 先作为 S0 功能冒烟输入，并人工核对其中一段真实转写；S0 还须准备至少 3 段已获使用授权的小样本，分别覆盖中文、英文、中英混说，其中至少一段含两人。S1 的 Whisper/SenseVoice/FireRed 早期 A/B 在开发集补到至少 3 份相互独立的中文录音、1 份英文、1 份中英混说后进行，仅决定**暂用的移动 ASR 配置**，不作为最终选型证据。**选型评测集**：S3 前准备至少 24 份相互独立的原始录音，中文/英文/混说各 8 份；均衡分层用于给非中文场景单独可靠的误差估计，产品决策仍以中文质量为首要关注点，并要求英文、混说通过各自门槛。按分层抽样覆盖安静/噪声、近讲/远场、1/2/4 人、插话与重叠、短/10/30/60 分钟，不要求 24 份录音覆盖所有组合的完整笛卡尔积。同一场会议剪出的多个片段属于同一组，不能当成独立录音增加样本数。人工标注原语言转写、词/句时间、匿名 speaker、重叠区间、会议关键事实及决定/待办参考；至少 20% 的录音由两人独立标注并仲裁分歧。开发集与最终评测集按原始会议分开，调模型时不能反复查看最终评测集。公开数据仅作补充：普通话会议可用 [AliMeeting/OpenSLR 119](https://www.openslr.org/119)（CC BY-SA 4.0）；英文会议可用 [AMI Corpus](https://groups.inf.ed.ac.uk/ami/corpus/) 并核对其[许可](https://groups.inf.ed.ac.uk/ami/corpus/license.shtml)；[QMSum](https://github.com/Yale-LILY/QMSum) 有会议摘要标注但其问题驱动任务不能直接代替本项目的完整纪要评测。

### 6.2 评测地点与证据层级

| 阶段 | 执行地点与配置 | 回答的问题 | 不能据此声称 |
|---|---|---|---|
| 开发、联调与全量质量评测 | **当前电脑**；同一批录音分别执行 `mobile+host` 和 `desktop+host`，都通过共享编排器与标准产物 | 两套模型/算法方案在受控输入下的 CER/WER、DER、纪要事实性与误差归因；也是模型替换的快速回归环境 | `mobile+host` 的耗时、内存、电量等于手机表现，或该方案已在手机上可运行 |
| Android 端侧一致性与功能验收 | **真实手机**；执行 `mobile+android`，优先用与主机相同的模型文件 SHA256、量化、预处理和解码设置；至少 6 份已标注录音，中文/英文/混说各 2 份，其中至少 2 份含多人 | 手机上是否离线完成、输出结构/时间轴是否正确；主机质量结论能否迁移到手机 | 仅凭同一模型名就认定结果完全一致；不同后端可能有数值差异 |
| Android 性能与稳定性评测 | **真实手机**；10/30/60 分钟录音，冷/热机重复 | RTF、峰值 RAM、磁盘、电量、温升、崩溃和热降频；决定移动路线是否可行 | 用电脑模拟性能替代手机实测 |

跨设备一致性比较的是**可观察结果**，不要求 JSON 字节完全相同：逐段时间轴和覆盖率应保持正确；对差异样本计算 CER/WER、DER 的主机—手机差值，并人工复核纪要中的决定/待办是否改变。S0 用已标注的小样本和实际后端预登记时间戳、CER/WER、DER、speaker 数量及纪要关键事实的容差，再运行 S4 对比；报告对每项给出通过/超过容差和样本编号，不得事后放宽。任一关键事实出现差异、末尾缺段，或单项质量差值超过容差时，结论为**一致性未通过**，先定位量化文件、运行后端、音频预处理、线程/解码参数；修复并重测，或扩大真机质量评测，以真机结果重新判定移动路线。首次建议以 **1 个百分点的 CER/WER/DER 差值作为调查触发线**，它是调试起点，不代替预登记的最终通过阈值。手机方案的最终选型必须同时有主机质量报告、真机一致性报告和真机性能报告。

### 6.3 指标与计算规则

| 维度 | 指标 | 计算/记录方式 |
|---|---|---|
| ASR | 中文 CER、英文 WER、混说分语种 CER/WER | 标注者先定语言边界；中文按字、英文按词；统一全角/半角、大小写、标点和数字归一规则并版本化；逐录音与按录音宏平均报告，附分布/区间；不以翻译文本对参考转写 |
| Speaker | DER（含 missed speech、false alarm、speaker confusion）、重叠区间召回、speaker-attributed WER/cpWER | 固定 collar（建议 0.25s）并另报无 collar 结果；speaker 匹配按会话最优映射；重叠单独分层 |
| 时间 | 起止点误差中位数/P90、末尾覆盖率 | 对人工参考边界；整段不能只对上文本而错位 |
| 纪要 | 关键事实 precision/recall、无依据事实率、决定/待办字段完整率、中英表达一致率、人工 1–5 分可用性 | 两名评审盲评所有决定/待办及抽样摘要条目，按原音频和引用段判“支持/部分支持/不支持/不可判定”，分歧仲裁；无依据事实率=不支持的事实条数/全部输出事实条数，分母为 0 时记不适用并单列；决定/待办召回率=被正确覆盖的人工参考决定/待办数/全部人工参考决定/待办数；双语逐项检查意义一致；可用性 1=不能使用、3=需大改、5=仅少量编辑；ROUGE 仅辅佐 |
| 资源 | RTF、冷启动/热启动耗时、峰值 RSS/VRAM、磁盘、Android 电量与温升、失败率 | 电脑资源指标只描述该电脑；手机资源指标只在真机测。10/30/60 分钟每档至少 3 次，注明 SoC、线程、量化、网络状态和热启动条件；RTF=处理秒数/音频秒数 |

### 6.4 初版决策规则（产品目标，待真实数据校准）

手机方案优先进入 App 可行性验证，前提是：① `mobile+android` 对 30 分钟录音完全离线、无崩溃、无静默截断，且通过与 `mobile+host` 的一致性核对；② **同机质量比较**中，按录音配对计算的 `mobile+host` 中文 CER 和英文 WER 分别不比锁定配置的 `desktop+host` 高 **5 个百分点以上**，混说录音按中文/英文片段分别算 CER/WER 并适用相同的 5 个百分点差值门槛，speaker-attributed WER 不高 **8 个百分点以上**；中文是首要诊断和调优维度，英文、混说仍需独立报告和通过门槛，不能用中文成绩抵消其失败；③ 关键决定/待办的无依据事实率 ≤ **5%**、人工参考决定/待办召回率 ≥ **80%**，且人工可用性均分 ≥ **4/5**；④ 真机处理 30 分钟音频 ≤ **30 分钟**、峰值内存不触发系统回收，并在 60 分钟录音上能够完成。S0 需要先锁定用于②的电脑对照 `config_id`；如果因本机资源限制改用 CPU 备选，必须记录新配置并重新确认它是否仍是有意义的电脑产品候选，不能通过选弱对照让手机方案“过关”。质量差值按独立录音配对报告均值和 bootstrap 区间；样本区间横跨通过/不通过边界时结论为**证据不足，继续补样本**。以上均是预设 **go/no-go 门槛，不是模型性能事实**。若手机一致性失败，主机质量分数不得用于移动产品结论，须修复差异或改用真机质量评测。若其他门槛失败，先定位是输入/ASR/说话人/总结哪个环节；只在瓶颈环节换模型。若手机长期无法满足，保留同 schema 的电脑方案作为产品回退。

**消融实验：** (A) 人工正确转写 + 同一总结模型，测总结上限；(B) 相同 ASR + 人工正确说话人，测 diarization 影响；(C) 相同转写 + 不同总结模型，测模型差异；(D) 同一端到端组合处理不同录音格式，测解码和音质影响。这比只对比最终纪要更能说明取舍。

## 7. 交付切片、依赖与就绪判断

| 切片 | 交付物及独立验收 | 依赖/暴露/恢复 |
|---|---|---|
| S0：架构与评测契约 | 至少 3 段已授权联调样本、标注规范、阶段 schema、`--pipeline/--input/--output-dir` 命令契约与三份公开 Markdown 的样例、pipeline/target 能力清单、模型注册清单与锁定格式、兼容/回退样例、指标脚本；预登记同机重复性与跨设备一致性容差；当前电脑的 CPU/RAM 预检与固定样例读回；**先求解并固定 Intel Mac 的 conda 原生包/PyPI wheel 双清单，交用户手工下载后离线安装和短音频加载验证** | schema/标注规范可先完成；模型可行性须另行预检；列明电脑可运行/不可运行的组合，完整 24 份评测集不阻塞 S1；未通过宿主依赖/加载关口前不把 `desktop-qwen-v1` 宣称可运行 |
| S1：电脑上的双方案转写 | 共享编排器与音频规范化；先用现有中文录音跑通 `mobile-v1`，再在开发集用同一规范化音频与 VAD 结果分别运行 Whisper、SenseVoice、FireRed CTC 的移动 ASR 配置，记录中文 CER、英文 WER、混说错误、时间轴及资源；电脑对照优先测 Qwen3-ASR/ForcedAligner，若本机不可运行则记录并启用命名的 CPU 备选 | 依赖 S0 版阶段 schema；保留原件，失败从规范化音频重跑；切换 ASR 适配器并恢复旧版本，验证插拔与回退边界；开发集决定的移动默认仅为暂定，S3 独立评测后才能确定 |
| S2：电脑上的说话人纵切 | 当前电脑运行 sherpa 与 pyannote 适配器 + 全局对齐，两个 pipeline 均输出稳定 speaker ID | 独立 DER 评测；未通过时可输出 `unknown`，不掩盖 |
| S3：电脑上的证据化纪要与连续发言稿 | 当前电脑运行两套本地 LLM、两级摘要、JSON Schema/引用校验，并从内部 JSON 导出三份 Markdown，验证连续发言稿的来源覆盖、时间戳与说话人、链接及三文件原子提交；以第 6.1 节至少 24 份独立录音完成双方案同机质量评测，并验证切换总结模型后旧 run 仍可读回/重执行 | 依赖 S1/S2 与完整评测集；失败保留 transcript，并用 `--resume <run-dir>` 从未完成的总结阶段恢复 |
| S4：Android 实机验证 | 构建/运行 `mobile+android`；验证同一命令和三文件交付；与 `mobile+host` 做小样本质量一致性核对，并在真机上完成性能、离线和稳定性测试 | 不要求电脑对照方案上手机；不一致时先定位后端/量化/预处理差异，必要时在手机扩大质量评测 |
| S5：挑战模型与升级演练 | VibeVoice、Gemma 等首轮以外模型按瓶颈逐项挑战；验证联合模型只推理一次且填满标准阶段产物；执行旧 run 读回、新模型并跑、默认版本切换及回退 | 挑战项失败不破坏基线；模型切换写入 manifest；若当前电脑无法运行则明确标为未评测 |

### 7.1 来源、产物所有权与消费链

| 对象/产物 | 权威来源与唯一写入者 | 下游消费者 | 缺失或无效时 |
|---|---|---|---|
| 原录音与使用授权 | 录音提供者；输入文件只读，不由 Demo 修改 | `ffprobe`/FFmpeg、评测标注 | 无文件/无授权不能进评测集；CLI 输入缺失直接失败 |
| 编解码事实与 `input.json`/规范化音频 | `ffprobe` 的实际 stream 结果；文件探测/规范化阶段写入 | VAD、ASR、diarization、manifest | 拒绝并报告原因，不按后缀猜、不从旧缓存取别的文件 |
| `regions.json`/`chunks.json` | VAD/切块阶段 | ASR、完整性校验、资源统计 | 无语音走 `completed_no_speech`；其余失败不得进入 ASR |
| 模型权重、许可、配置 | 各发布方模型卡和许可；本地注册清单及 `models.lock.json` 固定实际版本 | preflight、各模型适配器、manifest | setup 报缺失；正式运行 `MODEL_MISSING`/`LICENSE_UNACCEPTED`，不联网下载 |
| `asr_raw.json` → `asr_timed.json` | ASR 适配器 → 时间戳阶段分别独占写入 | 时间戳阶段 → 共享转写对齐器、评测器 | 缺文字/无法补时间时报阶段失败；不能由总结模型猜补 |
| `speaker_turns.json` | diarization 适配器；联合模型也必须经该标准写入口 | 共享转写对齐器、评测器 | 允许显式未知但不以单人标签假补多人；推理失败保留 ASR 产物 |
| `transcript.json` | 共享对齐与校验阶段 | 总结适配器、评测器、Markdown 导出 | 缺时间/非法 speaker 结构阻断总结，不用私有模型输出绕过 |
| `minutes.json` | 总结适配器只在 `raw/` 写候选；总结阶段的结构/引用验证器唯一负责提交正式 JSON | Markdown 导出器、人工评测器 | 验证失败保留 transcript 与候选，不提交正式纪要；无语音则提交 `status=no_speech` 空结构 |
| `meeting_transcript.md`/`meeting_readable_transcript.md`/`meeting_minutes.md` | 共享导出器从已校验的 `transcript.json` 渲染逐段稿和连续发言稿，从 `minutes.json` 渲染纪要，三份一同提交；无语音转写稿由明确终态渲染 | 用户、人工复核者；连续发言稿来源链接和纪要证据链接均消费逐段稿锚点 | 任一文件缺失、不可读或链接无效时交付失败，不把部分文件标为完成；`no_speech` 三份都显式说明 |
| `run_manifest.json` | 统一编排器 | `--resume`、评测器、历史读回、依导出契约版本校验两份旧文件或三份新文件哈希 | 已提交产物和版本以 manifest 为准；损坏时不猜测旧文件是否成功，要求新 run |

这是**本地文件导入、同步命令执行**的 Demo：没有跨服务主数据、后台队列、审批人或在线投影。S0 冷启动只允许存在系统依赖和已通过 `setup` 安装的模型，不预置某段录音、转写或会议对象；首次输入也必须由同一命令完成处理。若未来加入 App 后台任务或云同步，需另定义持久任务、重试与用户可见恢复路径，不能把当前 CLI 状态当成已满足那些产品要求。

### 7.2 CLI 端到端场景账本

| 场景与起点 | 动作及阶段所有者 | 可读回的结果/成功判据 | 失败与恢复 |
|---|---|---|---|
| C1 冷启动：只有本地授权录音，未有任何该录音的 run | 先执行一次 `setup` 安装锁定模型；随后断网执行 `--pipeline mobile|desktop --input <录音> --output-dir <新目录>`；统一编排器依次驱动各适配器 | 新 run 的 manifest 标 `completed` 或在说话人不确定时标 `completed_with_warnings`；命令指定的目录恰有三份可读 Markdown，CLI 打印其绝对路径，连续发言稿带绝对时间及说话人并回链逐段稿，纪要链接跳回转写段，末尾发言可定位；内部 JSON 与三份文件哈希可读回 | 缺模型/输出目录不可写在 preflight 停止；运行命令不自动下载；修复前置条件后对原文件重新运行 |
| C2 静音录音、损坏录音或多音轨文件 | 文件探测/VAD 阶段识别 | 静音录音为 `completed_no_speech`，三份公开文档均明确无语音；无效文件非零退出且无成功文档 | 用户换单音轨有效录音重跑；原文件不被修改 |
| C3 2–4 人会议，含短插话/重叠 | ASR、diarization、共享时间轴对齐、总结 | `speaker_ids` 可表达单人/多人/未知，跨块 ID 稳定；纪要引用有效段；DER 与重叠召回可计算 | 不确定归属标 warning；仍可审阅转写，不能假称每段都确定 |
| C4 30 分钟录音在 ASR 中断 | 编排器写阶段状态和已完成的上游阶段；用户再次执行 `--resume <run-dir>` | 已提交的独立上游阶段不重跑；整个未提交的 ASR 阶段重算；完成后 manifest 与产物一致 | 模型或配置变更创建新 run，不能混用旧阶段结果；旧 run 保持可读 |
| C5 先有旧模型结果，再升级 ASR/总结模型 | 模型注册、preflight、阶段适配器、评测器 | 新 run 使用新 `config_id`，旧 run 保留锁定信息可读；无关阶段不变；新旧报告可并排 | 新模型格式/质量/资源不合格时恢复旧默认配置，旧单命令再次成功 |

### 7.3 实施就绪判定

**有条件就绪：S0 可立即开始，S1 在 S0 固定阶段 schema、模型注册/锁定格式与当前电脑可运行模型组合后开始。** 共享逻辑阶段、适配器边界、输入/输出语义、升级兼容规则与错误 oracle 已定义；具体机器可验证 schema、旧版本读回样例和电脑内存预检是 S0 的首批交付物。S2/S3 可先在当前电脑验证；Android 说话人 ONNX 权重的完整许可链、目标手机型号与原生构建/峰值性能还没有实测，故不能称整套手机产品“已可落地”。这些事项不阻碍 S0；在宣布 S4 或最终技术选择通过前必须关闭。未来 App 的交互设计、后台任务与发布许可属于独立阶段决策，不在此 Demo 的实施就绪结论内。

## 8. 风险、反证与待决问题

| 风险/反证 | 影响与验证/应对 |
|---|---|
| 小模型总结会把“讨论”写成“决定”，或编造负责人/截止日 | 逐条引用、缺字段 `null`、盲评事实性；必要时先抽取再改写，保留人工复核 |
| 说话人标签在切块边界漂移；重叠发言被单人吞掉 | 全局聚类、时间对齐、重叠单测；允许 `unknown`，不强行全覆盖 |
| 端到端长音频模型看似省拼接但资源大/超时 | VibeVoice 7B 与 BitNet 分开测试，记录完整 60 分钟 RTF、内存、末尾覆盖；作者的 20 秒桌面基准仅作探索线索。[BitNet 官方基准说明](https://github.com/microsoft/VibeASR.cpp) |
| Gemma 4 有移动音频能力，但单片段音频长度限制与会议 speaker 一致性未解决 | 按 30 秒切片加显式全局 speaker 组件后再比；先验证 LiteRT-LM 手机命令行可实际读取音频。[谷歌音频指南](https://ai.google.dev/gemma/docs/capabilities/audio) |
| SenseVoiceSmall 仓库代码 MIT 与模型权重“model-license”不同 | Demo 可以调研；产品发布前逐项审查权重与衍生 ONNX 的授权、署名及分发条件。[代码许可](https://github.com/FunAudioLLM/SenseVoice/blob/main/LICENSE) · [权重许可](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE) |
| 把 FireRedASR2 完整 AED/LLM 的公开准确率套用到 sherpa 的 2026 CTC int8 转换包 | 转换包仅含 CTC 分支；将其视为独立模型配置，在相同音频、VAD 和评测规则下重测 CER/WER、时间戳、峰值内存与真机耗时，不能以原模型榜单推断实际产品质量。[sherpa 转换包说明](https://k2-fsa.github.io/sherpa/onnx/FireRedAsr/pretrained.html) · [原项目](https://github.com/FireRedTeam/FireRedASR2S) |
| Android 机型差异、热降频、Termux 后台限制 | 明确测试机，前台运行；冷/热机重复；不把一次成功推广为“所有手机可用” |
| 当前电脑的 16 GB RAM/无 CUDA 可能限制原定电脑候选模型 | S0 实测内存预检；必要时启用命名的 CPU 备选，并保留“原模型未在当前电脑评测”的事实，不用备选成绩代替 |
| 上游模型升级改变输出字段、时间单位、tokenizer 或推理 API，导致旧流程失效 | 将变化限制在版本化适配器/能力清单；标准语义变更时升 schema 主版本并保留旧读取或显式迁移；先并跑、再切默认、失败回退旧锁定版本 |
| 录音包含个人/商业机密 | 原件与生成物仅本地；日志不记录正文；评测前获取授权，删除策略可控；模型下载和正式推理分离 |

**需要用户/工程后续确定：** ① 目标 Android 机型、RAM、SoC、系统版本（决定性能验证）；② 主要录音场景：手机贴近录、桌面会议、电话、线上会议外放；③ 典型录音时长及可接受处理等待；④ 纪要最终语言偏好（双语默认）；⑤ 对商业分发的模型许可容忍度。以上都不阻止 S0/S1；会改变最终产品路线与资源预算。

## 9. 研究方法、来源与复核清单

本轮先检索项目本地文件与缓存，再用 `web-search-free` 的免费搜索发现官方 URL，随后直接抓取并检查官方项目、模型卡、Android/Apple/Google 文档、许可和数据集说明；没有调用 Tavily/Firecrawl 付费搜索、抓取、Map 或 Deep Research API。报告采用多角度、来源交叉核验的深度研究写法；搜索摘要只用于找 URL，不单独支撑结论。来源核对日期均为 **2026-11-06**。动态的仓库版本、许可证和手机性能在正式实现前应重新核对。

### 核心一手来源

1. [Android supported media formats](https://developer.android.com/media/platform/supported-formats)；[Apple Voice Memos 导出](https://support.apple.com/guide/iphone/export-a-recording-to-files-iph831c37815/ios)：输入容器/编码边界。
2. [whisper.cpp 项目与 Android 支持](https://github.com/ggml-org/whisper.cpp)；[模型大小与多语说明](https://github.com/ggml-org/whisper.cpp/blob/master/models/README.md)：跨端 ASR 基线。
3. [sherpa-onnx 项目](https://github.com/k2-fsa/sherpa-onnx)；[speaker diarization 文档](https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/index.html)；[C API 示例](https://github.com/k2-fsa/sherpa-onnx/blob/master/c-api-examples/offline-speaker-diarization-c-api.c)：手机说话人链路。
4. [SenseVoice 项目](https://github.com/FunAudioLLM/SenseVoice)；[sherpa SenseVoice ONNX 模型说明](https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html)；[FunASR 模型许可](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE)：2024 轻量中英 ASR 参照及授权差异。[sherpa FireRedASR2-CTC int8 说明](https://k2-fsa.github.io/sherpa/onnx/FireRedAsr/pretrained.html)；[FireRedASR2 原项目](https://github.com/FireRedTeam/FireRedASR2S)：2026 转换包和完整原模型的能力边界。
5. [Qwen3-ASR 项目](https://github.com/QwenLM/Qwen3-ASR)；[sherpa Qwen3-ASR ONNX/Android 文档](https://k2-fsa.github.io/sherpa/onnx/qwen3-asr/index.html)；[Qwen3-4B-Instruct-2507 原始模型](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507)；[Qwen3-1.7B 原始模型](https://huggingface.co/Qwen/Qwen3-1.7B)；[Unsloth 1.7B Q4](https://huggingface.co/unsloth/Qwen3-1.7B-GGUF) 与[4B Q4](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF)：电脑 ASR、手机第二轮 ASR 与两端总结模型，原始/量化来源分开记录。
6. [pyannote.audio 项目](https://github.com/pyannote/pyannote-audio)；[Community-1 模型卡](https://huggingface.co/pyannote/speaker-diarization-community-1)：电脑端说话人分离及 gated 下载条件。
7. [微软 VibeVoice-ASR 文档](https://github.com/microsoft/VibeVoice/blob/main/docs/vibevoice-asr.md)；[VibeASR.cpp/BitNet](https://github.com/microsoft/VibeASR.cpp)：长音频联合 ASR 与 CPU 挑战方案。
8. [谷歌 Gemma 3n](https://ai.google.dev/gemma/docs/gemma-3n)；[Gemma 4 LiteRT 文件大小与部署](https://developers.google.com/edge/litert-lm/models/gemma-4)；[音频指南](https://ai.google.dev/gemma/docs/capabilities/audio)；[LiteRT-LM](https://github.com/google-ai-edge/LiteRT-LM)：端侧音频模型与限制。
9. [llama.cpp Android/Termux](https://github.com/ggml-org/llama.cpp/blob/master/docs/android.md)；[FFmpeg](https://ffmpeg.org/ffmpeg.html)；[ffprobe](https://ffmpeg.org/ffprobe.html)：命令行端侧实现与音频处理。
10. [AliMeeting](https://www.openslr.org/119)；[AMI](https://groups.inf.ed.ac.uk/ami/corpus/)；[QMSum](https://github.com/Yale-LILY/QMSum)：补充评测数据，不替代已授权真实手机录音。

### 实施前复核清单

- [ ] 固定 Git commit、模型 revision/SHA256、模型权重许可和依赖版本，写入 `models.lock.json`。
- [ ] 用替换一个 ASR 和一个总结模型的演练证明共享编排器/无关阶段不改；用不兼容输出证明预检或 schema 校验会拒绝。
- [ ] 用升级前 run 证明历史结果可读/可复现；切换新默认版本失败后能恢复旧模型配置并完成单命令处理。
- [ ] 在目标 Android 真机证明 FFmpeg、Whisper、sherpa C 适配器、llama.cpp 各自可运行，随后证明同一单命令完整跑通。
- [ ] 在断网环境从原始 M4A 到纪要完成一次，并确认没有任何音频/转写外传。
- [ ] 分别用 `--pipeline mobile` 与 `--pipeline desktop` 处理同一录音并指定不同 `--output-dir`；检查文件只写到指定位置、恰有三份 Markdown、连续发言稿每块含时间/说话人/有效来源链接且来源段不丢不重、纪要引用能跳回逐段稿、manifest 记录三个文件的 SHA256；真机指定共享存储输出目录重复 mobile 命令验收。
- [ ] 用同一批人工作标注录音比较 ASR、speaker、纪要与资源，不引用作者基准替代测试。
- [ ] 在选产品路线前再核对发布许可、第三方模型缓存/日志行为和目标机型资源。

## 10. 本轮 PRD 与技术方案评审记录

**评审范围：** 本轮是文档级评审与修订，不代表模型已在本机或 Android 实测。按需求可观察性、输入与产物来源、阶段所有权、失败/恢复、同机对照与真机证据、版本升级兼容逐项检查；第 9 节的外部来源沿用本文截至 2026-11-06 的研究记录。严重度中，“阻断”表示原表述会导致两个合理实现产生不兼容结果；“重要”表示验收或选型可能得出不同结论。

| 编号/严重度 | 修订前的歧义或冲突 | 本版决定与可观察证据 | 状态 |
|---|---|---|---|
| F01 阻断 | ASR 时间戳与对齐器可能写同一产物，无法确定时间轴责任人 | `asr_raw.json`、`asr_timed.json` 分离；即使直通也由时间戳阶段提交并校验绝对毫秒，见 §4.2 | 已澄清，待 S0 schema 实证 |
| F02 阻断 | 单一 speaker 字段无法表示重叠讲话，未知归属也缺语义 | `speaker_ids` 数组和 `assigned/unknown/overlap` 枚举，含合法组合与 warning，见 §2.2、§4.3 | 已澄清，待 S2 真实样本验证 |
| F03 重要 | “常见手机格式”不限定音轨、视频、时长、损坏输入，验收范围不可比 | 六组编码/容器、单音轨音频、60 分钟/2 GiB 上限及稳定拒绝码，见 §2.1、R1 | 已澄清，待两端解码验收 |
| F04 重要 | 双语纪要、负责人和“下周”等相对期限缺确定结构 | `ClaimItem/ActionItem`、双语文本同源 ID、显式会议日期和时区、缺值 `null`，见 §4.1、§4.3、R5 | 已澄清，待结构校验与人工评测 |
| F05 重要 | 有效引用 ID 容易被误当成“事实获原文支持” | 引用只做存在性校验；有内容纪要标 `draft`，事实支持性由盲评与仲裁判定，见 §4.3、§6.3 | 已澄清，待评测集执行 |
| F06 重要 | 本机跑不动电脑首选模型时，静默换弱模型会污染手机/电脑比较 | CPU 备选使用独立 `config_id`；锁定电脑对照后才开展配对比较，见 §4.1、§6.4 | 已澄清，待 S0 本机预检 |
| F07 重要 | 把完整 24 份标注集放到开发起步，容易让 S0/S1 无法独立交付 | S0 使用 3 份联调样本；S3 前完成 24 份独立录音的选型集并隔离开发集，见 §6.1、§7 | 已澄清，待收集授权样本 |
| F08 重要 | 静音、说话人不确定、中断与失败的“成功文件”边界不清 | 明确 run/阶段状态、`completed_no_speech` 最小产物、manifest 权威清单及阶段级恢复，见 §4.3–§4.4、C1–C4 | 已澄清，待纵切测试 |
| F09 重要 | “模型可升级”未限定旧权重/运行器保留和缓存失效边界 | 注册清单与锁定哈希、旧包留存、阶段 schema 升版、独立缓存键和回退演练，见 §4.2.1、R10/R14、C5 | 已澄清，待升级演练 |
| F10 重要 | 电脑质量结论可能被误写为手机质量，且一致性没有判定规则 | `pipeline`/`target` 分离；S0 预登记容差、S4 真机样本逐项判定，失败则修复或真机扩样，见 §6.2、R13 | 已澄清，待真机验证 |
| F11 一般 | 规范化音频两个文件名、恢复粒度在阶段和块之间摇摆 | 统一 `canonical.wav`；P0 只承诺阶段级原子提交与恢复，见 §2.2、§4.4、C4 | 已澄清，待脚本实现 |
| F12 重要 | 原先只定义逐段稿和纪要，未定义用户所需的连续发言稿；旧版还把交付固定为两份文件 | 维持三个必填参数与显式输出目录，新 run 固定三份 Markdown 文件；连续发言只从已验证转写确定性派生，三份原子提交；旧版双文件 run 保持只读兼容，见 §4.1.1、§4.3、R6/R15 | 已澄清，待 S3/S4 验收 |
| F13 重要 | 简单按 speaker 合并可能掩盖换人、重叠或未知归属，并使纪要证据链接失效 | 仅合并连续确定单人段；未知与重叠独立显示，保留每个来源 ID 的回链并检查恰好覆盖；纪要仍消费 `transcript.json` 且链接至逐段稿，见 §4.1.1、R15 | 已澄清，待含重叠参考样本验收 |

**冲突取舍：** 以输入实测 stream 而非扩展名决定接收；以 manifest 而非目录中孤立文件决定阶段是否完成；以预登记容差而非事后观感决定跨端一致性；以当前电脑可运行且标明身份的配置作为对照，不以未运行的大模型或无标签降级结果充当对照；以人工证据判定事实正确性，结构校验只负责机器能证明的条件。

**复核后的就绪结论：** S0 的问题、目标、非目标、使用者、P0/P1 优先级和代表性场景已有明确范围；主要 P0 需求均有产物/指标/错误状态作为验收观察点，失败可从原件或已提交阶段恢复。S0 可实施；S1 取决于 S0 的机器可验证 schema、锁定配置和本机资源预检；S2/S3 取决于真实模型/标注数据；S4 与最终手机产品路线还取决于模型权重许可、目标机型、真机一致性和性能。本文**未宣称整套方案已经实施就绪或模型效果已达标**。未来 App 流程、跨设备同步、后台任务、审批与发布属于新范围，需要另立 PRD 与验收。

### v0.8 三文档增量评审与兼容决策

本次为**限定范围的文档到产品评审**：用户明确要求“逐段排版”和“连续发言版”分别作为文件，且后者逐块显示起止时间和说话人。该用户决定优先于此前两文件契约；核对了 §0–§7 的输出承诺、导出与续跑代码、旧版成功 run、现有中文录音及测试。此增量不重新宣称 S0–S3 的整体质量达标，也不证明 Android 性能或说话人准确率。

| 增量 P0 关口 | 权威规则、可观察结果与验证路径 | 恢复/限制 |
|---|---|---|
| 三文件交付 | 新 run 的 `output_contract_version=2`；指定目录恰有三份固定 Markdown，CLI 打印三条绝对路径，manifest 哈希逐一匹配；从真实 M4A 执行单命令并读回 | 输出目录已存在时拒绝覆盖；导出失败保留内部 JSON，修复后按同版 `--resume` |
| 连续发言完整性 | `transcript.json` 是唯一来源；每个原段 ID 在阅读稿来源链接中恰出现一次，每块有绝对起止时间及 speaker/未知/重叠标示；用单测、真实转写的来源覆盖校验及人工抽读验证 | 归属不确定或重叠时不强并、不实名；不能据排版判断 speaker 模型准确率 |
| 纪要与旧版兼容 | 纪要仍从 `transcript.json` 生成，证据仍指向逐段稿；旧成功 run 缺导出版本视为 v1，`--resume` 只读核对原两文件与哈希；用旧 run 回归和新 run 续跑验证 | 旧版未完成 run 不跨编排器版本恢复；保留旧诊断产物，新建 run |

**增量切片：** 先锁定三文件名称、来源与兼容契约；再实现纯确定性连续发言分组和边界单测；最后接入原子导出、三文件哈希及真实 M4A 端到端读回。每片可独立校验；不触碰模型权重或已有旧版成功文件。对外是否把匿名 `speaker_1` 映射为真实人名、是否让人工修订稿参与纪要、以及 Android 上的阅读体验，均不属于本次三文档增量。

**增量复核结果：** 2026-11-07 在现有 217 秒 M4A 上完成新 PC 回退配置的单命令端到端运行，指定目录恰有三文件；81 个逐段来源在 62 个连续发言块中各出现一次，发言块均带时间与说话人状态；三份 SHA256 与 manifest 匹配，纪要证据链接有效，`--resume` 读回通过。静音 `mobile+host` 运行也交付三份无语音文档；旧成功双文件 run 升级后只读读回通过；20 项自动测试通过。**三文件功能增量在当前电脑上验收通过**；S3 的人工质量门槛和 S4 的 Android 实机门槛仍按 §6–§7 独立验收，不由此替代。工程记录见[评测与就绪记录](../docs/evaluation_protocol.md)。
