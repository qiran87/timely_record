# VibeVoice 1.5B 流式候选：效果不达标，暂不上线

**决定（2026-11-22）：用户确认文字效果、响应时间和所需机器配置均不达标，VibeVoice-ASR-Streaming-1.5B 暂不上线。**保留以下独立源码实验入口及私有结果用于追溯，不将 VibeVoice 或其选择性／ST2 人物投影接入当前默认实时任务、应用或安装包。源码基线继续使用 SenseVoice＋Nemotron＋ST1／ST2＋L30 前景复核；现有内测 DMG 仍为 B2，见[策略优化清单](strategy_optimization_register.md)。模型源码固定为 Microsoft VibeVoice `16fb2cb1217c9934a886e1948ffb06120caa2df5`；本地检查点的 Hugging Face 缓存修订为 `4262d23d8a539a6530cf64fbd0b1751ef9a30853`。固定信息见 [`config/vibevoice-candidate.v1.json`](../config/vibevoice-candidate.v1.json)。实验用独立的 `deps_store/vibevoice-candidate-python`，继承已锁定的桌面 Python，另装了配置列出的四个小包；它不是发行运行时。

在另一台具备 NVIDIA GPU 的机器上，使用匹配该机器的候选 Python，并显式加 `--device cuda`。源码模式可用 `--ffmpeg-bin` 与 `--ffprobe-bin` 指定同一目录下的本地工具；所有依赖须在运行前准备好，正式推理期间保持离线。GPU 环境、精度、三稿质量和延迟尚未验证。

历史实验用 `--quantization dynamic_int8` 对线性层做 CPU 动态 INT8，不改变原生前瞻几何或会话状态，但会改变数值和识别结果；输出 `run.json` 记录该条件。该路径虽完成 217 秒三稿配对，质量和实时节拍均未通过，不能作为正式降配方案，参见策略清单 L34。

本地检查点的 2,814,116,321 个权重参数实际均以 BF16 存储。候选入口可显式用 `--device cpu --cpu-dtype bfloat16 --quantization none` 保持该存储精度推理，并把 `compute_dtype` 写入 `run.json`；默认 CPU 仍是与微软文件示例一致的 FP32。BF16 不等于 FP32，但也没有 INT8 量化。16 GiB Intel Mac 的 FP32 首块长探针已经成功返回：首块解码 754.293 秒，系统态时间和换页代价很高；同种子 BF16 首块 44.666 秒且文字逐字相同。完整诊断见工作区 `private_planning/experiments/vibevoice_fp32_diagnosis_20261122/`。

微软的声学编码器即使在文字解码 `temperature=0` 时也会采样随机潜变量。候选入口现默认使用 `--seed 0` 并在 `run.json` 记录种子，便于后续同条件复跑；此前 `full_int8_native` 和短探针没有固定种子，不能把两次首块差异归因于送帧长度或 token 上限。

## 三种同源结果

1. `native/meeting_transcript.md`：微软原生 KV 会话，24 kHz PCM 每次前进 70,400 个样本，右侧前瞻 12,800 个样本。只按模型负责的 `[0~2.93s]` 这类块范围显示；没有字词声学时间，也不额外复核每块。
2. `selective_review/meeting_transcript.md`：原生块基础上，仅对人物变化、同块多人、声学重叠、明显人物冲突或可能重复边界等疑难块取 16 kHz 原音做字词对齐和 Nemotron 归属；默认每分钟最多 3 块，分别给短接话、声学重叠和其他疑点留一个预算位。对齐失败保留原生块，人物无法确认则写“说话人待核对”。原始文字不自动改写。
3. `st2/meeting_transcript.md`：同一原始块逐块做 Qwen3 ForcedAligner 0.6B 对齐和 Nemotron 字词归属；只有出现重叠字词才在每分钟 3 窗预算内调用 pyannote 前景复核。原始文字不自动改写，对齐失败保留块级原生输出。该实验投影不等于当前 SenseVoice 正式链路的全部 ST2 文本修订功能。

`chunks.jsonl` 保存每块原始文本、解析人物、输入与目标样本范围和解码耗时；`review_selective.json`、`review_st2.json` 分别记录疑难原因、预算、对齐弃权、耗时与前景复核数量。三份稿从同一批原始块产生。选择性和 ST2 目前是**离线配对投影**，不是已验证的麦克风近线发表延迟；全会话人物映射也使用完整录音证据。因此不得把其离线总耗时宣称为真实首包或 P95 延迟。要进入产品还须把声学复核调度移到有界近期缓冲，验证真实 UI、HTTP 边界、日志与任务恢复。

`alignment_selective.jsonl` 与 `alignment_st2.jsonl` 还在私有结果目录保留逐字词声学时间及归属证据；展示稿会把相邻同人物字词合并成易读行。

## 运行

从 `timely_record/` 根目录执行，输出必须指向 `../private_planning/` 下的新目录，避免把真实录音和文本放进可能公开的仓库：

```bash
deps_store/vibevoice-candidate-python/bin/python src/vibevoice_candidate.py \
  --source ../VibeVoice \
  --model model_store/candidates/vibevoice-asr-streaming-1.5b \
  --audio data/test/20240430_095504.m4a \
  --output ../private_planning/experiments/vibevoice_l33_20261122/full_native
```

原生运行完成且 `run.json`、`chunks.jsonl` 均齐全之后，分别执行下面的命令两次，第一次 `--mode selective`，第二次 `--mode st2`。这样选择性链路只会对预算内疑难块调用强制对齐：

```bash
deps_store/desktop-python/bin/python src/vibevoice_candidate_review.py \
  --mode selective \
  --run ../private_planning/experiments/vibevoice_l33_20261122/full_native \
  --audio data/test/20240430_095504.m4a \
  --nemo-library deps_store/build/nemo-speech-release/extracted/nemo-speech-0.3.0-macos-x86_64-cpu/lib/libnemo_speech_asr_c.1.dylib \
  --nemo-model model_store/desktop/speaker-nemotron3/Nemotron-3-Diarization.q8_0.gguf \
  --desktop-python deps_store/desktop-python/bin/python \
  --aligner-model model_store/desktop/aligner-qwen3-0.6b \
  --foreground-model model_store/desktop/pyannote-community-1
```

第二次把 `--mode selective` 改为 `--mode st2`；ST2 会给所有有文本的块尝试字词对齐，但 pyannote 前景复核仍只用于有重叠证据的预算内窗口。

流式输入实验使用 `--pcm-stdin` 代替 `--audio`。标准输入是连续帧：每帧先写 4 字节小端无符号字节数，再写对应的 24 kHz、单声道、小端 float32 PCM；长度必须为 4 的倍数且不超过一秒。**明确结束**写长度 0；意外 EOF 不补零、不生成成功稿。正常块按 `vibevoice.chunk.v1` JSONL 立即写到标准输出和私有目录。暂停／续录是否另开会话由调用方显式决定；本实验入口不冒充应用任务协议。

## 本机实测边界（2026-11-22）

Intel Mac 16 GiB 的候选环境能够导入源码并在约 22–23 秒内加载三个检查点分片。FP32 的 8 秒／256 token 探针运行超过 3 分钟仍无第一块，系统交换区使用约 18 GiB；4 秒／32 token 补充探针也未能在约 3 分钟内产出首块，两次均人工中断。后续长探针已证明 FP32 可运行，见下一段。CPU 动态 INT8 的 4 秒／64 token 探针产出 2 块真实文字且未触顶，加载加量化 106.978 秒，两个块解码共 11.441 秒。该条件进一步完成了 217 秒原音的 74 块原生稿：加载量化 104.585 秒，解码 551.784 秒，块解码 P50/P95 为 7.156／11.061 秒，token 触顶 0。**当前机器未达到实时 5–6 秒目标，INT8 也不是 FP32 数值结果**。三份 INT8 配对稿和选中块、归属变化、冷态耗时见工作区 `private_planning/experiments/vibevoice_l33_20261122/COMPARISON.md`；开头有明显英文幻觉，误归人率和真实麦克风 P95 无独立真值可评分。用户已决定不为 VibeVoice 启用 ST2，也不采纳该候选。

后续长探针已纠正“FP32 无法运行”的早期印象：相同首块在 CPU FP32 下完成，种子 0 单块解码 754.293 秒；原始 BF16 权重精度下 44.666 秒，二者该种子的首块文字逐字一致。种子 1 的 FP32 首块为“哎，其实”，BF16 则为“哎，这个也够不着”，故 BF16 不能充当 FP32 逐字替身。进一步私人诊断把原始 BF16 权重保存在内存中，仅在各层计算时暂时转 FP32；两个不同种子的首块输出分别与常驻 FP32 权重逐字相同，耗时降至 44.488／23.544 秒，表明常驻 FP32 权重引起的内存换页是此前异常慢的主要原因。这条按层 FP32 路径仍为实验代码，未并入候选 CLI。完整 FP32 模型搬到本机默认 AMD MPS 设备实测显存不足。BF16 种子 0 在第 3 块出现重复幻觉并触及 128 token 上限；微软官方 `streaming_generate` 对同一条件输出的前三块与本候选逐字一致，说明这一处不是适配器状态推进造成的。按层 FP32 的种子 0、1 也分别在第 3、2 块触顶；种子 2 已完成 217 秒整场 74 块，推理累计 2,739.193 秒，原生稿与 Gemini 候选归一化文字的编辑距离为 440／1,146＝38.39%，仍有人工标注可定位的明显错听。它说明 INT8 不是这些错听的唯一原因，但种子 2 是事后探索性选取，不能与种子 1 的 BF16／INT8 稿做严格精度因果比较。复核细节和全长 BF16／INT8 同种子对照记录在工作区 `private_planning/experiments/vibevoice_fp32_diagnosis_20261122/DIAGNOSIS.md`。

时间策略：原生和未复核块保留粗块窗口；只有可靠声学字词对齐通过时才在选择性／ST2 稿显示字词时间。按字数比例拆分块内换人时刻不能给 ST2 当证据。
