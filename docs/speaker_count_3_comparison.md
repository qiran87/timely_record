# 同一录音：自动人数与固定 3 人的说话人对照

评测日期：2026-11-07。输入均为 `data/test/20240430_095504.m4a`（217.003 秒）。本记录比较**同一模型配置内**只改变 `--num-speakers 3` 的结果；所有推理都在当前 Intel Mac 的 `target=host` 上完成，不代表 Android 实机效果。用户确认实际讨论者为 3 人，录音可能含其他人的背景发言；目前没有逐时间段的人工说话人标注，因此下表是工程差异，**不是 DER/准确率**。

## 可直接查看的四组结果

| 模型方案 | 人数设置 | 逐段稿 | 连续发言稿 | 纪要 |
|---|---|---|---|---|
| PC：SenseVoice + Qwen 对齐 + pyannote | 自动估计 | [逐段](../outputs/meeting-desktop-three-doc-v1/meeting_transcript.md) | [连续发言](../outputs/meeting-desktop-three-doc-v1/meeting_readable_transcript.md) | [纪要](../outputs/meeting-desktop-three-doc-v1/meeting_minutes.md) |
| PC：同上 | 固定 3 人 | [逐段](../outputs/meeting-desktop-three-speakers-v1/meeting_transcript.md) | [连续发言](../outputs/meeting-desktop-three-speakers-v1/meeting_readable_transcript.md) | [纪要](../outputs/meeting-desktop-three-speakers-v1/meeting_minutes.md) |
| mobile 候选：SenseVoice + sherpa-onnx | 自动估计 | [逐段](../outputs/meeting-mobile-sensevoice-auto-speakers-v1/meeting_transcript.md) | [连续发言](../outputs/meeting-mobile-sensevoice-auto-speakers-v1/meeting_readable_transcript.md) | [纪要](../outputs/meeting-mobile-sensevoice-auto-speakers-v1/meeting_minutes.md) |
| mobile 候选：同上 | 固定 3 人 | [逐段](../outputs/meeting-mobile-sensevoice-three-speakers-v1/meeting_transcript.md) | [连续发言](../outputs/meeting-mobile-sensevoice-three-speakers-v1/meeting_readable_transcript.md) | [纪要](../outputs/meeting-mobile-sensevoice-three-speakers-v1/meeting_minutes.md) |

四个输出目录均恰有三份 Markdown，manifest 中的三份 SHA256 与文件读回一致。每组的音频导入、VAD、ASR 原文与时间戳在同模型方案内逐项哈希相同；因此同模型方案内的说话人差异由人数设置引起。四组 `./evaluate.sh --run-dir` 均未使用人工参考，不能生成 DER。固定 3 人的 PC 和 mobile run 已分别通过 `--resume` 读回。

复跑时不指定 `--num-speakers` 就是自动估计；指定 `--num-speakers 3` 就是固定人数。每次须使用**尚不存在的新** `--output-dir`。例如 mobile 候选：

```bash
./run_demo.sh --pipeline mobile --config mobile-sensevoice-v1 \
  --input data/test/20240430_095504.m4a --output-dir outputs/my-auto-run
./run_demo.sh --pipeline mobile --config mobile-sensevoice-v1 --num-speakers 3 \
  --input data/test/20240430_095504.m4a --output-dir outputs/my-three-run
```

## 结果对照

| 同模型方案内的指标 | 自动估计 | 固定 3 人 | 观察 |
|---|---:|---:|---|
| PC：pyannote 聚类人数 | 3 | 3 | 自动模式已经得到 3 人 |
| PC：说话人时间区间 | 122 | 122 | 两次原始区间列表完全相同 |
| PC：81 个转写段的单人 / 重叠 / 未知 | 52 / 10 / 19 | 52 / 10 / 19 | 每段说话人归属完全相同；三份公开文件也逐字节相同 |
| mobile：sherpa 聚类人数 | 14 | 3 | 自动模式明显过分裂；项目保护规则将过分裂结果整体标疑 |
| mobile：说话人时间区间 | 48 | 42 | 聚类输出确实改变 |
| mobile：21 个转写段的单人 / 重叠 / 未知 | 0 / 0 / 21 | 13 / 1 / 7 | 固定人数使 13 段得到单人标签，但尚未人工核实 |
| mobile：连续发言块数 | 21 | 16 | 只合并了可明确归属、相邻的同一人片段 |

PC 的 19 个未知段中，10 段跨越多个说话人时间区间，9 段没有满足单人覆盖要求。`--num-speakers` 只改变聚类约束，不会拆开 ASR 文本或跳过对齐器的保守判定；本音频的 PC 两种结果因此没有变化。pyannote Community-1 的模型说明支持已知人数时传 `num_speakers`，也支持人数范围；它是**录音里可区分说话人的数量约束**，不是三位主要讨论者的身份名单。[Community-1 模型说明](https://huggingface.co/pyannote/speaker-diarization-community-1) · [pyannote 人数设置说明](https://docs.pyannote.ai/tutorials/speaker-configuration)

mobile 固定 3 人消除了“超过 8 个聚类时全部未知”的全局保护触发，因此覆盖率变化明显；**未知变少并不等于准确率提高**。其 21 个转写段的时间边界均标为分块近似值，很多段长约 10–12 秒，可能覆盖换人或插话。固定三类还可能把背景发言并入三位讨论者。PC 的较细粒度结果可作排查线索，不能作为人工真值。仅在两个方案都判为单人且时间交叠的区间上，最佳匿名标签映射后一致约 96.2%；这只是模型间一致性，不是准确率。

## 建议的人工听审顺序

1. 先听 mobile 固定版 [00:00:00–00:00:12](../outputs/meeting-mobile-sensevoice-three-speakers-v1/meeting_transcript.md#seg_0001)、[00:00:50–00:01:00](../outputs/meeting-mobile-sensevoice-three-speakers-v1/meeting_transcript.md#seg_0006) 和 [00:02:33–00:02:45](../outputs/meeting-mobile-sensevoice-three-speakers-v1/meeting_transcript.md#seg_0016)，重点核实长段内是否真的始终是标签所指的同一人，以及重叠段是否真有两人同时讲话。
2. 再逐一检查 mobile 固定版另外 10 个单人段和 7 个未知段。匿名 `speaker_1/2/3` 只在**同一 run 内**有意义；先用声线把三者人工映射到实际讨论者，再判断每段归属。听到其他人的背景发言时单独标记，不强算进三位讨论者。
3. PC 两版逐段稿完全相同，选任意一版核对 19 个未知段即可。其时间戳较细，可辅助定位；仍不可把 PC 输出当人工答案。
4. 纪要单独评审。mobile 固定版多出一条含“头螺的空间”的摘要候选，显然需要回听原音核实；不要因单人标签增加就认定纪要事实性提高。

## 对后续产品参数的判断

当前 CLI **已经支持**：不传 `--num-speakers` 即自动估计，传 `--num-speakers 3` 即给模型确切人数提示。对这份录音，PC 没有改善；mobile 的归属覆盖有所增加，但质量尚未被人工标注证实。因此不宜把“固定 3 人”设为默认或宣称效果更好。未来 App 可以提供“人数未知（默认）/ 已知录音中总共有 N 位可辨说话人”的选择；“主要讨论者 3 人，允许其他背景发言”是不同语义，不能直接映射成当前的 `num_speakers=3`。若要决定是否把该控件升为显著入口，应先在更多有人工说话人标注、含背景人声的会议上比较 DER、speaker-attributed WER、未知段覆盖与错误强归属率。
