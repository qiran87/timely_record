# 录音转写与会议纪要 Demo

本项目实现命令行离线流水线。输入本地录音，新 run 的输出目录中固定生成 `meeting_transcript.md`（逐段稿）、`meeting_readable_transcript.md`（带时间和说话人的连续发言稿）和 `meeting_minutes.md`（纪要）；内部阶段 JSON、运行日志与资源指标放在 `runs/`。Markdown 和 run 产物默认不提交到 Git。

实时与文件链路的策略实验、质量／耗时证据、采纳结论及安装包状态统一记录在[策略优化清单](docs/strategy_optimization_register.md)。需要从录音到三份文档理解当前实时默认链路，可读[实时策略执行指南（小白版）](docs/live_strategy_execution_guide.md)。

## 当前电脑上运行

在项目根目录：

```bash
./setup.sh
./run_demo.sh --pipeline mobile --config mobile-v1 \
  --input ./path/to/your-recording.m4a \
  --output-dir ./outputs/my-mobile-run
```

`--output-dir` 必填，且目标目录必须尚不存在。输出路径可为绝对路径或相对于当前工作目录的路径；CLI 成功后分别以 `transcript=`、`readable_transcript=`、`minutes=` 打印三份文档与内部 run 目录的绝对路径。连续发言稿从同一份 `transcript.json` 确定性派生，只合并时间相邻且明确属于同一人的片段；每块保留绝对起止时间、匿名说话人和到逐段稿的来源链接。未知归属或重叠讲话独立显示，纪要仍直接读取逐段 JSON。旧 run 的两文件输出保持原样，可用 `--resume` 只读校验。电脑诊断对照可用 `--pipeline desktop --config desktop-cpu-v1`（Whisper + Sherpa + Qwen3-4B）、`desktop-sensevoice-qwen4-v1`（SenseVoice + Sherpa + Qwen3-4B）或 `desktop-sensevoice-aligned-pyannote-qwen4-v1`（SenseVoice + Qwen 强制对齐 + pyannote + Qwen3-4B）。这些都是**独立命名的 CPU 回退/诊断配置**，不能作为原选 Qwen3-ASR 方案的结果。原选 `desktop-qwen-v1` 虽能加载权重，但在这台 Intel Mac 上对约 11.5 秒中文语音块运行 8 分钟仍未返回文字，当前保持禁用。

归档实时任务的 `live_task.finalize.request.v2` 也只由核心原子提交三份 Markdown，并只在 `run_manifest.json.output_hashes` 中签核这三份文稿。产品应用可以在核心提交成功后，把自己独立核验的 `meeting_recording.wav` 和 `audio_archive.v1.json` 放进同一 `output_dir`；它们仍由应用拥有和验证，不属于核心的音频输出契约。相同 `final_run_id`/`command_id` 的只读重试不得删除这些后来加入的文件；若尚无已提交的 `run_manifest.json`，核心仍可清理未完成的输出目录，因此应用不得提前放入录音。独立 CLI 的原始输出仍只有三份 Markdown。

PC 回退配置的运行命令示例：

```bash
./run_demo.sh --pipeline desktop \
  --config desktop-sensevoice-aligned-pyannote-qwen4-v1 \
  --input ./path/to/your-recording.m4a \
  --output-dir ./outputs/my-desktop-run
```

### 217 秒原音：文件链路与实时链路复跑（内部工作区）

以下命令均从 `timely_record/` 目录执行，输入同一份 `data/test/20240430_095504.m4a`。结果写入仓库外的 `../private_planning/experiments/`，不会覆盖现有对照结果。每次复跑请换一个尚不存在的输出目录。

**文件链路**使用当前 PC 模型包对应的 `desktop-sensevoice-aligned-nemotron3-qwen4-v1` 配置，直接处理完整音频：

```bash
./run_demo.sh --pipeline desktop \
  --config desktop-sensevoice-aligned-nemotron3-qwen4-v1 \
  --input data/test/20240430_095504.m4a \
  --target host --summary-lang bilingual \
  --output-dir ../private_planning/experiments/217s_stream_vs_file_20261113/file_recording_rerun
```

成功后，三份文件位于 `../private_planning/experiments/217s_stream_vs_file_20261113/file_recording_rerun/`。此命令采用应用文件任务当前的双语纪要参数；最终转写使用 SenseVoice INT8，并经过 Qwen3 ForcedAligner 0.6B 时间对齐和 Nemotron-3 Q8 说话人处理。

**实时链路**通过内部工作区脚本把同一音频解码成 16 kHz PCM，并按 100 毫秒帧送入产品应用的真实 `LiveController`；需要相邻的 `timely_record_apps/`、已安装的 `pc-offline/internal-test-v1` 模型包和本地 Paraformer 预览模型。该脚本不是核心独立 CLI，也不能用文件重放结果衡量麦克风实时延迟：

```bash
node ../private_planning/experiments/217s_stream_vs_file_20261113/run_live_217.mjs \
  --output-root ../private_planning/experiments/217s_stream_vs_file_20261113/live_rerun
```

成功后，三份文件位于 `../private_planning/experiments/217s_stream_vs_file_20261113/live_rerun/live_recording/`；受管运行数据留在同级 `live_runtime/`。实时预览使用 Paraformer INT8，写入 `meeting_transcript.md` 的确认文字使用 SenseVoice INT8，另用 Silero VAD 与 Nemotron-3 Q8；它不运行文件链路的 Qwen 强制对齐。实时纪要使用应用当前的中文参数 `zh`。两条链路都用 Qwen3-4B 生成 `meeting_minutes.md`，因此上述默认命令生成的纪要语言范围不同；若只想比较相同语言的纪要，可把文件命令中的 `--summary-lang bilingual` 改为 `--summary-lang zh` 并使用新的输出目录。两条链路最终都生成 `meeting_transcript.md`、`meeting_readable_transcript.md` 和 `meeting_minutes.md`。

**归档录音切点复核**：独立的 `src/live_boundary_review.py` 仍只生成候选。桌面应用的录音保存任务在音频封存与基础三稿完成后，会在后台调用 `--auto-review-live`；完成按钮先返回基础结果，结果页显示复核状态并在发布后刷新。两次跨窗音频识别、拼音/词典候选、本地 Qwen3-4B 语境选择均满足保守门槛时，在新的受管运行目录发布修订三稿和同一份 WAV，并把任务结果指向新版本；没有合格候选时保留基础结果。原始 journal、`raw_asr_text` 和基础结果不改动。修订稿的纪要会基于修订文字重新生成，因此会增加一次纪要模型耗时；本机217秒实验的新增音频复核约16秒、语境选择约30秒、摘要重跑约345秒，后台化不缩短新版纪要的实际生成时间，尚未达到低延迟验收。复核失败时保留可用的基础结果，任务记录 `review_state=failed`。`pypinyin`、`jieba` 已加入 `requirements-demo.lock`；11月17日DMG已包含后台复核入口和冻结核心模块，但其归档全链路及独立会议效果仍未验收，11月18日术语纠正还需要重建安装包。下例可单独重跑只读候选：

```bash
./.venv-demo/bin/python -m pip install -r requirements-demo.lock
./.venv-demo/bin/python src/live_boundary_review.py \
  --request-file ../private_planning/experiments/217s_semantics_20261116/audio_review_request.experimental.v1.json \
  --managed-root ../private_planning/experiments/217s_semantics_20261116/live_runtime \
  --sense-model model_store/mobile/asr-sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/model.int8.onnx \
  --tokens model_store/mobile/asr-sensevoice/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/tokens.txt \
  --llama deps_store/build/llama/bin/llama-completion \
  --context-model model_store/desktop/summary-q4/Qwen3-4B-Instruct-2507-Q4_K_M.gguf \
  --output ../private_planning/experiments/217s_semantics_20261116/boundary_review_rerun.experimental.v1.json \
  --markdown-output ../private_planning/experiments/217s_semantics_20261116/boundary_review_rerun.experimental.md
```

独立候选命令不会修改原始三稿、录音或 journal。自动发布采用通用的切点边界与声学、语境双重约束；它不是逐词置信度或任意词语纠错。已验收的单次会议也可用 `src/live_review_publish.py` 和绑定原稿哈希的审批文件生成独立修订版。研究与本机测量见[切点与近音调研](../private_planning/docs/live_asr_boundary_overlap_and_lexical_research_20261116.md)。

日常启动 Electron 开发版的 `TIMELY_DEV_MODEL_POLICY=... npm run dev:local-core` 命令见相邻的 [timely_record_apps/README.md](../timely_record_apps/README.md)「当前这台 Mac：直接启动」；应在 `timely_record_apps/` 目录执行，使 `$PWD` 指向应用目录。

生成内容仍需对照原录音人工复核；本机测试录音及其输出不得提交到 Git。

实时转写的独立算法探针及人工标注评估命令见[实验说明](docs/live_algorithm_probe.md)。核心另有生产协议入口 `--live-session --request-file <绝对路径> --runtime-manifest <绝对路径>` 和 `--finalize-live-task --request-file <绝对路径> --runtime-manifest <绝对路径>`；两者要求 `runtime_manifest.v2` 固定受管数据根，前者通过 stdin 接收内存 PCM、stdout 发送事件，后者只读取已核验文字日志。麦克风权限、任务数据库和界面由桌面应用负责；核心仍可用 `./.venv-demo/bin/python -m unittest discover -s tests -v` 独立验证。内部联调通过不代表模型效果或公开分发已获验收。

应用源码开发联调模式默认 `live.session.request.v8`／`ST2`＋前景复核＋L48 短重叠重听＋L49 后继回看；Intel Mac 内测 DMG 的确切版本以策略清单 L50 验收为准；2026-11-18 的旧 DMG 仍使用 `live.session.request.v2`／`B2`。两者都使用 Paraformer 预览与 SenseVoice 正式稿、8 秒硬切与跨帧尾片重喂。停顿提前切段因完整链路退化已撤回。请求可选 `hotword_corrections: [{"wrong":"误写词","right":"正确词"}]`（最多32条）；仅对明确列出的完整误写做精确替换，先保存`raw_asr_text`，再追加`live.text_revision.v1`，不自动猜测同音词。该列表由应用开始前采集，暂停续录沿用任务原规则；旧B1历史任务不变。此能力及连续修订日志读回修复已进入 2026-11-18 Intel Mac 内测 DMG，构建哈希与验证范围见[策略优化清单](docs/strategy_optimization_register.md)。切点配对实验与结果见[本轮记录](../private_planning/docs/live_meeting_semantics_algorithm_optimization_20261115.md#69-b2-本轮决策停顿切段试验回退显式术语误写落地2026-11-18)。

### 实时双模型候选与回放（B3 开发试验）

核心增加了 `live.session.request.v3`／`B3` 显式试验入口：仍用 Paraformer 流式预览，正式稿可选 SenseVoice、FireRedASR2-CTC、FireRedASR2-AED 完整版或 Qwen3-ASR-0.6B 的 sherpa-onnx INT8 包；正式输入最长 10 秒。请求新增 `final_asr: {"model_id":"firered-aed-int8","model_dir":"<绝对模型目录>"}` 和可选 `nearline_review: false`；模型目录必须匹配 [`config/live_final_asr_candidates.v1.json`](config/live_final_asr_candidates.v1.json) 的文件哈希。`./.venv-demo/bin/python src/timely_record.py --live-config-json --live-config-strategy B3` 给出 B3 配置哈希。B3 复用 v2 事件和 journal；应用源码及 2026-11-22 Intel Mac 内测包默认 ST2，B3 候选权重尚未进入下载包或 DMG，**B3 不是应用默认配置**。

从本目录复跑相同 217 秒原音的模型/提交策略对照（仅生成实验 JSON，不生成产品三稿，也不落盘音频）：

```bash
mkdir -p ../private_planning/experiments/live_asr_strategy_20261118
./.venv-demo/bin/python src/live_asr_strategy_probe.py \
  --audio data/test/20240430_095504.m4a --model firered-ctc-int8 \
  --model-dir model_store/mobile/asr-firered-ctc/sherpa-onnx-fire-red-asr2-ctc-zh_en-int8-2026-02-25 \
  --output-json ../private_planning/experiments/live_asr_strategy_20261118/ctc_rerun.json
./.venv-demo/bin/python src/live_asr_strategy_probe.py \
  --audio data/test/20240430_095504.m4a --model firered-aed-int8 \
  --model-dir model_store/candidates/sherpa-onnx-fire-red-asr2-zh_en-int8-2026-02-26 \
  --output-json ../private_planning/experiments/live_asr_strategy_20261118/aed_rerun.json --no-rolling
./.venv-demo/bin/python src/live_asr_strategy_probe.py \
  --audio data/test/20240430_095504.m4a --model qwen3-asr-0.6b-int8 \
  --model-dir model_store/candidates/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25 \
  --output-json ../private_planning/experiments/live_asr_strategy_20261118/qwen_rerun.json --no-rolling
```

`--no-rolling` 仅跳过额外相邻窗重解码，完整话段仍覆盖全音频。现有完整对照及实验性逐段 Markdown 在 [`private_planning/experiments/live_asr_strategy_20261118/`](../private_planning/experiments/live_asr_strategy_20261118/)；质量、速度和发布门槛见[策略评估](../private_planning/docs/live_dual_asr_strategy_and_cpu_eval_20261118.md)。实验性滚动合并稿没有安全的说话人归属，不应代替正式 `meeting_transcript.md`。

### 右侧音频跨窗复核（B4 开发试验）

`live.session.request.v4`／`B4` 复用 B2 的 8 秒 SenseVoice 正式段、Paraformer 预览、Nemotron 声学人物证据和 v2 journal。请求必须带 `context_right_seconds: 1|2|3`，配置哈希由 `./.venv-demo/bin/python src/timely_record.py --live-config-json --live-config-strategy B4` 查询。每个持续说话的硬切点最多保留 7 秒左侧 PCM，在右侧累计收到 1、2、3 秒时分别用**同一 SenseVoice 模型**重听一个最长 8 秒的音频窗，每采集分钟最多检查 6 个切点。只有相邻两次重听支持同一新增短语、文字锚点唯一、声学人物标签一致且不更改否定和数字时，才以原子 `text_revision` 修订两个确认段；1 秒配置只有一次观察，因此仅作诊断，不自动改字。原始确认事件及 `raw_asr_text` 保留；已被用户术语规则或旧近线策略修订的段不会再被 B4 覆盖。复核失败、超缓存或人物证据不足时保留基础稿。

B4 目前在采集线程中同步运行额外 SenseVoice 解码；新增音频在切点后 1～3 秒被识别，但**正式修订要等右侧基础段提交后才写入 journal**，最长可能再等接近 8 秒。它尚未达到 1～3 秒内发布稳定文字的目标，也未作为独立 B4 策略接入桌面应用或内测安装包；应用源码及 2026-11-22 Intel Mac 内测包均用 ST2。该限制与 CPU／缓存开销必须在独立会议和真实麦克风下验收；不能将实验稿当作已上线的产品结果。本地 217 秒配对重跑、三档 `meeting_transcript.md` 和指标见工作区 `private_planning/experiments/live_context_window_20261118/`，决策状态见[策略优化清单](docs/strategy_optimization_register.md)。

### 人物不确定切点复核（B5 开发试验）

`live.session.request.v5`／`B5` 在 B4 的 2 秒跨窗实验上调整**正式修订门槛**：预算内的持续说话硬切点仍先重听音频，不因两侧人物标签不同而跳过解码。两次重听、唯一文字锚点、数字和否定保护等条件保持不变。人物相同可以照常修订；右段仍是“说话人待核对”，或左段明确为一人且右段“多人同时说话”包含此人时，也允许有声学一致证据的短语进入右段。明确不同人物、左侧未知但右侧已明确、以及成员集合变化的两个“多人”标签继续弃权，避免把切点词强行归给某个明确人物。若右段未知且本轮发生修订，后续不将该段自动改标为明确人物。前两次观察未形成候选且右侧人物不确定时，每采集分钟最多另取 2 个切点各做一次 +3 秒观察；仍需相邻两次观察一致。B5 查询哈希：`./.venv-demo/bin/python src/timely_record.py --live-config-json --live-config-strategy B5`。

B5 仅为核心显式实验请求，应用源码及 2026-11-22 Intel Mac 内测包均默认 ST2。和 B4 一样，正式修订要等右侧确认段提交，不能把 +1～3 秒的音频观察时间当作文字发表延迟。217 秒录音的输出、配对指标和放行/弃权分析见工作区 `private_planning/experiments/live_context_speaker_gate_20261119/`。

### 声学换人尾段保护（B6 开发试验）

`live.session.request.v6`／`B6` 保留 B5 模型与复核流程，仅在一个 8 秒正式事件内部已经通过独立 ASR 验证 A→B 人物拆分时，检查旧拆分点之前最长 1.5 秒的 Nemotron 帧概率。若新人在旧人退出后持续至少 320 ms 高于旧人及其他人、概率达到已有 `speaker_off` 而暂未达到确认的 `speaker_on`，才撤销左段“全由旧人说”的确定标签，标记为“说话人切换 · 词语归属待核对”；右段已确认的人物不改。该策略**不移动切点、不改字、不用语义猜测谁说了哪一个词**。因没有词级时刻，整条左侧文字暂列待核对，哪一部分属于旧人仍需后续音频与文字对齐；这比将尾句错误归给旧人保守，也降低了已确认人物覆盖率。标记的段不会反过来触发额外 B5 文字跨窗修订。查询哈希：`./.venv-demo/bin/python src/timely_record.py --live-config-json --live-config-strategy B6`。

B6 是核心显式实验请求，应用源码及 2026-11-22 Intel Mac 内测包默认 ST2，均未单独选择 B6。配对回放与逐段稿放在工作区 `private_planning/experiments/live_speaker_boundary_20261119/`；需按声学人物真值、错误归属率、待核对覆盖率及真实麦克风延迟独立验收后再决定是否进入默认。

### 有限前瞻与字词级人物归属（ST1 显式实验／ST2 源码及内测包默认）

`ST1` 对 Nemotron 连续人物活动维护近期稳定、换人待确认、未知和重叠状态，最多回看 2.5 秒；只写不含声纹概率的影子摘要。`ST2` 在此基础上读取正式 SenseVoice 同次解码的 token 时间戳，将有声学证据的字词归给人物；证据不足时保留待核对。混合人物来源段也可直接复用该次 ASR 时间戳；短暂未知字词只有受到同人物两侧声学支持、且没有竞争人物或重叠时才回填。后续帧可对来源段尾部做一次只允许未知字词变为已确认人物的复核。一次 `speaker_span_revision` 原子修订最多两条来源段；后来的文字修订使旧字节偏移失效，在原音仍可用时重新对齐，否则保留文字未变部分的原归属。若首尾新增的 1～2 个实质字符恰好对应旧字词时间戳之外 80～400 ms 的空隙，且留存人物声学摘要完整支持同一人、无竞争或重叠，才把新增文字归给该人；其余新增文字仍待核对。仅当时间戳与文字无法完整对应、原音仍在 8 秒缓存内且对齐服务已经就绪，才尝试本机 Qwen 对齐后备；ST2 默认不为此冷启动模型。ST2 继承 ST1 的近期换人状态，使用 v3 journal 和结果合同，旧 v1/v2 仍可读。VibeVoice 1.5B 已判定效果和延迟不达标、暂不上线，保留为[独立实验](docs/vibevoice_candidate_execution.md)，不改变这条源码基线。

旧显式变体的配置哈希分别用 `./.venv-demo/bin/python src/timely_record.py --live-config-json --live-config-strategy ST1` 和 `--live-config-strategy ST2` 查询；无策略参数的 `--live-config-json` 返回源码默认 ST2＋前景复核＋L48＋L49；`--live-config-strategy ST2 --live-config-foreground-review` 返回同一配置。旧显式 ST2 配置和旧 B2 包不随源码自动升级。217 秒开发录音仅证明了合同与局部人物细分，独立人物真值和真人麦克风延迟仍未验收。

L50 内部默认配置继承 L48 的双侧声学字词分界和有预算的 Qwen3-ASR-0.6B INT8 原音重听，以及 L49 的下一声源确认后句内人物回看。Qwen 权重从 `config/live_final_asr_candidates.v1.json` 固定哈希核验；源码从本机候选目录读取，应用内测包从应用数据根 `models/live-overlap/qwen3-asr-0.6b-int8/` 读取。模型文件缺失或哈希不符时在开麦前失败，旧 run 不会被重新计算。L48/L49 原始实验、成本和独立会议验收边界见[策略优化清单](docs/strategy_optimization_register.md)。

ST2 的 **前景字词归属复核** 在 v8 请求中传 `foreground_review_policy: "pyannote_word_owner_v2"`，可使用 `./.venv-demo/bin/python src/timely_record.py --live-config-json --live-config-strategy ST2 --live-config-foreground-review` 查询同一配置哈希。运行时清单必须显式提供本机离线 `foreground_worker_command`（源码模式为锁定的桌面 Python 与 `live_foreground_worker.py`，内测包为冻结前景进程）和 `foreground_model_dir`（本地 Community-1 模型目录）；缺失时拒绝启用，不会联网下载或回退到其他模型。工作进程在开始录音前预热，仅对有预算的 ST2 重叠字词使用近 10 秒原音窗；不超过 600 ms 的重叠字词靠窗口末端且缺右侧支持时，至多等 2 秒后以有界 8 秒窗口重试一次，仍计入每分钟最多 3 窗的预算。pyannote 单人主讲视图须覆盖目标字词至少 80%，并与 ASR 时间戳、Nemotron 在字词两侧各至少 160 ms 的同一确定人物证据相符。该人物在邻近干净音频中须累计得到至少 1200 ms 支持且胜过竞争人物至少 3 倍。短附和附近有竞争人物、或 span 内已有确定归属时保持待核对；已确定人物、正文文字和原始声学重叠时间轴不被覆盖。模型失败或超时则保留旧稿。旧版 5% 独说占比分支已移除；本策略不根据音量或远近删除背景人声。运行目录新增私有 `foreground_review_diagnostics.v1.jsonl`：逐候选记录调度、窗口时间、左右确定人物支持时长及弃权原因，不存原音、转写文字、声纹向量或概率。该策略已进入核心与应用源码开发联调默认链路，以及 2026-11-22 Intel Mac 内测冻结引擎／DMG；质量、延迟和安装包证据见策略优化清单 L30／L32／L35。

前景模型在开始录音前加载；暂停或结束会回收后台进程。2026-11-22 Intel Mac 内测包实测首次冻结进程就绪约 214 秒、暖态约 39 秒，录音保存模式第二段首次正式文字 9.756 秒，尚未达到低延迟验收。该改动不更改字词归属门槛。

可选参数：`--summary-lang zh|en|bilingual`（默认双语）、`--meeting-date YYYY-MM-DD`、`--timezone`、`--num-speakers 1..8`（已知**录音中所有清晰可辨声音的总人数**时才传；不传即自动估计，并非“主要讨论者人数”）、`--target host|android`（必须符合实际环境）。中断后用 `./run_demo.sh --resume <run_dir>`；修改模型、程序或输入后应新建 run，不在旧 run 中混用。

## 环境

本机已用 `deps_store/src/whisper.cpp` 和 `deps_store/src/llama.cpp` 构建运行器，已从本地 wheelhouse 在 `.venv-demo` 离线安装 `requirements-demo.lock`。新机器需按 `config/models.lock.json` 和依赖锁文件准备所需模型与运行器，并把大文件放到 `model_store/` 与 `deps_store/`。本项目正式音频处理不联网，也不会自动下载模型。

```bash
python3 -m venv .venv-demo
.venv-demo/bin/python -m pip install --no-index \
  --find-links deps_store/wheelhouse/sherpa -r requirements-demo.lock
deps_store/host-tools/bin/cmake -S deps_store/src/whisper.cpp -B deps_store/build/whisper \
  -DCMAKE_BUILD_TYPE=Release -DWHISPER_BUILD_TESTS=OFF
deps_store/host-tools/bin/cmake --build deps_store/build/whisper --target whisper-cli -j 4
deps_store/host-tools/bin/cmake -S deps_store/src/llama.cpp -B deps_store/build/llama \
  -DCMAKE_BUILD_TYPE=Release -DLLAMA_BUILD_TESTS=OFF
deps_store/host-tools/bin/cmake --build deps_store/build/llama --target llama-completion -j 4
./setup.sh
```

`config/models.lock.json` 固定每个配置的阶段适配器与模型路径。新增权重时新建配置 ID、指向独立模型目录；运行 manifest 保存实际模型及运行器哈希。文件链路适配器支持 Whisper.cpp、SenseVoice ONNX、FireRed CTC ONNX、Qwen3-ASR、Qwen 强制对齐、Sherpa/pyannote 说话人分离和 llama.cpp 纪要；B3 实时候选另支持 FireRed AED 完整版与 Qwen3-ASR-0.6B ONNX；后者同时被 L48 作为有预算的局部重听使用，须按独立资产锁核验，不属于文件导入五组件包，也不随 DMG 分发。`desktop-qwen-v1` 的 1.7B 适配器已实现，但因本机短音频推理超时而保持禁用。

## 验证与评测

```bash
.venv-demo/bin/python -m unittest discover -s tests -v
./evaluate.sh --run-dir <run_dir>
./evaluate.sh --run-dir <run_dir> --reference <人工标注.json>
```

人工标注格式见 [标注说明](docs/annotation_schema.md)。多录音评测可传 `--suite <cases.json>`，该文件为 `[{"case_id":"meeting_01","stratum":"zh","run_dir":"...","reference":"..."}]`。没有人工参考标注时，评测器只报告结构与数量，**不会**生成 CER/WER/DER 或质量结论。SenseVoice/FireRed 的分块时间边界目前是近似值，输出会显式标注，不能当作精确句级时间戳。可读的纪要仍需人工核对录音、引用、决定与待办。
