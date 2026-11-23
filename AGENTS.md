# Project instructions for Codex

## Read the project documents first

- CLI usage and current behavior: [README](README.md). Check the source, configuration, and tests for the executable contracts.
- Current [five-component development plan](config/pc_mvp_model_experiments.v1.json) selects Silero VAD, SenseVoice INT8, Qwen3 ForcedAligner 0.6B, NVIDIA Nemotron-3-Diarization Q8_0, and Qwen3-4B Q4 as the target pipeline. Do not schedule a Community-1 versus Nemotron quality comparison for this milestone. Legacy `models.lock.json` configurations remain for independent CLI and historical-run compatibility. On 2026-11-09 the Q8 weight, native adapter, and a macOS x86_64 source-mode full-chain sample run were verified; that does not establish a release package, a 15-minute run, or quality acceptance.
- Pin model and dependency versions in the repository's configuration and lock files. Verify source, license, hash, target platform, and actual local files before declaring an asset ready.
- Inspect `model_store/` and `deps_store/` on every new task; the user's manual downloads may have changed since this file was written. Verify actual files, hashes, Git commits, and target platform before using them.

## Keep the strategy optimization register current

- Keep the [plain-language live strategy execution guide](docs/live_strategy_execution_guide.md) synchronized whenever a default live model, strategy, threshold/budget, revision stage, result document, audio review, or source/app/installer deployment state changes. Update the register first, then describe only the currently enabled path in the guide; keep historical experiments in the register. Explain which output changes and what remains unverified so a non-specialist can trace a bad case back to its stage.
- Read [the strategy optimization register](docs/strategy_optimization_register.md) before changing ASR, VAD/cutting, speaker handling, text revisions, hotword rules, alignment, readable transcript grouping, audio review, summary prompts/filters, model selection, or a latency budget. This applies to an experiment as well as a change intended for the default path.
- At the start of every new strategy iteration, add or update an entry with a stable ID, first-recorded date, affected chain/output, baseline and candidate methods, planned evidence and rollback condition. After testing, record both gains and regressions, sample/reference limitations, quality and latency numbers (or explicitly `not measured`), final decision, and reason. Do not delete a failed strategy or silently relabel a source experiment as a baseline improvement.
- Track deployment independently: source experiment, source default, apps consumer, exact frozen engine, and exact installer. State the artifact path, platform, version/hash and real verification before marking an installer as containing or accepting a strategy. A compiled module's presence alone is not an end-to-end pass. Preserve explicit `pending user decision` when the user has reserved the adoption decision.
- Keep recordings, transcript text, user word lists, machine paths, and detailed private evaluations under `../private_planning/`; the register may point to workspace-local evidence but must not copy sensitive content into this repository. For any later publication, review the register and full Git history under the repository privacy rules below.

## Core scope and contracts

- Maintain the offline inference pipeline, model adapter interfaces, reference CLI, versioned input/request and event contracts, `transcript.json`, run/model manifests, three Markdown output formats, error codes, historical-run compatibility, and independent offline tests. Keep `run_demo.sh`, `setup.sh`, `evaluate.sh`, and the standalone CLI usable as the core evolves.
- Keep inference independent of accounts, product UI, and network access during processing. Do not make a particular caller, checkout location, or developer machine path part of the public CLI or file contracts.
- When changing a public contract, version it, preserve documented old-run behavior, and supply compatible fixtures and tests. Verify the core through its standalone CLI and tests.
- Before a public release, inspect files and Git history for real audio, transcripts, `runs/`, `outputs/`, weights, dependencies, secrets, and local absolute paths. `.gitignore` alone is insufficient. Publish model source/license information separately from the code; do not assume the code license permits weight redistribution.

## Keep the three local environments separate

1. `.venv-model-download` is **only for model downloads with `hf`**. For an interactive download terminal, from the project root use:

   ```bash
   source .venv-model-download/bin/activate
   MODEL_ROOT="$PWD/model_store"
   ```

   In independent agent shell calls, use `./.venv-model-download/bin/hf` directly instead of assuming a previous `source` persists. Do not install or run the Demo's PC inference packages in this virtual environment. Never print or request a Hugging Face token; gated-model access is completed by the user in the browser.
2. `deps_store/miniforge3` provides `mamba`; `deps_store/host-tools` contains the host's FFmpeg 9.0.2, ffprobe, and CMake 4.4.5. It has **no Python inference environment**. The user's interactive `~/.zshrc` already exposes these tools, so user-facing instructions can use `ffmpeg`, `ffprobe`, and `cmake` directly. In noninteractive agent commands, resolve their absolute paths or set PATH within that process. Do not require a user-facing wrapper command.
3. `deps_store/desktop-python` is the Intel Mac PC inference environment. Its 126 conda packages are pinned in `config/desktop-conda-osx64-py311-candidate-explicit.txt`; the 132 PyPI wheels are pinned in `requirements-desktop.in`, `config/pylock.desktop.toml`, and `config/desktop-pypi-wheel-manifest.json`. The user manually downloaded all packages; SHA256 verification, offline installation, `pip check`, and imports passed. Reproduce with the repository lock files and `scripts/install_desktop_python.sh`; `scripts/normalize_desktop_metadata.py` handles stale conda metadata after pip replaces a package. Qwen3-ASR-1.7B weights load but a 11.5-second CPU inference did not finish within 8 minutes; keep `desktop-qwen-v1` disabled and do not report it as a quality-tested pipeline. Qwen ForcedAligner and pyannote short inference passed. `requirements-host.lock` was an obsolete all-pip placeholder; do not reference it.

## Python interpreter rule for local integration

- For every local Demo preflight, run, evaluation, test, or debugging command that executes project Python code, use `./setup.sh`, `./run_demo.sh`, `./evaluate.sh`, or the explicit `./.venv-demo/bin/python` from the project root. These entry scripts resolve and invoke `.venv-demo/bin/python` themselves. For tests, use `./.venv-demo/bin/python -m unittest discover -s tests -v`.
- Stages that need PC-only inference dependencies invoke `deps_store/desktop-python/bin/python` explicitly. When checking or installing that environment directly, use `./deps_store/desktop-python/bin/python` and `./deps_store/desktop-python/bin/python -m pip`, as appropriate. Use `./.venv-demo/bin/python -m pip` for Demo-environment packages.
- Use `.venv-model-download` only for model downloads and `hf` checks. In an interactive terminal, `source .venv-model-download/bin/activate` in the same shell; in independent agent shell calls, use `./.venv-model-download/bin/python` or `./.venv-model-download/bin/hf` explicitly. It is not the Demo inference environment.
- Do not use bare `python`, `python3`, or `pip`, or fall back to a system/pyenv Python, for the project operations above. Shell activation does not persist across independent agent calls; use the explicit interpreter path unless activation and the command are in the same shell. Host Python is permitted only to bootstrap a missing virtual environment with `python3 -m venv`; use that environment's interpreter immediately afterward.

## PC release package gate

- The current scripts describe a developer-machine Demo, not a self-contained release package. A PC release must account for the selected pipeline's `.venv-demo` packages, any `deps_store/desktop-python` packages, FFmpeg and C/C++ runners, model availability, configuration, and required native libraries. If model weights are distributed separately, preflight must verify them before a task runs. Building with the host Python, or copying only `src/` and the shell scripts, is not sufficient.
- Run any Python packaging tool through the explicitly selected project environment interpreter, such as `./.venv-demo/bin/python -m <packager>`. Do not assume that activating a venv alone includes dependencies from the separate desktop Python environment, external executables, native libraries, or model weights. Define which assets the package contains and which an installer must provision and verify before calling it directly usable.
- Treat copied virtualenv and conda directories as potentially non-relocatable. Build or install them for the final package layout, or use a verified relocation process; inspect shebangs, dynamic-library paths, and absolute prefixes. Never silently depend on the developer machine's Python, PATH, Homebrew, existing model cache, or project checkout.
- Before declaring a PC package ready for external use, unpack or install the exact artifact in a clean target-architecture environment without the developer environments or network, then run its own preflight and a representative end-to-end audio task. Verify all three output documents, readback after restart, and clear failure for missing required assets. Record the tested OS/architecture, pipeline/configuration, package contents, and remaining limits. A successful build or import check alone does not pass this gate.

## Asset and runtime rules

- The user prefers to download model weights, large archives, Git repositories, and bulk runtime dependencies manually. Prepare exact versioned URLs, sizes, hashes, and target paths before handing off; do not start long downloads or overwrite existing assets as part of ordinary development. Read-only metadata checks and small compatibility probes are fine.
- Store models under `model_store/`, third-party source and packages under `deps_store/`, and user recordings/results only in their designated input/output paths. Do not commit downloaded assets or credentials.
- Implement `setup.sh`, `run_demo.sh`, and `evaluate.sh` to locate host tools from the project root and fail clearly when missing. They must not depend on the caller's `~/.zshrc`, current directory, or a prior `export PATH`. Android uses its own Termux tools; never run macOS binaries there. Formal audio processing must not download models or access cloud inference.
