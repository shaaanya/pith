# Backends: capabilities and task routing

A backend declares what it can do with a `Capabilities` record (`providers/ports.py`). The registry uses
it so an unsupported use is detected up front instead of failing at call time.

| Field | Meaning | Set by |
|---|---|---|
| `text` | Can generate text (chat/completion) | always for `openai_compat`, `anthropic`, `heuristic`, `cli` |
| `json_mode` | Server supports schema-constrained JSON output | declared in config (`capabilities = ["json_mode"]`); the heuristic backend reports it |
| `vision` | Can describe images | declared in config on `openai_compat` (chat message with base64 `image_url` parts; UNVERIFIED against a real vision model). No other backend implements it |
| `embeddings` | Can embed text | `openai_compat` when `embed_model` is set |
| `rerank` | Can rerank documents | declared in config on `openai_compat` (Jina/Cohere-style `POST /rerank`; UNVERIFIED against a real server). No other backend implements it |
| `transcribe` | Speech to text | `transcribe_cpp` (see [Transcription](#transcription)); `openai_compat` when declared |
| `ocr` | Image to text | `tesseract` only; declaring `ocr` on `openai_compat` or `cli` is a config error (use `vision` to describe images) |
| `context_window` | Tokens (default 8192) used to size prompts and decide on map-reduce. Match the server's real context: Ollama's `/v1` endpoint truncated a default-sized batch to 4096 prompt tokens without an error, so an Ollama backend should set `context_window = 4096` (or raise the server's context) | `context_window` in config |

## Tasks

A task name selects a chain of backends. The task names are exactly:

| Task | Needs capability | Used by |
|---|---|---|
| `distill` | `text` | distillation |
| `classify` | `text` | accepted and routed like any text task and listed by `doctor`/`egress`, but no pipeline stage calls it yet |
| `embed` | `embeddings` | embedding index, hybrid search, near-duplicate detection |
| `rerank` | `rerank` | optional search rerank |
| `transcribe` | `transcribe` | media extractor |
| `describe` | `vision` | image and video-frame description |
| `ocr` | `ocr` | image extractor |
| `answer` | `text` | `ask` |

## Resolution rules (`providers/registry.py`)

- `[tasks] <task> = ["a", "b:model"]` is an ordered fallback list. `name:model` overrides the `model` key
  of backend `name` for that route.
- A task with no `[tasks]` entry uses every configured backend in config order.
- A backend is in a task's chain only if it declares the capability the task needs AND really has the
  method that serves it (`generate`, `embed`, `rerank`, `transcribe`, `read` for `ocr`, `describe`).
- A declared capability that the backend type cannot serve fails when the config is loaded (for example
  `ocr` or `embeddings` without `embed_model` on `openai_compat`, anything but `text`/`json_mode` on `cli`).
- For text tasks the `heuristic` backend is always appended last (and moved there if configured earlier),
  and one is created automatically if none is configured.
- Remote backends (`locality = "remote"`) are filtered out of every chain unless `[privacy] allow_remote =
  true`; each skip is recorded and shown by `doctor`. Asking for a remote backend explicitly while blocked
  raises `RemoteBlocked`.
- Unknown backend names in `[tasks]` or unknown `type` values fail when the config is loaded.
- `ask` uses the `answer` chain minus `heuristic`.

## Transcription

The `transcribe_cpp` backend runs [Cohere Transcribe 2 Nano](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano)
(Apache-2.0) on [transcribe.cpp](https://github.com/handy-computer/transcribe.cpp) (MIT), on your machine. The runtime
installs with Pith; you also need `ffmpeg` and the model file (about 320 MB), downloaded once:

```bash
uvx --from huggingface_hub hf download handy-computer/cohere-transcribe-2.0-nano-gguf \
  cohere-transcribe-2.0-nano-Q4_K_M.gguf --revision e964315c3683c5c767418452ccce0819f455ac11 \
  --local-dir ~/.cache/pith
```

```toml
[backends.stt]
type = "transcribe_cpp"
model_path = "~/.cache/pith/cohere-transcribe-2.0-nano-Q4_K_M.gguf"

[tasks]
transcribe = ["stt"]
```

It transcribes **English only**. Each file runs in its own short-lived process, so no model stays in memory.
The first run after an install is slower while the GPU kernels compile.

## Subscription models

Besides a server URL or an API key, Pith can use your Claude, Codex or Google (Antigravity) subscription. The vendor's own CLI
runs as a `cli` backend inside a [Docker Sandbox](https://docs.docker.com/ai/sandboxes/get-started/), and
you sign in there once. Pith never reads or stores the login. `sbx` is needed only for these backends.
The sandboxed commands below are UNVERIFIED: they are covered by tests with a stubbed `sbx`, not by a recorded live run.

    sbx create --name pith-claude claude     # no folder argument: none of your files are mounted
    sbx run --name pith-claude               # sign in, then exit

    sbx create --name pith-codex codex
    sbx exec -it pith-codex codex login --device-auth

    sbx create --name pith-antigravity "docker.io/sbx/antigravity:latest"
    sbx run --name pith-antigravity          # sign in, then exit

Then copy the `claude_sub`, `codex_sub` or `antigravity_sub` block from [config.sample.toml](../config.sample.toml), set a
model, and route a task to it.

- Pith, your files and your database stay on your machine. The text being processed goes to the vendor,
  so these backends are `remote` and need `[privacy] allow_remote = true`.
- Text tasks only. Embeddings, OCR and transcription need a local backend.
- Pick a small model: it is enough for these tasks and uses less of your plan's quota.
- The sandbox login can expire or fail to persist; sign in again. Until then items fall back to the next
  backend in the chain.

### Adding another CLI

Any command-line model tool that Docker Sandboxes can run may be added to your config file. It then
appears next to the built-in vendors. The dashboard cannot create or change these definitions.

    [subscriptions.mycli]                       # its sandbox is pith-mycli
    command = ["mycli", "--model", "{model}"]   # `{model}` is required
    setup = ["sbx create --name pith-mycli shell"]  # one-time commands to show
    prompt_via = "stdin"                        # or "arg": the prompt is appended as the last argument
    context_window = 32000

Switch off the tool's own file, shell and web access if it has flags for that. The sandbox keeps it away
from your files, but not away from its own login.

## Detection

`pith doctor` reports each backend's declared capabilities and, for local `openai_compat` servers,
probes reachability and the embeddings endpoint with canned strings (3 s timeout). It does not probe JSON
mode, does not contact remote backends, and never executes `cli` backends: it checks the command is on
PATH and, for `sbx exec` commands, that the named sandbox exists (the sign-in is not checked). Capabilities are declared in config and only embeddings are probed; a declaration that the server
does not honour (a model without vision, a server without `/rerank`) is found at call time: a failed
`rerank` is skipped with a warning, a failed `describe` fails the item.
