# S0–S3 评测与就绪记录

## 现有证据范围

当前仅有 `data/test/20240430_095504.m4a` 一份用户会议录音，尚无人工参考转写、说话人区间或纪要事实标注。因此单次运行只能证明导入、模型调用、阶段契约、三文件完整导出和异常路径，不能给出 CER/WER/DER、纪要事实率或移动/电脑选型结论。FFmpeg 生成的格式变体仍属于同一会议，只用于导入兼容性测试，不计为独立录音。仓库自带的 JFK 例音可用于英语运行器冒烟，不替代评测集。`mobile-v1`、`mobile-sensevoice-v1`、`mobile-firered-ctc-v1` 以及三种电脑诊断/回退配置均已在这份会议录音上完成过端到端运行；这些运行中说话人自动聚类或归属仍需人工核验，不能称为 S2 质量达标。

同一录音在 PC 和 mobile 候选配置下的“自动估计人数 / 固定 3 人”实测与四组文件入口见[人数参数对照报告](speaker_count_3_comparison.md)。该实验只展示工程差异；没有人工说话人标注，不能证明哪组更准确。

## 固定评测步骤

1. 按 [人工标注格式](annotation_schema.md) 给每份独立录音建立参考文件；人工核对原语言、时间边界、说话人和关键事实。标注者不看模型纪要后再回填参考事实。
2. 锁定 `config/models.lock.json`、程序版本、模型哈希、测试设备、音频文件哈希、提示词与运行参数。每个配置对同一录音使用不同 `--output-dir`，保留各自 `run_manifest.json`。
3. 两套方案在**同一电脑**分别运行，`./evaluate.sh --suite <cases.json>` 计算逐录音和宏平均；人工再盲评决定/待办的支持性、遗漏、双语一致性与可用性。无参考时评测报告中质量数值必须为 `null`。
4. 输入至少覆盖中文、英文、混说各 8 份独立录音，共至少 24 份；同一会议剪辑不能重复计数。单机双方案比较使用同一输入与人工参考；`desktop-cpu-v1` 仅为诊断回退，不能替代 `desktop-qwen-v1` 做产品选型。
5. 真正的 Android 可运行性、一致性、RTF、内存、温升与电量须在实机评测。电脑上的 `mobile+host` 质量与性能不能作为手机结论。

## 三文档交付增量验证（2026-11-07）

用户要求保留逐段稿并新增独立的连续发言稿，且后者显示绝对时间和匿名说话人。PRD v0.8 将新 run 的公开输出固定为 `meeting_transcript.md`、`meeting_readable_transcript.md`、`meeting_minutes.md`；纪要仍消费内部 `transcript.json`，新稿只作为非总结性阅读视图。

- 对 `data/test/20240430_095504.m4a` 用 `desktop-sensevoice-aligned-pyannote-qwen4-v1` 完整运行，新 run `runs/289d8df9947b/desktop/host/20261107T203738-d2c4a89c` 返回 `completed_with_warnings`，三份文件写入 `outputs/meeting-desktop-three-doc-v1/`。81 个逐段转写按保守规则形成 62 个连续发言块；81 个来源链接与原段 ID 按顺序一一对应。所有发言块含起止时间及 speaker/未知/重叠标示；纪要的 16 个证据链接均指向逐段稿中的有效锚点。`output_contract_version=2`，输出目录恰有三文件，manifest 中三份 SHA256 与文件读回一致；`./evaluate.sh --run-dir` 和新版 `--resume` 均通过。
- 用 `data/test/silence_2s.wav` 运行 `mobile-v1`，新 run `runs/05b97728ddf1/mobile/host/20261107T205228-1cb9da21` 返回 `completed_no_speech`，`outputs/silence-three-doc-v1/` 中三份文件均明确写出无语音。旧版成功的双文件 PC run `runs/289d8df9947b/desktop/host/20261107T131536-a8535f62` 经升级后 `--resume` 只读校验通过，仍保持原两文件与哈希，不自动补写新文件。
- 新分组及三文件导出单测纳入全套测试，20 项通过；另在已校验的真实转写 JSON 上独立检查了来源覆盖。连续发言稿只是展示分组：重叠发言的单份文字不会被分别复制给两位 speaker，未知归属保持未知。现有一份录音且无人工参考，不能由这些工程检查推断说话人或纪要内容准确率；Android 实机未在本轮运行。

## 预先记录的比较口径

- 中文 CER 与英文 WER 分开报告；混说按人工语言边界分别计算。按独立录音配对报告差值与区间，不能按切片充样本。
- DER 使用 250 ms collar，并另报零 collar；目前脚本实现的是基于 100 ms 帧的简化 DER，用于开发诊断，正式 S3 前须增加标准工具交叉核验、重叠召回及 speaker-attributed WER。
- 原 PRD 的 5 个百分点 CER/WER 差值、8 个百分点 speaker-attributed WER 差值，以及纪要无依据率、召回率、可用性门槛均保持原定义，不能在看过评测结果后降低门槛。
- 下载或其他高负载任务并行期间的 `metrics.json` 仅用于工程诊断；标记 `standalone_performance_valid=false` 的 RTF 不进入产品性能比较。正式 RTF 按第 6.3 节在空闲设备上分档重复测量。
- 同机复跑与手机一致性容差必须在人工标注样本可用后写入带版本号的评测配置，再跑正式比较。当前没有足够数据预估合适的时间与质量容差；暂以 1 个百分点差值作为排查触发线，不能视为通过线。

## 当前未完成的 S0–S3 关口

- 3 份中/英/混说且含多人开发样本、24 份独立选型样本与人工参考均未到位；无法完成质量选型。
- `desktop-qwen-v1` 所需 126 个 conda 包和 132 个 PyPI wheel 均已由用户手工下载、经 SHA256 校验并离线安装；`pip check`、相关包导入及 torchcodec 短 WAV 解码通过。Qwen3-ASR-1.7B 权重在本机 CPU 上可加载，但约 11.5 秒中文语音块运行 8 分钟、另一个约 2.6 秒语音块在 64 token 上限下运行 5 分钟均未返回文字，已分别停止；原选完整 PC 配置不能宣称通过。这是本机可用性结论，不是该模型在其他硬件上的准确率结论。Qwen3-ForcedAligner-0.6B 已对短样本完成时间对齐；pyannote Community-1 已对短样本和完整 217 秒会议完成说话人推理，完整会议自动输出 3 位匿名说话人，真实人数仍未知。
- 独立命名的 `desktop-sensevoice-aligned-pyannote-qwen4-v1` 使用 SenseVoice ASR、Qwen 强制对齐、pyannote 和 Qwen4 总结，供当前 Intel Mac PC 回退联调；它不是原选 Qwen ASR 配置。完整运行若成功，仅证明本机链路可执行，不会替代缺失的人工质量评测。
- 2026-11-07 的第一轮完整 PC 回退运行在 217 秒会议上完成，转写 81 段，自动归属 52 段单人、10 段实质重叠、19 段未知；纪要为 15 条摘要候选、36 个有效引用，原始运行耗时约 918 秒（工程诊断 RTF 4.23）。人工检查发现其中 8 条仅引短 ASR 碎片的摘要不应独立成条，因此加入“长会议中单引用且来源少于 30 字”的保守过滤。复核 run `runs/289d8df9947b/desktop/host/20261107T131536-a8535f62` 已完成并导出两份文档：81 段转写、4 条带引用的摘要、7 条碎片候选被过滤；全局 LLM 合并因来源覆盖不足保留已校验的分块结果。复核 run 耗时 796 秒，工程诊断 RTF 3.67，峰值子进程 RSS 约 5.38 GiB；`./evaluate.sh --run-dir` 和 `--resume` 均通过。过滤可能遗漏简短但重要的事实，且保留的 4 条仍需核对原音与引用；这不是纪要事实率或产品性能结论。
- 自动人数聚类在现有录音上明显过分裂；人数未知时输出“说话人未知”并保留内部 turns 供调试。需要更多有人工 speaker 标注的录音，或验证 pyannote 路线，才能验收 speaker 质量。
- Android 实机工作属于 S4，本轮未执行。
