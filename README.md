# delivgate-opus - PLE harness with a deliverable gate

Entry for the **Physical-Engineering's Last Exam** harness competition.
Harness: `serve.py` (agent loop, built on `taskbridge.py`) + `delivgate.py`
(deliverable gate and rescue). Target model: `google-cloud/claude-opus-5-5`.

## What it does

Pure-text agents often "finish" a task without ever writing the file the grader
reads. This harness adds an in-container deliverable gate:

1. **Plan** - parse the task instruction into a deliverable spec (absolute and
   relative paths, named files, output folders, zip archives), with path
   aliasing across `/filesystem`, `/app/files`, `/app`.
2. **Snapshot** - record baseline existence, size and mtime of every candidate
   before the model starts.
3. **Gate before finish** - when the model claims completion (or hits the turn
   limit), check every deliverable exists, changed since the baseline, and is
   parseable (zip / OOXML / pdf / py / json). If the model wrote loose files into
   the output folder, the gate rebuilds the archive itself.
4. **Rescue** - on failure the model gets extra tool turns with the exact FAIL
   list, until the gate passes or the time budget ends.

Around the gate the loop sends turn-budget warnings (turns 25/40/55/75), a
wrap-up request 240 s before the deadline, and retries transient API failures
(429/5xx/timeouts) with backoff. Task MCP servers are bridged through
`taskbridge.py`.

## Files

| File | Purpose |
|---|---|
| `serve.py` | WebSocket server: agent loop, tools, gate/rescue orchestration |
| `delivgate.py` | Deliverable spec parsing, snapshot, gate, rescue turn budget |
| `taskbridge.py` | Serve protocol v1 implementation (exec/read/write/http + MCP) |
| `submission.yaml` | Entry name, `model_api`, install and serve commands |
| `artifacts/` | Dev-set artifacts (29 tasks, exported by `eval/run.py`) |
| `LICENSE` | Apache-2.0 |

## Reproduce

```bash
cd ple                       # the competition kit repository
uv run python -m kit artifacts ../entry-merged
uv run python -m kit check ../entry-merged      # needs a model proxy for google-cloud/*
uv run python eval/run.py ../entry-merged       # runs the 29-task dev set
```

## Dev-set result (committed artifacts)

29 dev tasks: **14 usable / 10 empty / 5 missing**; combined local-grader reward
**2.727573**, mean over 29 tasks **0.094054**, **7 tasks nonzero** (best:
`data-hall-mep-routing` 0.900763). The artifacts are a best-per-task merge of
four dev harnesses and six provider models - see the Kaggle Writeup for the
model comparison and the failure analysis.
