# 录音转写与会议纪要 Demo：当前流程和双方案策略现状

> 现状日期：**2026-11-08**（文件名时间戳 `20261108`）  
> 文档性质：对当前代码及已有运行结果的快照；不是未来方案的验收结论。  
> 对比范围：同一份 `data/test/20240430_095504.m4a`，分别使用 `mobile-sensevoice-v1` 和 `desktop-sensevoice-aligned-pyannote-qwen4-v1`。两次运行均在当前 Intel Mac 上，`target=host`；**尚不能据此推断 Android 真机的速度、内存或质量**。

## 1. 先明确对比对象

本文中的“mobile 版”和“PC 版”指上述两组**具体配置**，不是所有 `mobile`、`desktop` 配置的统一行为。配置、运行参数和产物可分别核对：

| | mobile 候选 | PC 候选 |
|---|---|---|
| `config_id` | `mobile-sensevoice-v1` | `desktop-sensevoice-aligned-pyannote-qwen4-v1` |
| 实际运行设备 | 当前电脑，`target=host` | 当前电脑，`target=host` |
| 本次人数参数 | `--num-speakers 3` | 未传；模型自动估计为 3 人 |
| 运行记录 | [run manifest](../runs/289d8df9947b/mobile/host/20261107T222044-67824485/run_manifest.json) | [run manifest](../runs/289d8df9947b/desktop/host/20261107T203738-d2c4a89c/run_manifest.json) |
| 逐段转写稿 | [meeting_transcript.md](../outputs/meeting-mobile-sensevoice-three-speakers-v1/meeting_transcript.md) | [meeting_transcript.md](../outputs/meeting-desktop-three-doc-v1/meeting_transcript.md) |

两次运行的输入音频哈希一致。`input.json`、`regions.json`、`chunks.json` 和 `asr_raw.json` 的文件哈希也分别一致：**本次文本差异不是由不同 ASR 文本造成的**。注意匿名 `speaker_1/2/3` 在每次运行中独立编号；跨运行比较人物时须先根据原音建立映射。

## 2. 实际流程：执行顺序与数据依赖

编排器按 `input → vad → asr → timestamp_alignment → diarization → alignment → summary → export` 顺序执行，但数据依赖有两条支路。说话人识别分析规范化音频，并不以 ASR 文字为输入；把两者合到一起发生在 `alignment` 阶段。[编排器与阶段产物](../src/timely_record.py)

```mermaid
flowchart LR
    A[录音文件] --> B[规范化音频 canonical.wav]
    B --> C[VAD：regions.json / chunks.json]
    C --> D[ASR：asr_raw.json]
    D --> E[时间对齐：asr_timed.json]
    B --> F[说话人识别：speaker_turns.json]
    E --> G[文字与说话人归属：transcript.json]
    F --> G
    G --> H[总结：minutes.json]
    G --> I[三份 Markdown 导出]
    H --> I
```

中间 JSON、规范化音频、运行日志和指标留在 `runs/`；对外的三份文件由同一次 `export` 写入指定输出目录：

1. `meeting_transcript.md`：逐段原始转写，保留时间、匿名说话人与 `seg_id`。
2. `meeting_readable_transcript.md`：按时间顺序合并符合条件的相邻确定单人段，保留原文和来源链接；不是摘要。
3. `meeting_minutes.md`：由 `minutes.json` 渲染的纪要，证据链接回逐段稿。

两个转写稿都直接从同一个 `transcript.json` 渲染，因此相同 `seg_id` 的说话人标签来源一致。纪要也消费该 JSON，但它的自由文本和负责人字段由总结模型产生；当前的结构校验不能保证其人物叙述在语义上绝不出错。[导出逻辑](../src/timely_record.py) · [纪要校验](../src/timely_record.py)

## 3. 各阶段的当前做法

| 阶段和主要产物 | 两端相同之处 | 本次 mobile 策略 | 本次 PC 策略 |
|---|---|---|---|
| **1. 输入规范化**：`input.json`、`canonical.wav` | FFprobe 检查单音轨；FFmpeg 解码成 16 kHz、单声道 PCM16 WAV；记录原件哈希与音频元数据。代码和本次结果相同。 | 相同 | 相同 |
| **2. VAD 与分块**：`regions.json`、`chunks.json` | sherpa-onnx 运行 Silero VAD；把语音区间切成通常约 12 秒核心块，供 ASR 使用，并在块边缘附加音频上下文。本次产物相同。 | 相同 | 相同 |
| **3. ASR**：`asr_raw.json` | 本次均用 sherpa-onnx 运行同一个 SenseVoice int8 模型；每个块返回文字。21 段 ASR 原文逐字相同。 | 每段先附上所属块的**核心起止时间**，标为 `chunk_core_approximate`；它不是逐词时间。 | 与 mobile 使用同一份 ASR 原文和近似初始时间；本次**没有运行 Qwen3-ASR 识别模型**。 |
| **4. 时间对齐**：`asr_timed.json` | 对输入时间作合法性检查；下游统一消费相同 JSON 结构。 | `passthrough`：原样传递 `asr_raw.json` 的 21 段近似块时间；不调用强制对齐模型，也不把大段文字切细。 | Qwen3-ForcedAligner-0.6B 用音频和现有 SenseVoice 文本求更细的 token 时间，再按标点、停顿、约 4 秒或约 100 字符切段；本次得到 81 段。当前最终产物只保留切好的段，未另存完整 token 时间轴。 |
| **5. 说话人识别**：`speaker_turns.json` | 分析规范化音频，产生匿名说话人和起止时间；不直接判断“哪几个字由谁说”。 | sherpa-onnx 的离线说话人管线：pyannote segmentation 3.0 int8、3D-Speaker 声纹模型、聚类；本次指定 `num_clusters=3`，产生 42 个时间区间。 | pyannote Community-1；本次不指定人数，自动估计 3 人，产生 122 个时间区间。 |
| **6. 文字与说话人对齐**：`transcript.json` | **相同的** `assign_speakers` 规则：按文本段和说话人时间区间的交集，将整段标为单人、多人重叠或未知；生成连续 `seg_id`。 | 21 个较长的文本段可能横跨换人点，因而较难安全地把整段归给一个人；块时间还带 `timestamp_approximate` 标记。 | 81 个较短文本段更可能落在单人区间，但仍会有未知、多人重叠和边界误差。 |
| **7. 纪要生成**：`minutes.json` | 都直接读取 `transcript.json`，用同一套结构、证据 ID 校验及 `llama.cpp` 运行器。 | Qwen3-1.7B-Q4 文本模型；配置的分组窗口为 1400 字符、单次生成上限 1000 tokens。 | Qwen3-4B-Instruct-2507-Q4 文本模型；配置的分组窗口为 4000 字符、单次生成上限 1200 tokens。纪要差异既可能来自转写段结构，也可能来自总结模型及参数。 |
| **8. 导出**：三份 Markdown | 同一渲染与原子交付逻辑；逐段稿和连续发言稿从 `transcript.json` 生成，纪要从 `minutes.json` 生成并链接回原段。 | 相同 | 相同 |

代码入口：[规范化、VAD、ASR 与时间对齐](../src/timely_record.py)；[mobile/PC 说话人适配器与统一归属入口](../src/timely_record.py)；[PC 强制对齐及 pyannote 适配器](../src/desktop_inference.py)；[具体模型配置](../config/models.lock.json)。

### 3.1 “时间对齐”与“说话人识别”分别解决什么

- **时间对齐**问的是：转写文字的哪一部分大致在音频的哪个时刻出现？本次 mobile 只知道整块的近似时间；PC 进一步把同一块文字拆出较短的时间段。
- **说话人识别**问的是：音频的各个时刻有哪些不同的声音？它单独输出时间轴，可能包含短插话或多人同时讲话。
- **文字与说话人对齐**才问：某段已有文字应标给谁？当前规则以**整段**为单位判定，不能因为某个说话人的声音覆盖了段的大部分时间，就自动断定整段文字都由此人说出。

归属规则中，一个候选说话人须覆盖该文字段至少 `max(200 ms, 段长的 20%)` 才算“显著”。只有恰好一位显著说话人、其覆盖至少达到段长的 60%，且没有达到阈值的多人同时发言，才可标为单人。若多人显著但不足以证明整个文字段属于可标记的重叠发言，则标“说话人未知”。`--num-speakers 3` 作用在说话人聚类阶段，**不会自动把 ASR 大段切开，也不会把所有未知段强行塞给三个人**。[归属函数](../src/speaker_alignment.py)

### 3.2 用户指出的 02:45 附近实例

mobile 的 `seg_0017` 是 **02:45.854–02:57.854** 的一整段文字。在该时间范围内，它的说话人时间轴与 `speaker_1` 交集约 **9.96 秒**，与 `speaker_2` 交集约 **2.48 秒**。对 12 秒的文字段，显著说话人的 20% 门槛为 2.4 秒；两人都达到门槛，而系统不能把整段文字分配到各自的词，所以输出“说话人未知”，并带 `multi_speaker_segment` 标记。这**不等于** mobile 完全没有发现说话人的声音。

PC 把同一份 ASR 原文拆成 `seg_0062` 至 `seg_0065` 等较短段：有的被标成单人，`seg_0063` 仍是未知，`seg_0065` 标为多人重叠。多人标签说明该段时间内有多人发言，**不是逐词归属结果**。`seg_0062/0063` 在“新团／队了”之间断开，也说明“更细”尚未等于“切得更自然”。源数据可核对上述两个 run 的 [`asr_timed.json`](../runs/289d8df9947b/desktop/host/20261107T203738-d2c4a89c/asr_timed.json)、[`transcript.json`](../runs/289d8df9947b/desktop/host/20261107T203738-d2c4a89c/transcript.json)及 [mobile 的 `transcript.json`](../runs/289d8df9947b/mobile/host/20261107T222044-67824485/transcript.json)。

## 4. 本次观察到的规模与运行代价

| 指标 | mobile，host | PC，host | 解读边界 |
|---|---:|---:|---|
| 音频长度 | 217.003 秒 | 217.003 秒 | 同一输入 |
| ASR 原文段 | 21 | 21 | 同一文本 |
| 时间对齐后转写段 | 21 | 81 | PC 的额外细分来自强制对齐后的切段 |
| 说话人时间区间 | 42 | 122 | 不同说话人模型；区间数量不等于准确率 |
| 最终单人 / 重叠 / 未知段 | 13 / 1 / 7 | 52 / 10 / 19 | 分段粒度不同，**不能按段数直接比较准确率** |
| 时间对齐耗时 | 约 0.001 秒 | 约 79.2 秒 | 本机、本次运行的阶段记录 |
| 全流程阶段耗时 | 约 198.6 秒 | 约 820.1 秒 | 还包含不同的说话人和纪要模型；不是纯粹的对齐器差值 |

来源：[mobile 指标](../runs/289d8df9947b/mobile/host/20261107T222044-67824485/metrics.json) · [PC 指标](../runs/289d8df9947b/desktop/host/20261107T203738-d2c4a89c/metrics.json)。目前只有这一份录音且没有逐词、逐说话人的人工真值；上述数字描述**现象和成本**，不能证明哪套方案整体更准，也不能代表 Android 真机结果。

## 5. 当前连续发言稿的定位

`meeting_readable_transcript.md` 在导出时直接读取已经校验的 `transcript.json`，不读取 `meeting_transcript.md` 再加工。它仅合并相邻、同一**确定单人**、不重叠、间隔不超过 1.5 秒、合并跨度不超过 30 秒且原文总长不超过 300 字符的段；未知和多人重叠段保持独立，并保留每个来源 `seg_id` 的链接。它**不重新做 ASR、时间对齐或人物识别**。因此若上游的文字段太粗或说话人归属未知，这份阅读稿也无法自行修复。[连续发言合并规则](../src/readable_transcript.py)

## 6. 未来策略演化时应保持的区分

以下是**待评测的改进方向**，尚不是现有功能或质量结论：

1. **先隔离时间对齐的收益。**保持 mobile 现有 SenseVoice 原文与 sherpa-onnx 说话人时间轴，单独试验一个能输出更细时间的适配器；观察未知段、错误强归属、词中断开和手机运行成本，再决定是否换说话人模型。PC 的 Qwen 对齐结果可作为研发参照，不能未经真机性能验证就直接照搬到 Android。
2. **把切段和展示分层。**内部保留较细的时间与来源证据；逐段稿忠实展示不确定性；连续发言稿面向阅读，将确定的短附和以行内形式表达。不要把 B 的“嗯”“不是”或数字静默改标成 A 说的；短但影响语义的发言仍须能单独定位。
3. **在稳定换人和词边界上切段。**当前 PC 的固定跨度切段能提高可归属机会，却会出现词中断开；可评估保留 token 时间、与稳定的说话人边界共同确定片段，并谨慎处理极短区间与多人重叠。现有单声道 ASR 对重叠人声的逐词归属没有保证。
4. **用人工真值决策，而非看文件段数。**先给本录音的快速轮替区间（例如 02:40–03:00）标注真实说话人、短插话、重叠、词和时间；再扩展到多份中文、英文和混说录音。按同一参考数据比较说话人归属错误、未知覆盖、说话人归属的文字错误、可读性与 Android 性能。现有[评测协议](evaluation_protocol.md)和[人数对照记录](speaker_count_3_comparison.md)提供了起点。

**复现提醒：**仅传 `--pipeline mobile` 默认选 `mobile-v1`（Whisper），仅传 `--pipeline desktop` 默认选当前 Intel Mac 上受性能限制的 `desktop-qwen-v1`。要复现本文所述组合，应显式传入上表的 `--config`。`--pipeline` 是方案类别；具体模型、对齐适配器和纪要参数由 `config_id` 决定。[配置选择代码](../src/timely_record.py)
