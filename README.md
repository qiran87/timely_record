# 录音转写与会议纪要 Demo

本项目按 [PRD](prd/offline_recording_to_minutes_prd_and_technical_selection.md) 实现命令行离线流水线。输入本地录音，新 run 的输出目录中固定生成 `meeting_transcript.md`（逐段稿）、`meeting_readable_transcript.md`（带时间和说话人的连续发言稿）和 `meeting_minutes.md`（纪要）；内部阶段 JSON、运行日志与资源指标放在 `runs/`。Markdown 和 run 产物默认不提交到 Git。

## 当前电脑上运行

在项目根目录：

```bash
./setup.sh
./run_demo.sh --pipeline mobile --config mobile-v1 \
  --input ./data/test/20240430_095504.m4a \
  --output-dir ./outputs/my-mobile-run
```

`--output-dir` 必填，且目标目录必须尚不存在。输出路径可为绝对路径或相对于当前工作目录的路径；CLI 成功后分别以 `transcript=`、`readable_transcript=`、`minutes=` 打印三份文档与内部 run 目录的绝对路径。连续发言稿从同一份 `transcript.json` 确定性派生，只合并时间相邻且明确属于同一人的片段；每块保留绝对起止时间、匿名说话人和到逐段稿的来源链接。未知归属或重叠讲话独立显示，纪要仍直接读取逐段 JSON。旧 run 的两文件输出保持原样，可用 `--resume` 只读校验。电脑诊断对照可用 `--pipeline desktop --config desktop-cpu-v1`（Whisper + Sherpa + Qwen3-4B）、`desktop-sensevoice-qwen4-v1`（SenseVoice + Sherpa + Qwen3-4B）或 `desktop-sensevoice-aligned-pyannote-qwen4-v1`（SenseVoice + Qwen 强制对齐 + pyannote + Qwen3-4B）。这些都是**独立命名的 CPU 回退/诊断配置**，不能作为原选 Qwen3-ASR 方案的结果。原选 `desktop-qwen-v1` 虽能加载权重，但在这台 Intel Mac 上对约 11.5 秒中文语音块运行 8 分钟仍未返回文字，当前保持禁用。

当前电脑上已完成端到端复核的 PC 回退命令为：

```bash
./run_demo.sh --pipeline desktop \
  --config desktop-sensevoice-aligned-pyannote-qwen4-v1 \
  --input ./data/test/20240430_095504.m4a \
  --output-dir ./outputs/my-desktop-run
```

旧版两文件复核产物位于 `outputs/meeting-desktop-sensevoice-aligned-pyannote-qwen4-v1-clean/`；新版三文件实测产物位于 `outputs/meeting-desktop-three-doc-v1/`。该录音没有人工参考标注，生成内容标记为待人工复核；详细工程记录见 [评测与就绪记录](docs/evaluation_protocol.md)。

可选参数：`--summary-lang zh|en|bilingual`（默认双语）、`--meeting-date YYYY-MM-DD`、`--timezone`、`--num-speakers 1..8`（已知**录音中所有清晰可辨声音的总人数**时才传；不传即自动估计，并非“主要讨论者人数”）、`--target host|android`（必须符合实际环境）。中断后用 `./run_demo.sh --resume <run_dir>`；修改模型、程序或输入后应新建 run，不在旧 run 中混用。现有录音的自动/固定 3 人对照见[实验报告](docs/speaker_count_3_comparison.md)。

## 环境

本机已用 `deps_store/src/whisper.cpp` 和 `deps_store/src/llama.cpp` 构建运行器，已从本地 wheelhouse 在 `.venv-demo` 离线安装 `requirements-demo.lock`。新机器需先按 [模型与依赖手册](docs/model_download_and_offline_handoff_guide.md) 把大文件放到 `model_store/` 与 `deps_store/`。本项目正式音频处理不联网，也不会自动下载模型。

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

`config/models.lock.json` 固定每个配置的阶段适配器与模型路径。新增权重时新建配置 ID、指向独立模型目录；运行 manifest 保存实际模型及运行器哈希。当前适配器支持 Whisper.cpp、SenseVoice ONNX、FireRed CTC ONNX、Qwen3-ASR、Qwen 强制对齐、Sherpa/pyannote 说话人分离和 llama.cpp 纪要；各模型共享同一阶段 JSON 与导出校验。`desktop-qwen-v1` 的适配器已实现，但因本机短音频推理超时而保持禁用。

## 验证与评测

```bash
.venv-demo/bin/python -m unittest discover -s tests -v
./evaluate.sh --run-dir <run_dir>
./evaluate.sh --run-dir <run_dir> --reference <人工标注.json>
```

人工标注格式见 [标注说明](docs/annotation_schema.md)。多录音评测可传 `--suite <cases.json>`，该文件为 `[{"case_id":"meeting_01","stratum":"zh","run_dir":"...","reference":"..."}]`。只有一份现有录音且没有人工参考标注时，评测器只报告结构与数量，**不会**生成 CER/WER/DER 或 S3 的 24 份录音选型结论。SenseVoice/FireRed 的分块时间边界目前是近似值，输出会显式标注，不能当作精确句级时间戳。可读的纪要仍需人工核对录音、引用、决定与待办。
