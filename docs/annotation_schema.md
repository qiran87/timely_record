# 人工参考标注（开发与评测）

评测输入为 JSON；至少包含 `segments`。每段记录原语言人工转写、语言和绝对毫秒时间。多人标注另加 `speaker_turns`，重叠时允许交叠区间。示例：

```json
{
  "segments": [
    {"start_ms": 800, "end_ms": 3200, "language": "zh", "text": "我们下周完成第一版。"},
    {"start_ms": 3300, "end_ms": 4100, "language": "en", "text": "Sounds good."}
  ],
  "speaker_turns": [
    {"start_ms": 800, "end_ms": 3200, "speaker_id": "A"},
    {"start_ms": 3300, "end_ms": 4100, "speaker_id": "B"}
  ]
}
```

同一会议剪辑不能作为独立会议计数。含混说的段按实际语言边界切分。当前评测脚本只计算中文 CER、英文 WER 和以 100 ms 帧、250 ms collar、会话最优匿名映射得到的 DER；它还不覆盖 PRD 所列的纪要人工事实性指标、cpWER 和时间点误差。没有人工参考文件时只给结构诊断，不给质量分数。
