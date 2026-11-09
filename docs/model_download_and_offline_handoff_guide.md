# 离线会议转写 Demo：模型手工下载与交接手册

> 核对日期：2026-11-06（America/New_York）  
> 本机工具环境修订：2026-11-07  
> 对应方案：[离线录音转写与会议总结 PRD](../prd/offline_recording_to_minutes_prd_and_technical_selection.md)  
> 原始适用阶段：先在当前 Intel Mac 上开发、联调、比较两套方案，再把 `mobile` 方案放到 Android 真机测试。下面的命令供你**自己在终端执行**；编写本手册时没有下载模型权重、源码仓库或运行依赖。
> **PC MVP 后续决策（2026-11-09）：**本期只以 Silero VAD、SenseVoice INT8、Qwen3 ForcedAligner、NVIDIA Nemotron-3 Q8、Qwen3-4B Q4 打通全链路，不做说话人模型间效果对比。下文 B1/B3 和早期“PC 对照”顺序是历史 Demo 记录，**本期不要执行 B1/B3 的下载命令**；旧模型可继续供独立 CLI 历史回归。本期范围以 [PC MVP PRD §4.1.4](../prd/pc_local_mvp_prd_20261109.md) 为准。

## 1. 先看结论：到底要下载什么

这款 Demo 需要四类能力：找出语音区间（VAD）、语音转文字（ASR）、区分说话人、根据转写生成纪要。需要准备的东西分为**模型权重、运行程序/源码、Python 依赖、测试录音与标注**四类。FFmpeg、`whisper.cpp`、`sherpa-onnx`、`llama.cpp` 是程序，不是模型权重；它们也要提前准备。TTS 是文字转语音，本 Demo 不需要 TTS 模型或专门的 TTS 程序。

| 下载顺序 | 用途 | 要准备的模型文件 | 体积约 | 当前建议 |
|---|---|---|---:|---|
| A1 | 两方案共用 VAD | Silero VAD `silero_vad.onnx` | 2.3 MB | 先下载 |
| A2 | 手机方案工程跑通 ASR | Whisper 多语 `ggml-small.bin` | 488 MB | 先下载；不要选 `small.en`；中文效果尚未获本项目验证 |
| A2b | 手机方案轻量中文 ASR 参照 | SenseVoiceSmall int8 ONNX **加** `tokens.txt`（2024 转换包） | 下载包约 163 MB；解压后 ONNX 约 228 MB | 与 A2 同轮准备，验证低资源基线；暂不预设胜负 |
| A2c | 手机方案较新中文 ASR 候选 | FireRedASR2-CTC int8 ONNX **加** `tokens.txt`（2026 转换包） | 下载包约 520 MB；解压后 ONNX 约 740 MB | 首轮选型加入一个 2026 候选；A2/A2b 已能跑通时再下，避免同时下齐所有新模型 |
| A3 | 手机方案说话人分离 | sherpa 的 pyannote segmentation ONNX **加** 3D-Speaker embedding ONNX | 解压包 7 MB + 40 MB | 两个组件都要；只下载 segmentation 不够 |
| A4 | 手机方案总结 | Qwen3-1.7B `Q4_K_M.gguf` | 1.11 GB | 先下载已量化文件；来源是 Unsloth 对 Qwen 官方模型的转换 |
| B1 | 历史 PC ASR 候选 | Qwen3-ASR-1.7B 整个仓库快照 | 权重 4.70 GB | 本期不使用，不执行下载 |
| B2 | **本期 PC 时间戳** | Qwen3-ForcedAligner-0.6B 整个仓库快照 | 权重 1.84 GB | 与 SenseVoice ASR 配套；不是第二个 ASR |
| B3 | 历史 PC 说话人配置 | pyannote `speaker-diarization-community-1` 整个仓库快照 | 权重约 33 MB | 本期不使用，不执行下载 |
| B4 | PC 方案总结 | Qwen3-4B-Instruct-2507 `Q4_K_M.gguf` | 2.50 GB | Unsloth 量化文件；原始模型来自 Qwen |
| B5 | **本期 PC 说话人模型** | NVIDIA `Nemotron-3-Diarization.q8_0.gguf` | 107 MB | 官方公开固定 revision；按 B5 命令下载和校验 |

除了 A/B 权重，还要按第 3.3–3.5 节准备以下内容；**只下载权重，后续命令仍无法运行**。

| 类别 | 现在准备什么 | 用在哪个方案 | 为什么 |
|---|---|---|---|
| 系统程序 | FFmpeg（含 `ffprobe`）、CMake；当前 Intel Mac 按第 3.3 节改用项目内 Miniforge/conda-forge；本机已有 Git、Python、`pkg-config`、ADB，执行命令再核对 | 两方案在电脑上开发；手机端另装自己的 FFmpeg | 音频探测/转码、编译 C/C++ 运行器、调试与传文件 |
| Git 源码 | `whisper.cpp`、`sherpa-onnx`、`llama.cpp` 的完整浅克隆，并保存各自提交号 | 手机方案在电脑上运行，后续移植 Android；`llama.cpp` 也用于 PC 总结 | 模型文件本身不包含推理代码；本机与手机必须各自编译适配的程序 |
| Python 运行依赖 | 等 S0 在这台 Intel Mac 上确认可运行的组合后，再按锁定清单分别准备 conda-forge 原生包与 PyPI wheel；`deps_store/wheelhouse/` 只存适合 pip 的部分 | PC 对照方案及电脑端联调 | PyTorch/torchaudio/torchcodec 不能假设都能从 PyPI 下载 Intel Mac wheel；只克隆 Git 仓库也不会带齐 Python 包 |
| 手机环境 | 确定手机后安装 Termux，并在手机上安装所需系统包 | Android 真机验证 | PC 的 macOS 可执行文件与 Python wheel 不能直接拿到 Android 运行 |
| 输入与评测数据 | 自己准备有使用授权的中、英、混说录音及必要标注 | 两方案同一批质量评测 | 没有真实录音和参考答案，无法完成联调或比较效果 |

以下体积是原始 A/B Demo 范围估算，不是本期 PC MVP 包大小：A1/A2/A2b/A3/A4 约 **1.9 GB**；加上 A2c 后，电脑端 A 组模型文件约 **2.6 GB**、A+B 约 **11.6 GB**（均不含留存的压缩包）。原先建议的电脑 **20–25 GB 仅覆盖模型及其缓存/解压余量**，新增的 Miniforge/conda-forge 工具、Python wheel、源码和编译产物还需额外预留空间，操作前请运行 `df -h .`。手机真机首轮**只复制当前要运行的 ASR 权重**及共用模型，不必把 A2/A2b/A2c 同时放上手机；建议预留至少 5 GB 供模型、音频和运行中间文件使用，手机运行环境另占空间。体积来自截至核对日的发布文件列表，均不是运行内存需求。[Hugging Face 文件下载说明](https://huggingface.co/docs/huggingface_hub/guides/download)

**本期 PC MVP 下载范围：A1、A2b、B2、B4、B5；其中已在本机存在的文件只核验，不重复下载。**B1、B3 和手机专用 A2/A2c/A3/A4 不属于本期 PC 包；本机目录保留它们并不代表产品会使用它们。Nemotron 权重下载完成也不代表现有 CLI 已具备适配器；下载与可运行性是两件事。

## 2. 业内通常怎样管理本地模型

业内常见做法是用一个模型仓库工具下载，再用本地清单固定**模型仓库、文件名、版本提交号、SHA256、许可证和使用它的流水线**；源码另锁 Git commit，程序/依赖另锁安装版本与目标平台。程序只按本地路径加载，不在处理录音时访问网络；升级模型或运行器时放进新目录，旧版本保留到回归通过。这正是 PRD 中 `models.lock.json` 和可插拔适配器要实现的内容。[Hugging Face CLI](https://huggingface.co/docs/huggingface_hub/guides/cli) 支持下载单文件/整仓、指定 `--revision`、`--local-dir` 和 `--dry-run`；同一命令重新执行会利用本地缓存与元数据，适合大文件中断后继续。运行时还可设置 `HF_HUB_OFFLINE=1`，使 Hugging Face 库不再发起 Hub 请求。[离线环境变量说明](https://huggingface.co/docs/huggingface_hub/package_reference/environment_variables)

**建议统一下载工具：`hf` 命令行。** 它能覆盖 Whisper、Qwen、pyannote 和后续多数 Hugging Face 模型；Silero 与 sherpa 的官方发布文件在 GitHub，额外用 `curl` 下载。LM Studio、Ollama 等主要方便运行 GGUF 文本模型，不能替本 Demo 统一管理 ASR、VAD、说话人 ONNX 和 gated pyannote 文件，因此不作为这套模型的唯一下载入口。中国大陆访问 Hugging Face 较慢时，Qwen 官方还提供 [ModelScope 下载命令](https://github.com/QwenLM/Qwen3-ASR)，但应保持同一配置的版本和文件哈希，不要把两个来源的文件混成一个未标记版本。

## 3. 一步一步下载：先准备目录和工具

以下命令在**当前电脑**的终端运行。先切换到项目目录；模型放入 `model_store/`，不要提交到 Git，也不要放进 `prd/`、`data/` 或最终三份会议文档的输出目录。项目已为 `model_store/` 放置 `.gitignore`，避免以后误把大权重加入版本库。

```bash
cd /Users/qiran/LLM_Proj/microlayout/timely_record_workspace/timely_record
MODEL_ROOT="$PWD/model_store"
mkdir -p "$MODEL_ROOT/shared/silero-vad" "$MODEL_ROOT/mobile/speaker" "$MODEL_ROOT/downloads"
python3 -m venv .venv-model-download
source .venv-model-download/bin/activate
python3 -m pip install --upgrade huggingface_hub
hf --help
```

如关闭终端后继续下载，先重新执行 `cd ...`、`MODEL_ROOT="$PWD/model_store"` 和 `source .venv-model-download/bin/activate`。`hf` 的安装方式与命令语法见[官方 CLI 指南](https://huggingface.co/docs/huggingface_hub/guides/cli)。大仓库可先给同一下载命令加 `--dry-run` 查看预计流量；确认后去掉该参数。**不要向 Codex 聊天、脚本、Git 或截图粘贴 Hugging Face 访问令牌。**

### 3.1 A 组：手机候选方案，也在当前电脑运行

**A1：Silero VAD。** 该 ONNX 文件来自[作者仓库](https://github.com/snakers4/silero-vad/tree/master/src/silero_vad/data)，支持本地 ONNX Runtime；这里固定了核对日的 Git 提交，避免 `master` 日后变动。下载链接：[固定版本的 `silero_vad.onnx`](https://raw.githubusercontent.com/snakers4/silero-vad/066409f3d9db45a30d21dfcbf9147826ffdd7052/src/silero_vad/data/silero_vad.onnx)。

```bash
curl --fail --location --retry 3 \
  --output "$MODEL_ROOT/shared/silero-vad/silero_vad.onnx" \
  'https://raw.githubusercontent.com/snakers4/silero-vad/066409f3d9db45a30d21dfcbf9147826ffdd7052/src/silero_vad/data/silero_vad.onnx'
```

**A2：Whisper 多语 small，作为先跑通的工程基线。** 下载链接：[官方 `whisper.cpp` 模型页](https://huggingface.co/ggerganov/whisper.cpp/tree/5359861c739e955e79d9a303bcbc70fb988958b1)；[单文件浏览器下载](https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-small.bin?download=true)。`.en` 后缀是英语专用，不符合本项目中文优先、同时服务英语用户的要求；不带 `.en` 只说明**支持多语**，不说明其中文会议效果已达标。[whisper.cpp 模型表](https://github.com/ggml-org/whisper.cpp/blob/master/models/README.md)

```bash
hf download ggerganov/whisper.cpp ggml-small.bin \
  --revision 5359861c739e955e79d9a303bcbc70fb988958b1 \
  --local-dir "$MODEL_ROOT/mobile/whisper-small"
```

**A2b：SenseVoiceSmall int8，作为第一轮轻量参照。** 这里的 `2024-07-17` 是 sherpa ONNX 转换包的标识；它不是因“2024 模型必然更好”而被选中。选择理由是文件较小、已有 sherpa 的离线 C/C++ 和 Android 路径、与 A3 说话人阶段复用同一运行器，适合建立低资源对照；**文件小不等于已证明在你的手机上更快**。[作者模型卡](https://huggingface.co/FunAudioLLM/SenseVoiceSmall)报告普通话基准上的优势，但这不是你那份中文录音的实测结论。[sherpa 官方预训练说明](https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html)提供已转换的 ONNX int8 包，包含 `model.int8.onnx`、`tokens.txt`、示例音频及许可证；同时支持普通话与英语。下载链接：[官方发布包](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2)。单次推理需控制在 30 秒内，长会由共享切块流程处理。[模型卡输入限制](https://huggingface.co/FunAudioLLM/SenseVoiceSmall)

```bash
mkdir -p "$MODEL_ROOT/mobile/asr-sensevoice"
curl --fail --location --retry 3 --continue-at - \
  --output "$MODEL_ROOT/downloads/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2" \
  'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2'
tar -tjf "$MODEL_ROOT/downloads/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2" | head
tar -xjf "$MODEL_ROOT/downloads/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2" -C "$MODEL_ROOT/mobile/asr-sensevoice"
```

解压后应有 `mobile/asr-sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/model.int8.onnx` 和同目录 `tokens.txt`。sherpa 示例输出含 token 时间戳，开发时仍须检查原始录音时间轴、时间单位和准确度；不能把示例中的时间戳直接视为会议级对齐已合格。SenseVoice 权重的[模型许可](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE)要在产品分发前复核。

**A2c：FireRedASR2-CTC int8，首轮加入的 2026 中文优先候选。** [sherpa 官方说明](https://k2-fsa.github.io/sherpa/onnx/FireRedAsr/pretrained.html)提供普通话、英语及多种中文方言的离线 ONNX 包和 Android 示例；同样复用 A3 已需的 `sherpa-onnx`，包内有 `model.int8.onnx` 和 `tokens.txt`。**这是从 FireRedASR2-AED 提取的 CTC 分支，已排除注意力解码器**；不能把[作者对完整 AED/LLM 模型的基准](https://github.com/FireRedTeam/FireRedASR2S)当作此 int8 包的准确率。CLI 示例输出 token 时间戳，但需用会议录音实测。下载链接：[官方发布包](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25.tar.bz2)。请在 A2/A2b 的基础链路跑通后，再由你手工执行：

```bash
mkdir -p "$MODEL_ROOT/mobile/asr-firered-ctc"
curl --fail --location --retry 3 --continue-at - \
  --output "$MODEL_ROOT/downloads/sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25.tar.bz2" \
  'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25.tar.bz2'
tar -tjf "$MODEL_ROOT/downloads/sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25.tar.bz2" | head
tar -xjf "$MODEL_ROOT/downloads/sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25.tar.bz2" -C "$MODEL_ROOT/mobile/asr-firered-ctc"
```

解压后检查 `mobile/asr-firered-ctc/sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25/` 下同时有 `model.int8.onnx` 和 `tokens.txt`。上游原始[模型页](https://huggingface.co/FireRedTeam/FireRedASR2-AED)标注 Apache-2.0；衍生 ONNX 包在产品分发前仍需核对实际随包许可和署名要求。Android 示例证明有端侧集成路径，**不等于本项目 Termux 单命令已经验证成功**。

**A3：说话人分离的两个模型。** [sherpa 官方文档](https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/models.html)把它拆为 **segmentation**（哪段有几个人讲话）和 **embedding**（判断不同片段是否同一人）。先下载[segmentation 压缩包](https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2)，再下载[3D-Speaker ONNX](https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx)。第二个发布 tag 名为 `speaker-recongition-models`，拼写看似错误，但这是官方链接中的实际名称，照抄即可。

```bash
curl --fail --location --retry 3 --continue-at - \
  --output "$MODEL_ROOT/downloads/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2" \
  'https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2'
tar -tjf "$MODEL_ROOT/downloads/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2" | head
tar -xjf "$MODEL_ROOT/downloads/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2" -C "$MODEL_ROOT/mobile/speaker"
curl --fail --location --retry 3 --continue-at - \
  --output "$MODEL_ROOT/mobile/speaker/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx" \
  'https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx'
```

压缩包内会有 `model.onnx`、`model.int8.onnx`、`LICENSE`。手机基线先使用体积更小的 `model.int8.onnx`；也保留原版以便检查量化影响。3D-Speaker 文件名显示其中文训练背景，**英语/混说效果必须用项目样本评测**；需要时再下载文档中的[NeMo 英语 embedding](https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/nemo_en_titanet_small.onnx)做同机 A/B。sherpa 发布页提醒各 embedding 权重的许可各异，产品分发前需单独核实。[sherpa 发布页](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models)

**A4：手机总结模型。** 为了让你少下载约 4 GB 原始权重并跳过本地转换，初版直接下载[Unsloth 的 Qwen3-1.7B `Q4_K_M` 文件](https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/tree/d7f544eead698dbd1f15126ef60b45a1e1933222)。[单文件浏览器下载](https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/d7f544eead698dbd1f15126ef60b45a1e1933222/Qwen3-1.7B-Q4_K_M.gguf?download=true)。它以[Qwen 官方 Qwen3-1.7B](https://huggingface.co/Qwen/Qwen3-1.7B)为基础，但**量化文件不是 Qwen 官方发布**；manifest 要记录 Unsloth 仓库及其哈希。

```bash
hf download unsloth/Qwen3-1.7B-GGUF Qwen3-1.7B-Q4_K_M.gguf \
  --revision d7f544eead698dbd1f15126ef60b45a1e1933222 \
  --local-dir "$MODEL_ROOT/mobile/summary-q4"
```

Qwen 官方也有[Q8 GGUF](https://huggingface.co/Qwen/Qwen3-1.7B-GGUF)，但 Q8 文件约 1.83 GB，而且从**已量化 Q8 再量化到 Q4**属于二次量化，`llama.cpp` 明确警告可能明显损失质量。[llama.cpp 量化说明](https://github.com/ggml-org/llama.cpp/blob/master/tools/quantize/README.md) 如果以后需要“全程官方来源的 Q4”，应从[官方原始 Safetensors](https://huggingface.co/Qwen/Qwen3-1.7B)先转换为高精度 GGUF，再量化；这是另一个受控配置，不与上述现成 Q4 混写。

**先跑通与最终选型是两次判断。** 现有中文 M4A 先用 A2 检查读取与 ASR；A2b 提供较小的中文参照，A2c 提供 2026 年模型的首轮比较。三者在相同规范化音频和 VAD 分段上只替换 ASR，分别记录中文 CER、专名/数字、时间戳、末尾覆盖与资源。说话人和纪要阶段接通后再让三种配置共用同一套下游，检查逐段稿、连续发言稿、纪要三份文档和最终事实；每种配置保存独立 `config_id`，并补独立中文、英语与混说样本。**只有一份中文录音时不得宣称任何一个是最终最佳模型**；最终默认值还要依据 PRD 的独立评测集和 Android 真机验证决定。

### 3.2 B 组：PC 历史下载记录与本期 B5

下面保留旧 Demo 的 B1/B3 下载记录，供历史 run 追溯，**本期不要执行**；本期 PC 模型范围按上方新决策，只需准备缺失的 B5 并核验 A1/A2b/B2/B4。Nemotron 还需新增运行器和核心适配器，不能靠凑齐权重目录直接运行。

**B3：历史配置，本期不要执行。**以下登录和下载步骤只供旧 Demo 历史 run 追溯。
**B3：pyannote Community-1。** 先在浏览器打开[模型页面](https://huggingface.co/pyannote/speaker-diarization-community-1)，登录 Hugging Face，阅读并接受页面上的访问条件。然后在自己的终端运行 `hf auth login`。当出现 `How would you like to log in?` 时，保持默认选中的 **`Log in with your browser`，直接按 Enter**；终端会显示登录网址和一次性代码，在浏览器用**刚才接受模型条件的同一账户**打开网址、输入代码并批准登录，随后回到终端等待 `Login successful`。`Paste an access token` 是另一种登录方式，当前步骤不必选，也不要把令牌发给 Codex。运行 `hf auth whoami` 应显示你的账户名。**终端登录与模型页面接受条件是两个独立步骤**：前者成功不代表后者已完成；若下载时报 401/403，先回模型页面确认条件已接受，再确认 `hf auth whoami` 显示的是同一账户。[Hugging Face CLI 登录说明](https://huggingface.co/docs/huggingface_hub/guides/cli) · [模型页面访问条件](https://huggingface.co/pyannote/speaker-diarization-community-1)

历史 B3 快照包含 segmentation、embedding、PLDA 和配置，不能只用一个 `.bin` 复现旧 run。**本期无需登录或下载 B3。**

```bash
hf auth login
hf auth whoami
hf download pyannote/speaker-diarization-community-1 \
  --revision 3533c8cf8e369892e6b79ff1bf80f7b0286a54ee \
  --local-dir "$MODEL_ROOT/desktop/pyannote-community-1"
```

**B1 历史、B2 本期：Qwen3-ASR 和时间戳对齐器。**本期只执行下方最后一条 `hf download Qwen/Qwen3-ForcedAligner-0.6B`；前两条 Qwen3-ASR 下载命令仅供历史追溯。 [Qwen 官方项目](https://github.com/QwenLM/Qwen3-ASR)说明需分别下载两个模型，并且支持传入本地目录。ASR 的两个 `.safetensors` 分片必须齐全，不能只下其中一个；对齐器也需要自己的配置、分词器等文件。下载链接：[ASR-1.7B 固定版本](https://huggingface.co/Qwen/Qwen3-ASR-1.7B/tree/7278e1e70fe206f11671096ffdd38061171dd6e5)、[ForcedAligner-0.6B 固定版本](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B/tree/c7cbfc2048c462b0d63a45797104fc9db3ad62b7)。

```bash
hf download Qwen/Qwen3-ASR-1.7B \
  --revision 7278e1e70fe206f11671096ffdd38061171dd6e5 \
  --local-dir "$MODEL_ROOT/desktop/asr-qwen3-1.7b" --dry-run
hf download Qwen/Qwen3-ASR-1.7B \
  --revision 7278e1e70fe206f11671096ffdd38061171dd6e5 \
  --local-dir "$MODEL_ROOT/desktop/asr-qwen3-1.7b"
hf download Qwen/Qwen3-ForcedAligner-0.6B \
  --revision c7cbfc2048c462b0d63a45797104fc9db3ad62b7 \
  --local-dir "$MODEL_ROOT/desktop/aligner-qwen3-0.6b"
```

**B4：PC 总结模型。** [Qwen 官方原始模型](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507)有完整 Safetensors，但截至核对日没有找到 Qwen 官方发布的同名 GGUF 仓库；为了在当前 16 GB RAM 的电脑上用 `llama.cpp` 先跑通，下载[Unsloth 的 Q4_K_M GGUF](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/tree/a06e946bb6b655725eafa393f4a9745d460374c9)。[单文件浏览器下载](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF/resolve/a06e946bb6b655725eafa393f4a9745d460374c9/Qwen3-4B-Instruct-2507-Q4_K_M.gguf?download=true)。这也是第三方量化文件，必须单独记录来源；需要严格官方来源时再下载原始权重自行转换。

```bash
hf download unsloth/Qwen3-4B-Instruct-2507-GGUF Qwen3-4B-Instruct-2507-Q4_K_M.gguf \
  --revision a06e946bb6b655725eafa393f4a9745d460374c9 \
  --local-dir "$MODEL_ROOT/desktop/summary-q4"
```

**B5：PC MVP 唯一目标的 NVIDIA Nemotron-3 说话人模型。**只下载 [NVIDIA 官方仓库](https://huggingface.co/nvidia/Nemotron-3-Diarization/tree/f667ed73aee57d40cc39428eb768b4fd87a0a29e)里的 `Nemotron-3-Diarization.q8_0.gguf`，供后续 NeMo-Speech.cpp 本地适配器试验；不一次下载同仓库的 `.nemo`、Safetensors、视频和演示文件。2026-11-09 从官方 Hub API 以 `token=False` 核对：仓库 `gated=false`、固定提交 `f667ed73aee57d40cc39428eb768b4fd87a0a29e`，文件 107,012,128 字节，LFS SHA256 为 `08456d9e22cd9a323c0364d98375f3746d6e68507ebb705cd46438c534c7a3a1`；匿名 HEAD 返回同一哈希。模型页标注 OpenMDW-1.1，产品分发仍需保留许可和通知。当前 CLI **尚无 Nemotron 适配器**：下载只为准备实验资产，不能把 `--config` 改成 Nemotron 名称就预期现有 Demo 跑通。本期全链路范围见 [PC MVP PRD](../prd/pc_local_mvp_prd_20261109.md) §4.1.3–4.1.4。

在当前 Mac 终端**同一个 shell**依次执行；`.venv-model-download` 只用于 `hf` 下载，不用于推理：

```bash
cd /Users/qiran/LLM_Proj/microlayout/timely_record_workspace/timely_record
source .venv-model-download/bin/activate
MODEL_ROOT="$PWD/model_store"
export HF_HUB_DISABLE_IMPLICIT_TOKEN=1
df -h .
hf download nvidia/Nemotron-3-Diarization Nemotron-3-Diarization.q8_0.gguf \
  --revision f667ed73aee57d40cc39428eb768b4fd87a0a29e \
  --local-dir "$MODEL_ROOT/desktop/speaker-nemotron3" --dry-run
hf download nvidia/Nemotron-3-Diarization Nemotron-3-Diarization.q8_0.gguf \
  --revision f667ed73aee57d40cc39428eb768b4fd87a0a29e \
  --local-dir "$MODEL_ROOT/desktop/speaker-nemotron3"
MODEL_FILE="$MODEL_ROOT/desktop/speaker-nemotron3/Nemotron-3-Diarization.q8_0.gguf"
printf '%s  %s\n' '08456d9e22cd9a323c0364d98375f3746d6e68507ebb705cd46438c534c7a3a1' "$MODEL_FILE" | shasum -a 256 -c -
test "$(stat -f '%z' "$MODEL_FILE")" -eq 107012128
stat -f '%z bytes' "$MODEL_FILE"
deactivate
```

校验应显示文件名后缀 `OK` 和 `107012128 bytes`；任一校验失败则不要登记为可用模型。若下载中断，在同目录重跑相同的 `hf download` 行。`HF_HUB_DISABLE_IMPLICIT_TOKEN=1` 避免把本机缓存的 Hub 登录令牌随公开模型请求发送；[HF 环境变量说明](https://huggingface.co/docs/huggingface_hub/package_reference/environment_variables)给出该行为。浏览器单文件备用链接为 [固定提交的 GGUF](https://huggingface.co/nvidia/Nemotron-3-Diarization/resolve/f667ed73aee57d40cc39428eb768b4fd87a0a29e/Nemotron-3-Diarization.q8_0.gguf?download=true)，保存到相同目标目录后仍须校验。

### 3.3 准备电脑程序与三个运行器源码

**2026-11-07 本机修订：不要再执行原手册的 `brew install ffmpeg cmake`。** 当前电脑是 Intel `x86_64`、macOS 26.5.2、Homebrew `/usr/local`；两包均返回 `no bottle available`。Homebrew 的[支持级别说明](https://docs.brew.sh/Support-Tiers)已将 Intel macOS 列为 Tier 3，并说明不再为其构建新 bottle。这不是模型问题，也不是重新登录/重复下载能修复的错误。`brew install --build-from-source` 会连同 FFmpeg 的多项依赖自行编译，当前 `brew doctor` 还提示 Command Line Tools 过旧，不作为本 Demo 的首选恢复路径。

**推荐：在项目目录隔离安装官方 Miniforge，再从 conda-forge 装预编译 FFmpeg、ffprobe 和 CMake。** [Miniforge 官方说明](https://github.com/conda-forge/miniforge)列有 macOS `x86_64` 安装包；conda-forge 的 [FFmpeg](https://anaconda.org/conda-forge/ffmpeg) 与 [CMake](https://anaconda.org/conda-forge/cmake) 都提供 `osx-64` 包。它不会替换 `.venv-model-download`，也不用改系统 Homebrew。先检查剩余磁盘空间；本机核对时约剩 35 GiB，但你执行时应以 `df -h .` 为准。下方固定 Miniforge `26.9.4-2` 安装包；浏览器可手工下载[同一个 Intel 安装包](https://github.com/conda-forge/miniforge/releases/download/26.9.4-2/Miniforge3-MacOSX-x86_64.sh)到 `deps_store/downloads/Miniforge3-MacOSX-x86_64-26.9.4-2.sh`，或运行以下可续传命令。**二选一即可：若已用浏览器下载完整文件，跳过下面的 `curl` 行，但仍执行校验。**必须先核对 SHA256，才执行下载的安装脚本；该哈希来自[官方 GitHub Release API](https://api.github.com/repos/conda-forge/miniforge/releases/tags/26.9.4-2)。

```bash
cd /Users/qiran/LLM_Proj/microlayout/timely_record_workspace/timely_record
df -h .
mkdir -p deps_store/downloads
curl --fail --location --retry 3 --continue-at - \
  --output deps_store/downloads/Miniforge3-MacOSX-x86_64-26.9.4-2.sh \
  'https://github.com/conda-forge/miniforge/releases/download/26.9.4-2/Miniforge3-MacOSX-x86_64.sh'
printf '%s  %s\n' \
  '30e82ce68875fc50b917a3a541ea0516272866584187f7ea980ce8eaf715807d' \
  'deps_store/downloads/Miniforge3-MacOSX-x86_64-26.9.4-2.sh' | shasum -a 256 -c -
```

**只有上一行校验输出 `OK`，才运行下面的安装命令：**

```bash
cd /Users/qiran/LLM_Proj/microlayout/timely_record_workspace/timely_record
bash deps_store/downloads/Miniforge3-MacOSX-x86_64-26.9.4-2.sh \
  -b -p "$PWD/deps_store/miniforge3"
"$PWD/deps_store/miniforge3/bin/mamba" create -y \
  --override-channels -c conda-forge \
  -p "$PWD/deps_store/host-tools" ffmpeg=9.0.2 cmake=4.4.5
export PATH="$PWD/deps_store/host-tools/bin:$PATH"
ffmpeg -version
ffprobe -version
cmake --version
git --version
python3 --version
pkg-config --version
adb version
"$PWD/deps_store/miniforge3/bin/mamba" list \
  -p "$PWD/deps_store/host-tools" --explicit \
  > deps_store/host-tools-explicit.txt
```

`shasum` 结果须为 `OK`；若失败，停止执行 `bash` 并检查文件是否下载完整。`mamba create` 是有网络的**一次性安装**，正式处理录音时不应联网；上面的 `export PATH` 只影响当前终端会话。若现有的 `.venv-model-download` 仍处于激活状态，先 `deactivate`，再运行构建/测试命令，避免把两套环境混在一起。保留 `host-tools-explicit.txt` 供后续复现；**手工下载模型和 Python wheel 的路径仍按原章节执行**。编译三个 C/C++ 运行器前，再通过 macOS 系统设置的软件更新升级 Command Line Tools；目前本机 `brew doctor` 提示其版本过旧。

**新终端直接使用：** 这台电脑的默认 shell 是 zsh；项目工具目录已加入你的 `~/.zshrc`（目前第 4 行）：

```bash
export PATH="/Users/qiran/LLM_Proj/microlayout/timely_record_workspace/timely_record/deps_store/host-tools/bin:$PATH"
```

**这行只需写一次，不要重复追加。** 新开一个终端，或在当前终端执行 `source ~/.zshrc`，之后直接运行 `ffmpeg -version`、`ffprobe -version`、`cmake --version`。`.bashrc`/`.bash_profile` 是 bash 的配置，不用于当前 zsh。Codex、CI 或程序启动的非交互 shell 未必读取 `~/.zshrc`，因此未来的 `setup.sh`、`run_demo.sh`、`evaluate.sh` 必须自己按项目根目录定位工具，并在预检中给出缺失路径；用户始终直接运行产品命令。项目根目录 `AGENTS.md` 也明确交代了这一点。

**VS Code 终端仍提示 `command not found` 时：** 若终端标签在修改 `~/.zshrc` 前就已打开，单纯收起再展开终端面板不会让旧 shell 重读配置。在该终端执行 `source ~/.zshrc`、`rehash`、`command -v ffprobe`；也可点终端标签的垃圾桶图标结束旧终端，再用“终端 → 新建终端”启动一个真正的新 shell。当前电脑已实测：全新交互式 zsh 在自动激活 `.venv-model-download` 后仍可找到项目内 `ffprobe`。若重建后依然失败，先在报错的终端核对 `echo $ZDOTDIR`、`echo $0` 与 `print -rl -- $path | rg host-tools`，再排查该终端是否使用了不同的 zsh 配置目录或启动参数；不要反复向 `~/.zshrc` 追加同一行。

再下载三个**确实需要源码/可执行程序**的上游仓库，放到与模型分开的 `deps_store/src/`。它们的官方入口分别是 [`whisper.cpp`](https://github.com/ggml-org/whisper.cpp)、[`sherpa-onnx`](https://github.com/k2-fsa/sherpa-onnx)、[`llama.cpp`](https://github.com/ggml-org/llama.cpp)。`--depth 1` 只取执行时的最新提交；三次克隆完成后**记录提交号，不再直接 `git pull` 覆盖**。如果某个仓库的已锁版本需要子模块，按其该版本构建说明补取子模块；仅有源码并不保证其 CMake 构建过程不会继续下载底层库。项目的 `deps_store/.gitignore` 用于防止将这些第三方源码和大包误提交到今后的项目 Git 仓库。

```bash
cd /Users/qiran/LLM_Proj/microlayout/timely_record_workspace/timely_record
mkdir -p deps_store/src deps_store/wheelhouse
git clone --depth 1 https://github.com/ggml-org/whisper.cpp.git deps_store/src/whisper.cpp
git clone --depth 1 https://github.com/k2-fsa/sherpa-onnx.git deps_store/src/sherpa-onnx
git clone --depth 1 https://github.com/ggml-org/llama.cpp.git deps_store/src/llama.cpp
```

**三个仓库若已存在，跳过上面的 `git clone`，不要重复克隆。** 随后单独运行下面的提交号记录命令；`done | tee deps_store/source-revisions.txt` 必须独占一行，不能与 `git clone` 等下一条命令拼接，否则 `tee` 会把后面的词当作文件名。

```bash
cd /Users/qiran/LLM_Proj/microlayout/timely_record_workspace/timely_record
for name in whisper.cpp sherpa-onnx llama.cpp; do
  printf '%s ' "$name"
  git -C "deps_store/src/$name" rev-parse HEAD
done | tee deps_store/source-revisions.txt
ffmpeg -version | head -1 | tee deps_store/host-tool-versions.txt
ffprobe -version | head -1 | tee -a deps_store/host-tool-versions.txt
cmake --version | head -1 | tee -a deps_store/host-tool-versions.txt
```

`whisper.cpp` 的[官方构建说明](https://github.com/ggml-org/whisper.cpp#quick-start)使用 CMake，且它的 CLI 需要经转换的 16 kHz WAV 输入；`llama.cpp` 的[官方构建说明](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md)也使用 CMake。`sherpa-onnx` 有 ONNX Runtime 等底层依赖，并提供[Android 构建说明](https://k2-fsa.github.io/sherpa/onnx/android/build-sherpa-onnx.html)。**这里先交接源码，不要求你手工编译或下载不确定版本的 ONNX Runtime；开发 S0 必须先列出 sherpa 构建时会拉取的依赖及 URL/版本，由你缓存或安装后才开始长时间编译。** 如果构建时还出现网络下载，不能把“源码已克隆”当作离线构建完成。

以下仓库**首轮无需再克隆**：FFmpeg 已作为 conda-forge 预编译工具准备；Silero VAD 只使用上面 A1 的 ONNX 权重及已选推理适配器；`ggml` 由两个 ggml-org 运行器的锁定源码/构建依赖处理。Qwen3-ASR 的[官方项目](https://github.com/QwenLM/Qwen3-ASR)建议普通使用从 PyPI 安装 `qwen-asr`，pyannote 的[官方项目](https://github.com/pyannote/pyannote-audio)建议安装 `pyannote.audio`；它们优先作为**锁定的 Python 包**准备，只有后续需要修改其源码时才另克隆仓库。微软 VibeASR.cpp、谷歌 LiteRT-LM 属于第 6 节挑战项，当前也不用下载源码。

### 3.4 PC 的 Python 大依赖：先定版本，再由你预下载

PC 方案还需要 Qwen3-ASR/ForcedAligner 的 Python 运行包、pyannote 的 Python 包及其依赖。pyannote 官方明确要求 FFmpeg（供 `torchcodec` 解码）；其底层包含 PyTorch 等较大的二进制包。[pyannote 安装说明](https://github.com/pyannote/pyannote-audio) · [Qwen3-ASR 安装说明](https://github.com/QwenLM/Qwen3-ASR) 当前电脑是 **Intel macOS + Python 3.11**，必须先检查各包对该平台/版本是否有可用 wheel；某个版本如果没有兼容 wheel，应调整并锁定可运行组合，不能把 Apple Silicon、Linux、CUDA 的 wheel 下载下来冒充本机可用。

**两个环境用途不同：** 第 3.3 节的 `deps_store/host-tools` 虽然由 conda-forge 安装，但目前只包含 `ffmpeg=9.0.2`、`cmake=4.4.5` 及其底层库；本机已核对其中**没有 Python、PyTorch、torchaudio、torchcodec、qwen-asr 或 pyannote.audio**。本节需要为 PC 模型推理另建独立的 Python 环境，不能把“FFmpeg/CMake 已安装”当成“模型推理依赖已安装”。`.venv-model-download` 则只负责 `hf` 等下载工具。

**当前状态（2026-11-07）：** 旧名 `requirements-host.lock` 是已弃用的全 pip 方案占位符，不要执行引用它的旧命令。现在采用 conda 显式清单加 PyPI 精确 wheel 清单；`.venv-model-download` 仍只负责模型下载。用户已下载 126 个 conda 包和 132 个 PyPI wheel，工程已核对全部 SHA256 并离线安装。`pip check` 通过，Intel Mac 上的 PyTorch 2.8.0、torchaudio 2.8.0、torchcodec 0.8.1、qwen-asr 0.0.6、pyannote.audio 4.0.7 都已导入。Qwen3-ASR-1.7B 权重可加载，但本机 CPU 对 11.5 秒中文语音块运行 8 分钟仍未返回文字；ForcedAligner 和 pyannote 已分别通过本地短样本推理。B1/B2/B3/B4 权重不需要重下。

**兼容性证据与候选路径：** [pyannote.audio 4.0.7 的 PyPI 元数据](https://pypi.org/pypi/pyannote.audio/4.0.7/json)要求 `torch>=2.8.0`、`torchaudio>=2.8.0`、`torchcodec>=0.7.0`；[PyPI 的 torch 2.8.0 文件列表](https://pypi.org/pypi/torch/2.8.0/json)没有 Python 3.11 的 macOS x86_64 wheel。因此原先的“全部用 pip 下载 wheel”路线对当前机器不成立。但 conda-forge 官方发布清单有对应的 [pytorch 2.8.0 osx-64/py311](https://api.anaconda.org/release/conda-forge/pytorch/2.8.0)、[torchaudio 2.8.0 osx-64/py311](https://api.anaconda.org/release/conda-forge/torchaudio/2.8.0) 和 [torchcodec 0.7.0 osx-64/py311](https://api.anaconda.org/release/conda-forge/torchcodec/0.7.0) 包，值得优先做独立的 conda CPU 环境验证。**单个包存在不证明它们能共同解析、安装或在本机运行**；本轮尝试的 `mamba --dry-run` 在获取 conda 元数据分片时未完成，尚无成功的求解/加载证据。

**2026-11-07 S0 求解与安装：** `torchcodec=0.7.0` 与 `pytorch=2.8.0` 不能共同安装；前者的 osx-64/py311 构建要求 PyTorch `<2.8`。改为 `torchcodec=0.8.1` 后，`python=3.11 + pytorch=2.8.0 + torchaudio=2.8.0 + torchcodec=0.8.1` 已求解、下载、离线安装并导入。完整 126 个 conda 包的 URL、构建号、字节数、SHA256 与 MD5 见[候选包清单](../config/desktop-conda-osx64-py311-candidate.json)；压缩包约 327 MiB。[精确安装列表](../config/desktop-conda-osx64-py311-candidate-explicit.txt) 可供新机器复现；模型推理仍待下面的 PyPI 依赖与短音频验证。

新机器复现时，在项目根目录执行以下**下载专用**命令；本机已完成，可跳过：

```bash
"$PWD/deps_store/miniforge3/bin/mamba" create --download-only \
  -p "$PWD/deps_store/desktop-python" \
  -f "$PWD/config/desktop-conda-osx64-py311-candidate-explicit.txt"
```

该命令约下载 327 MiB，网络中断可重跑。校验通过后，工程可执行 `mamba create -y --offline -p "$PWD/deps_store/desktop-python" -f "$PWD/config/desktop-conda-osx64-py311-candidate-explicit.txt"`。**本机已完成这一步，但 `desktop-qwen-v1` 尚未就绪。** 当前可运行的电脑诊断配置是 `desktop-cpu-v1` 或 `desktop-sensevoice-qwen4-v1`，它们不冒充原 PC 模型组合。

下载完成后，在项目根目录运行 `python3 scripts/verify_desktop_conda_cache.py`。显示 `verified=126/126 missing=0 invalid=0` 才能进入离线安装；缺包时重跑上述 `--download-only` 命令，哈希错误时重新取得该包。校验脚本只读本地 Miniforge 缓存，不联网。

**PyPI wheel 下载与安装（本机已完成，新机器复现时执行）。** `requirements-desktop.in` 指定 `qwen-asr==0.0.6` 与 `pyannote.audio==4.0.7`；[PyPI 解析锁](../config/pylock.desktop.toml)、[conda 基础包库存](../config/desktop-base-pip-provided.json)和[精确 wheel 清单](../config/desktop-pypi-wheel-manifest.json)固定 Intel macOS / Python 3.11 所需的 **132 个 wheel，合计约 258 MiB**。每个条目均有精确 URL、大小和 SHA256。PyTorch/torchaudio/torchcodec 已由 conda 提供，不从 PyPI 重下。在项目根目录执行：

```bash
deps_store/desktop-python/bin/python scripts/download_desktop_wheels.py
```

下载结束需出现 `verified=132/132`。命令可中断后重跑，会复用已校验文件并尝试续传 `.part` 文件。仅检查、不访问网络时执行 `deps_store/desktop-python/bin/python scripts/download_desktop_wheels.py --verify-only`。文件落在 `deps_store/wheelhouse/desktop-py311/`。工程随后执行 `./scripts/install_desktop_python.sh`：先核对全部 SHA256，再以 `--no-index` 离线安装，运行 `pip check` 和包导入。本机首次安装时，pip 升级 NumPy 后留下 conda 原有的 2.4.6 元数据；工程已把旧元数据移到 `deps_store/desktop-python/stale-metadata/`，并在安装脚本加入自动清理此类**有新版本可替代**的重复元数据步骤。当前依赖与导入已通过，但 Qwen3-ASR-1.7B 在本机 CPU 的短语音块上超过 8 分钟上限；原 PC 配置暂不启用。当前有独立命名的 SenseVoice + ForcedAligner + pyannote + Qwen4 CPU 回退配置供联调，不能把其结果冒充 `desktop-qwen-v1`。

### 3.5 Android 真机与测试数据：现在能准备多少

手机尚未确定时，先别下载 Android Studio、NDK、Gradle 或针对某个 ABI 的预编译包。P0 先走 Termux 命令行路线。确定手机后，从[Termux 官方说明](https://github.com/termux/termux-app#installation)选择 [F-Droid](https://f-droid.org/packages/com.termux/) 或[项目 GitHub Releases](https://github.com/termux/termux-app/releases) 中的一个来源安装；不要混装两个来源签名不同的 Termux/插件。然后**在手机的 Termux 中**运行以下一次性准备命令，确认架构为 `aarch64`（若不是，先停下检查方案）：

```bash
uname -m
pkg update
pkg install python git clang cmake make pkg-config ffmpeg libandroid-spawn
termux-setup-storage
ffmpeg -version
```

Termux 提供包管理器、Python、Clang 与 CMake；`llama.cpp` 的[官方 Termux 路径](https://github.com/ggml-org/llama.cpp/blob/master/docs/android.md#termux)也列出 `git cmake libandroid-spawn`。手机可在联网时自行克隆同一锁定提交，或把电脑的 `deps_store/src/` 中三个仓库完整复制到手机私有目录后编译；**不要复制电脑已经编译好的 macOS 可执行文件或 macOS Python wheel**。`sherpa-onnx` 发布的 Android 库主要供 JNI/Android 示例使用，是否可直接满足本 Demo 的 Termux 命令行 C API 需在 S0 编译/调用验证；若不满足，再依据[官方 Android 构建文档](https://k2-fsa.github.io/sherpa/onnx/android/build-sherpa-onnx.html)选择 NDK/交叉编译方案并另行缓存相应大文件。手机尚未到手时可先在电脑完成 `mobile+host` 质量评测，但不能据此宣称 Android 已运行通过。

当前项目已有一份 `data/test/*.m4a`；PRD 的 S0 还需要由你准备至少 3 段**获授权**的中文、英文、中英混说小样本（其中至少一段有两人），供真实联调。S3 的最终比较要另准备至少 24 份独立会议录音及人工转写、说话人、关键事实参考标注，见[PRD 评测集要求](../prd/offline_recording_to_minutes_prd_and_technical_selection.md)。录音/标注属于测试数据，需独立记录授权与版本；仅下载模型和程序不会自动生成这些参考答案。

## 4. 下载完怎样判断“可以交给 Codex”

先确认目录里有预期文件。`hf download` 的 `--local-dir` 还会留下隐藏的 `.cache/huggingface/` 下载元数据；**暂时保留它**，以后重跑相同命令可避免无谓重复下载。[HF 本地目录说明](https://huggingface.co/docs/huggingface_hub/guides/download)

```text
model_store/
├── shared/silero-vad/silero_vad.onnx
├── mobile/whisper-small/ggml-small.bin
├── mobile/asr-sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/model.int8.onnx
├── mobile/asr-sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/tokens.txt
├── mobile/asr-firered-ctc/sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25/model.int8.onnx  # A2c：首轮比较时再准备
├── mobile/asr-firered-ctc/sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25/tokens.txt      # A2c：首轮比较时再准备
├── mobile/speaker/sherpa-onnx-pyannote-segmentation-3-0/model.int8.onnx
├── mobile/speaker/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx
├── mobile/summary-q4/Qwen3-1.7B-Q4_K_M.gguf
├── desktop/asr-qwen3-1.7b/model-00001-of-00002.safetensors
├── desktop/asr-qwen3-1.7b/model-00002-of-00002.safetensors
├── desktop/aligner-qwen3-0.6b/model.safetensors
├── desktop/pyannote-community-1/config.yaml
└── desktop/summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf
```

在项目目录运行以下**只读检查**；`shasum` 会读完整文件，可能持续几分钟，结果必须与表中 SHA256 完全一致。表中数值来自各 Hugging Face 仓库在本手册指定提交的文件元数据，不是模型表现分数。

| 文件 | 预期 SHA256 |
|---|---|
| `mobile/whisper-small/ggml-small.bin` | `1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b` |
| `mobile/summary-q4/Qwen3-1.7B-Q4_K_M.gguf` | `b139949c5bd74937ad8ed8c8cf3d9ffb1e99c866c823204dc42c0d91fa181897` |
| `desktop/asr-qwen3-1.7b/model-00001-of-00002.safetensors` | `a4cd1f1a04d90b757dc7f7dd26254e69a013b19e80efe590a83c6a3bde8608d6` |
| `desktop/asr-qwen3-1.7b/model-00002-of-00002.safetensors` | `6e0b9d9e09e2e0238e7ef3cc8a484ab387e91b90f1900bedf88bc92d7929ccfc` |
| `desktop/aligner-qwen3-0.6b/model.safetensors` | `47831d0e82f96b20e9034dba01a075ee06436654719f6a68289e49f1b65ce0e7` |
| `desktop/summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf` | `3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597` |
| `desktop/speaker-nemotron3/Nemotron-3-Diarization.q8_0.gguf` | `08456d9e22cd9a323c0364d98375f3746d6e68507ebb705cd46438c534c7a3a1`（B5 下载后） |

```bash
MODEL_ROOT="$PWD/model_store"
shasum -a 256 "$MODEL_ROOT/mobile/whisper-small/ggml-small.bin"
shasum -a 256 "$MODEL_ROOT/mobile/asr-sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/model.int8.onnx"
shasum -a 256 "$MODEL_ROOT/mobile/summary-q4/Qwen3-1.7B-Q4_K_M.gguf"
shasum -a 256 "$MODEL_ROOT/desktop/asr-qwen3-1.7b/model-00001-of-00002.safetensors"
shasum -a 256 "$MODEL_ROOT/desktop/asr-qwen3-1.7b/model-00002-of-00002.safetensors"
shasum -a 256 "$MODEL_ROOT/desktop/aligner-qwen3-0.6b/model.safetensors"
shasum -a 256 "$MODEL_ROOT/desktop/summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
du -sh "$MODEL_ROOT/mobile" "$MODEL_ROOT/desktop"
```

下载 A2c 后，另运行下面这行校验；尚未下载时跳过：

```bash
shasum -a 256 "$MODEL_ROOT/mobile/asr-firered-ctc/sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25/model.int8.onnx"
```

Silero、SenseVoice、FireRed 和 sherpa 的 GitHub 文件也运行 `shasum -a 256 <文件路径>`，保存输出供后续锁定；下载了哪份压缩包，就先通过 `tar -tjf` 验证能正常读取。两个 ASR ONNX 包都须确认权重与 `tokens.txt` 同时存在。**文件存在、大小接近和哈希正确只证明下载完整；还需要代码运行时验证格式、运行器兼容性和中英说话人效果。** pyannote 权重仓库是 gated，保留接受条件的账户记录；各衍生 ONNX 权重许可在产品分发前再逐项复核。

程序/源码另做一次只读检查：新开一个交互式 zsh 后，直接运行 `ffmpeg -version`、`ffprobe -version`、`cmake --version` 应成功；`deps_store/src/` 下三仓库各能用 `git -C <路径> rev-parse HEAD` 打印 40 位提交号。第 3.3 节的命令会将提交号、宿主工具版本和 conda 包列表分别存入 `deps_store/source-revisions.txt`、`deps_store/host-tool-versions.txt`、`deps_store/host-tools-explicit.txt`；S0 交付 conda/PyPI 双清单并由你手工下载后，再检查缓存、wheelhouse 和第 3.4 节的离线安装结果。**A1/A2/A2b/A3/A4 + 电脑程序/源码**即可开始手机候选方案的电脑端开发；**A2c** 在同机首轮模型比较前另准备；**PC 对照方案**还须先通过第 3.4 节的兼容性关口；**Android 真机可运行**还须手机端编译与小样本实测。这是不同的交接状态。

## 5. 手机模型如何从电脑拷过去

先在电脑下载和校验首轮需要的 A 组。手机准备好 Android Termux 并完成共享存储授权后，用 USB 文件传输或手机文件管理器把电脑的 `model_store/shared/`、`model_store/mobile/speaker/`、`model_store/mobile/summary-q4/` 及**当前要测试的一个** ASR 目录复制到手机 `Documents/offline-minutes-models/` 下。先测 Whisper 就复制 `mobile/whisper-small/`；换测 SenseVoice 或 FireRed 时再复制对应 `mobile/asr-sensevoice/` 或 `mobile/asr-firered-ctc/`。不要复制 B 组、`.venv-model-download` 或电脑端运行器；也不必在手机同时保存三个 ASR。Termux 中对应路径示例：

```text
$HOME/storage/shared/Documents/offline-minutes-models/mobile/whisper-small/ggml-small.bin
$HOME/storage/shared/Documents/offline-minutes-models/mobile/summary-q4/Qwen3-1.7B-Q4_K_M.gguf
$HOME/storage/shared/Documents/offline-minutes-models/shared/silero-vad/silero_vad.onnx
```

复制后在 Termux 中对**当前选择的 ASR 权重**和 Qwen Q4 文件运行 `sha256sum <路径>`，与电脑端记录核对；Whisper/Qwen 可直接与第 4 节的预期哈希表核对。Termux 的共享存储权限应在一次性准备阶段处理，正式 `run_demo.sh` 不应弹出授权或联网下载。手机的 `model_store` 路径需要在计划实现的模型注册清单中明确填写；**复制文件本身不会自动让现有 PRD 中尚未实现的命令可运行**。[llama.cpp Android/Termux 说明](https://github.com/ggml-org/llama.cpp/blob/master/docs/android.md)

## 6. 效果不够时再下载的候选：不要现在一次下齐

| 触发条件 | 后续候选与最新已核对入口 | 注意 |
|---|---|---|
| 当前 Mac 跑不动 Qwen3-ASR-1.7B | [Qwen3-ASR-0.6B](https://huggingface.co/Qwen/Qwen3-ASR-0.6B/tree/5eb144179a02acc5e5ba31e748d22b0cf3e303b0)，权重约 1.88 GB；或[Whisper 多语 medium](https://huggingface.co/ggerganov/whisper.cpp/tree/5359861c739e955e79d9a303bcbc70fb988958b1)，文件 `ggml-medium.bin` 约 1.53 GB | 建立 `desktop-cpu-v1` 等新配置；不能把它的成绩当作 1.7B 成绩 |
| 首轮 A2c 仍有中文方言、噪声或混说短板，想测另一款 2026 端侧 ASR | [sherpa 的 Qwen3-ASR-0.6B int8 ONNX 下载说明](https://k2-fsa.github.io/sherpa/onnx/qwen3-asr/pretrained.html)；[约 879 MB 下载包](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25.tar.bz2)，解压后约 940 MB，含三份 ONNX 和 tokenizer | sherpa [列出 Android 支持](https://k2-fsa.github.io/sherpa/onnx/qwen3-asr/index.html)，但本项目 Termux 命令、内存和时间戳仍须验证；这是 ONNX 转换包，不是 B1 的 1.7B Python 模型 |
| 需要比较 2025 年中英/方言 ASR 的另一条路线 | [sherpa 的 Fun-ASR-Nano-2512 int8 说明](https://k2-fsa.github.io/sherpa/onnx/funasr-nano/pretrained.html)，解压后约 948 MB，支持中文、英文、日文 | 已有 Android 示例，但包体接近 1 GB；先用首轮错误归因决定是否值得额外下载，不把“较新”当作必胜理由 |
| 想测试微软低比特 CPU 方案 | [VibeVoice-ASR-BitNet](https://huggingface.co/microsoft/VibeVoice-ASR-BitNet/tree/66e78021ab8f5f06133d1ab421ba4d348bda97c9)：只取 `vibeasr-vae-encoder-i8_s.gguf` 和 `vibeasr-lm-i2_s-embed-q6_k.gguf`，合计约 1.70 GB | 两文件缺一不可；按[微软运行器文档](https://github.com/microsoft/VibeASR.cpp)测试，不要整仓下载约 11 GB Safetensors |
| 有更强的电脑再挑战长会联合模型 | [微软 VibeVoice-ASR 原始仓库](https://huggingface.co/microsoft/VibeVoice-ASR/tree/d0c9efdb8d614685062c04425d91e01b6f37d944) | 八个权重分片合计约 17.3 GB；当前 16 GB RAM 的 Intel Mac 不作为首批下载/运行目标 |
| 明确了目标 Android 机型，想比较谷歌端侧方案 | [Google/LiteRT 的 Gemma 4 E2B 模型页](https://huggingface.co/litert-community/gemma-4-E2B-it-litert-lm/tree/3d48132a00cf76de57d926de30f5c5c5ed9b8c0d)，先选与设备匹配的**单个** `.litertlm` 文件；[官方部署说明](https://developers.google.com/edge/litert-lm/models/gemma-4) | 通用包约 2.58 GB，不是“只下载 1.1 GB”；不同 GPU/NPU 包不能全下，也不能直接当 `llama.cpp` GGUF 使用 |

SenseVoice 与 FireRedASR2-CTC 已作为首轮 ASR 候选列在 A2b/A2c；表中其余挑战项属于 PRD 的 S5 或失败回退，**不是 A+B 基线的前置条件**。如果首轮三个 ASR 都达不到中文目标，先按中文错误类型（专名、方言、远场、重叠）定位瓶颈，再从表中选一个有针对性的新增候选；不要直接根据作者公布的完整模型基准换用衍生 int8 包。模型列表会变化；准备新增候选时先打开模型页面看当日文件名、许可和最新版提交，再增加一个独立 `config_id`，避免把新文件覆盖到基线目录。

## 7. 下载常见问题与交接清单

- **下载中断：** 在同一目录重跑相同 `hf download` 或带 `--continue-at -` 的 `curl` 命令；下载后重新核对 SHA256。不要手工把两个分片改名拼成一个文件。[HF 本地目录缓存](https://huggingface.co/docs/huggingface_hub/guides/download)
- **pyannote 报 `Access denied ... requires approval` 或 401/403：** 先运行 `hf auth whoami`，记下终端账户名；在浏览器用**同一账户**打开 [Community-1 模型页面](https://huggingface.co/pyannote/speaker-diarization-community-1)，完成页面上的 `Agree`/`Request access` 并确认已可查看文件。Hugging Face 的[受限模型说明](https://huggingface.co/docs/hub/models-gated)指出，请求必须在浏览器提交；有些仓库会自动批准，有些需要模型方人工批准。若页面显示 `Pending`，等批准后再重跑**原来的同一条** `hf download` 命令；若显示拒绝，不能靠换参数绕过。终端登录成功不代表模型访问已获准；如果浏览器账号与 `hf auth whoami` 不同，先在终端登录正确账号。失败后目录里只有 `README.md`/`.cache` 不算下载完成；`Still waiting to acquire lock` 是并发写入缓存的提示，单独出现时不代表权限错误，**不要因这条提示删除锁文件或整个目录**。不要把访问令牌写进命令、PRD 或聊天。
- **Hugging Face 很慢：** 先用 `--dry-run` 看还缺多少，重跑原命令；Qwen ASR 可参考[官方 ModelScope 备用路径](https://github.com/QwenLM/Qwen3-ASR)，其余模型保留各自的官方发布源。切换来源时先比对文件哈希并记录。
- **已有文件但程序仍联网：** 这是实现问题：适配器应只接受本地路径，预检完整性，运行时设置离线环境并禁止静默回退远程模型。不能以“模型已下载”推断程序必定离线。[HF 离线模式说明](https://huggingface.co/docs/huggingface_hub/package_reference/environment_variables)
- **不小心下载了整个量化仓库：** GGUF 仓库可能有很多量化档，指定上表中的**单个文件名**；`hf download <仓库>` 不带文件名只用于 Qwen ASR、对齐器和 pyannote 这类确实需要整仓配置的模型。
- **现有中文录音上有一个模型看起来更好：** 先保存原始输出及人工参考，不据此确定最终默认。至少补独立中文、英文、混说开发样本完成第一轮 A/B；最终还要在未参与调参的评测集与 Android 真机验证。
- **源码已下但编译仍联网：** 运行器的 CMake/Python 依赖没有随 Git 浅克隆自动到齐。先记录缺失包名、URL、版本及目标架构，由你手工下载/安装，再做离线编译检查；不要让正式 `run_demo.sh` 临时取包。
- **PC 依赖找不到 Intel Mac wheel，或 `requirements-host.lock` 不存在：** 不升级 pip 或临时编造锁文件；按第 3.4 节等待 S0 给出 conda 原生包与剩余 PyPI wheel 的已解析清单。已下载的 B 组模型留在原处，无需重下；不能把降级后的 pyannote 是否支持 Community-1 当作既定事实。

下载完成后，请给后续开发任务提供：① `model_store/`、`deps_store/src/`、`deps_store/wheelhouse/` 的绝对路径；② A/B 哪些组已下齐及权重哈希是否匹配；③ 三个 Git 仓库的提交号、FFmpeg/CMake 版本和 Python 版本；④ PC 依赖兼容性/离线解析结果或完整报错；⑤ pyannote 页面条件是否已由你接受；⑥ 已准备的录音/标注情况；⑦ 手机型号、架构与可用 RAM/存储（若已确定）。**无需提供账户令牌。** Codex 接下来应先扫描本地资产，锁定 `models.lock.json`、源码/依赖版本，做预检和小样本试运行，再开始全量联调；模型或运行依赖缺失时给出准确清单，不在正式运行命令里自动下载。未来实现后的 setup 会从现成目录注册权重，例如 `./setup.sh --target host --pipelines mobile,desktop --models-dir ./model_store`；当前仓库**尚未实现** `setup.sh` 或 `run_demo.sh`，所以现在不要执行这个示意命令。本手册提供的是“把资产准备好并交给开发”的步骤，不代表 Demo 已经运行通过。
