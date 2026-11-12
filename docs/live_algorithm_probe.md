# Live transcription algorithm probe

This is an **isolated experiment**, not a microphone feature or the production
`live.event.v1` contract. It replays an existing local audio file in 100 ms
frames, keeps decoded PCM in bounded memory, and writes only a JSON report
containing text, time ranges, conservative speaker labels, and measurements.
It does not create `canonical.wav` or an audio copy. Run it outside any
user-facing task database.

From the repository root, use the Demo interpreter:

```bash
./.venv-demo/bin/python -m src.live_probe data/test/20240430_095504.m4a \
  --seconds 12 --mode B1 --report /tmp/timely-live-b1.json
./.venv-demo/bin/python -m src.live_probe data/test/20240430_095504.m4a \
  --seconds 12 --mode A --report /tmp/timely-live-a.json
```

`A` uses bounded repeated SenseVoice decoding for temporary previews. `B1`
uses streaming Paraformer for temporary previews. Both use SenseVoice for
confirmed text, Silero for candidate speech boundaries, and Nemotron for
acoustic speaker evidence. `--threads` limits each ASR recognizer; the initial
default is 2. Paraformer is pinned in
[`config/live_paraformer_experiment.v1.json`](../config/live_paraformer_experiment.v1.json).
The probe checks its three local files against sizes and SHA-256 before B1.
On another host, pass `--ffmpeg /absolute/path/to/ffmpeg` and
`--nemo-library /absolute/path/to/the/native/NeMo-library`; the defaults are
the current Mac Intel development layout. These switches do not install or
download a runtime. Windows and packaged-engine validation remain separate.
The public model card declares Apache-2.0, but this experiment lock does not
approve a redistributable application model package. The original archive's
checksum and upstream revision still require verification.

The report is marked `experimental`. `partial` text is a mutable preview;
`final` groups contain stable SenseVoice text. Unknown speaker or simultaneous
voices stay explicitly uncertain. A short second decode is diagnostic unless
independent acoustic and text evidence agrees before submission. No automatic
filler removal, repeated-word deletion, or semantic rewriting is applied.
Literal filler/repetition matches appear only as `cleanup_candidates` with
character spans, `experimental_unverified`, and `applied: false`; the readable
projection remains identical to the confirmed raw text. These candidates are
for false-positive review, not an approved cleaner.
The 8-second segment limit and 17-second PCM limit are hard stops, including
the sample clock used for gap and overload diagnostics.

For an **optional** text-only summary experiment after the replay process has
exited, use a separate empty directory:

```bash
./.venv-demo/bin/python -m src.live_summary_probe /tmp/timely-live-b1.json \
  --work-dir /tmp/timely-live-summary --language zh
```

This reuses the existing local Qwen minutes stage, writes `transcript.json`
and `minutes.json` plus text-only diagnostics, and validates evidence segment
IDs. It does not regenerate user speech or audio.

For A2 quality measurement, prepare private `live.annotations.v1` JSON with
`canonical_sample_rate: 16000`, the source audio SHA-256, two independent
reviewer IDs, time-indexed human
transcript segments (`sample_start`, `sample_end`, `text`, `speaker_id`, `tags`)
and optional identifiable preview targets (`sample_end`, `text`, `language`).
For true simultaneous speech, a segment may instead use `speaker_ids` with
both anonymous labels; a single `speaker_id` remains supported for ordinary
speech. The evaluator counts `unknown` as an attribution error.
Tags are `backchannel`, `completion`, `rapid_change`, `overlap`,
`disfluency_or_repair`, and `code_switch`. Keep the annotations out of this
public repository. Example structure:

```json
{
  "schema_version": "live.annotations.v1",
  "canonical_sample_rate": 16000,
  "source_audio_sha256": "<64 lowercase hex characters>",
  "independent_reviewers": ["reviewer_1", "reviewer_2"],
  "segments": [
    {"sample_start": 16000, "sample_end": 32000, "text": "人工逐字原文",
     "speaker_id": "person_a", "tags": ["completion"]}
  ],
  "preview_targets": [
    {"sample_end": 32000, "text": "人工可辨短语", "language": "zh"}
  ]
}
```

The example values are placeholders; target times and transcript must come
from independent review of the actual audio. Then run:

```bash
./.venv-demo/bin/python -m src.live_probe data/test/20240430_095504.m4a \
  --seconds 12 --mode B1 --annotations /path/to/private.annotations.json \
  --report /tmp/timely-live-b1-labeled.json
./.venv-demo/bin/python -m src.live_eval /tmp/timely-live-b1-labeled.json \
  /path/to/private.annotations.json --output /tmp/timely-live-evaluation.json
```

The evaluator reports transcript edit rates, anonymous speaker attribution
including unknown as error, missed previews as infinity, and resource metrics.
The probe matches preview targets in memory and saves only their first-show
times; it never saves partial preview text. Use a new report path for each run.
It does **not** itself approve A2: per-class error cases, key facts, held-out
samples, platform performance, and human review remain required. Without
labels, the replay report proves only that the pipeline runs and records its
format and resource behavior.

For a **resource-only** continuous-input stress check, repeat an existing
audio source without writing a longer audio file:

```bash
./.venv-demo/bin/python -m src.live_probe data/test/20240430_095504.m4a \
  --seconds 900 --mode B1 --loop-source \
  --report /tmp/timely-live-b1-15m-loop.json
```

The report marks `loop_source: true`; `live_eval` refuses it as human-truth
quality evidence. It can reveal queue, memory, handle, or timestamp failures,
but repeated meetings are not a substitute for a 15-minute natural meeting.
