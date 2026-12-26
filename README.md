# MCP-Pulse

A local trace explorer for MCP agents. Wrap a server, inspect its JSON-RPC exchanges, and replay a selected tool call. The wrapper can record offline while the dashboard is closed.

![Trace explorer displaying a SQL tool call with an unexpected dialect argument](docs/dashboard.png)

## Evaluation

On 180 synthetic workflows containing 528 tool calls, the hybrid detector caught 108 of 120 faulty workflows. It also raised 18 false alarms on 60 healthy workflows. The table reports whether each workflow triggered any alert.

| Detector | Precision | Recall | False-positive rate |
| --- | ---: | ---: | ---: |
| [Schema, loop and explicit error rules](docs/rules-summary.json) | 87.5% | 70% | 20% |
| [Rules with offline output checks](docs/offline-summary.json) | 88.9% | 80% | 20% |
| [Rules with Llama 3.2 3B](docs/ollama-summary.json) | 85.7% | 90% | 30% |

[Benchmark methodology and limitations](docs/benchmarks.md) · [Colab notebook](notebooks/MCP-Pulse-Colab.ipynb)

## Quickstart

From the extracted repository on macOS or Linux with Docker Compose v2 running, use these commands. The first build needs package registry access.

```sh
mkdir -p -m 700 "$HOME/.mcp-pulse"
docker compose up --build -d
docker compose ps
```

Open [the dashboard](http://localhost:3000). Select **Order status retry** to inspect the third identical refresh, **Revenue analysis** to see the undeclared SQL dialect, or **Product availability** for a clean run. Select a tool row and click **Replay Trace**. The demo server runs locally and returns a fresh response, including the original validation error for the bad SQL call. A new session appears in the sidebar.

Compose starts the API with `--seed`. Repeated starts preserve existing data. Demo durations, scores, and timestamps are illustrative. Stop with `docker compose down`. The trace database stays under your home directory.

## Offline mode (default)

No model or API key is needed. The wrapper and replay check for structured failure fields and common error prefixes in successful MCP results. They leave relevance scores blank. Empty lists can be valid and are not flagged automatically. Optional environment variable `PULSE_ALLOWED_TOOLS=orders.lookup,orders.refresh` flags other tools as OUT_OF_SCOPE without blocking them. This is an explicit policy, not a measure of intent. Set it on the wrapper and API separately. For the model-based judge, opt in using `PULSE_JUDGE=on`.

Run `sh verify.sh` to benchmark the baseline and offline modes and test SSE and Streamable HTTP with Docker, without downloading a model. Or run `python -m benchmarks.evaluate --offline` after native installation.

## Architecture

```text
 MCP client (stdin/stdout)
          |
          v
 mcp-pulse wrap <--------------> stdio server subprocess
          |             or  <--> MCP SDK <--> SSE / Streamable HTTP
          |
          +--> pair by direction + RPC id --> schema + loop checks
                         |                           |
                         |                     async judge
                         |                 offline rules or optional Ollama
                         v                           |
                  async write queue <----------------+
                         |
                         v
             SQLite WAL (sessions, spans, events)
                         |
                  FastAPI :8765  ----> replay target
                   REST + /ws
                         |
                         v
                 Next.js :3000
```

One wrapper lifetime is one session and one trace. The session forms the root of the waterfall. Requests and notifications are children. A request and its response share a span. MCP does not generally supply causal parents, so overlapping calls are shown at their measured offsets without inferring nesting. The API follows committed event IDs across processes. WebSocket messages contain the latest span snapshot or a session update. The dashboard refreshes from SQLite through REST on connection and after event bursts.

## Native setup

Use Python 3.11+ and Node 22. In one terminal, from the repository root:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
mcp-pulse serve --seed
```

In a second terminal run `cd dashboard && npm install && npm run dev`. Use port 3000. For a production build use `npm run build && npm start`. To populate an existing database separately run `python scripts/seed_demo.py` after the editable install. Omit `--seed` for a fresh empty database. No service is required for capture.

If using Compose for the UI, install only the Python package on the host to wrap a local server. Avoid running two APIs on the same port. Use native mode when sharing SQLite files across a virtualized mount causes locking errors.

### Connect an agent

Run `python -m demo_agent.client` in the activated environment for a complete SDK client interaction. To configure an existing MCP client, replace its command with the absolute path to the virtual environment's `mcp-pulse` and prepend `wrap`, `--` to the original command and arguments. Example:

```json
{
  "mcpServers": {
    "inventory": {
      "command": "mcp-pulse",
      "args": ["wrap", "--name", "Inventory", "--", "python", "-m", "demo_agent.server"]
    }
  }
}
```

Use these commands as stdio transports for a client. When invoked in a terminal, they wait for newline-delimited JSON-RPC on stdin.

```sh
mcp-pulse wrap -- python demo_server.py
mcp-pulse wrap --intent "Quote shipping" -- python -m demo_agent.server
mcp-pulse wrap --http http://127.0.0.1:8000/mcp
mcp-pulse wrap --sse http://127.0.0.1:8000/sse
```

Local stdio forwards raw lines, including whitespace and line terminators, and keeps diagnostics on stderr. Remote bridges use the official Python SDK to parse and serialize messages. The client side stays stdio. Remote byte counts cover serialized JSON-RPC, excluding HTTP headers and SSE framing. The bridge assumes an accessible unauthenticated endpoint.

### Evaluation

- **Loop** matches the tool name and recursively key-sorted JSON arguments across the previous 60 seconds in the same session. The third and later matching requests are flagged. Array order matters.
- **Schema** uses the input schemas observed in `tools/list`. Call list before use. Forbidden extra fields produce `HALLUCINATED_PARAM`. Type, required-field and other failures produce `SCHEMA_DRIFT`. Schemas allowing extra fields are respected. Validation is observational and does not block execution.
- **Semantic judge** sends tool name, arguments, response and intent to Ollama's chat API. Supply intent via `--intent` or `params._meta.user_intent` on a call. Without intent, the model evaluates tool fit only. A score below 0.5 triggers `LOW_RELEVANCE`. Apparent success with hidden errors or unexpectedly empty data can trigger `TOOL_FAILURE_SILENT`. Explicit errors show as `TOOL_ERROR`. Model judgments can be wrong.
- To use local inference, start Ollama and run `ollama pull llama3.2:3b`. An unavailable judge leaves the score unset. Deterministic checks continue. The wrapper waits up to 30 seconds for pending evaluations on exit. Remaining evaluations are marked timed out.

| Variable | Default or meaning |
| --- | --- |
| PULSE_DB | ~/.mcp-pulse/traces.db |
| PULSE_JUDGE | offline (default), on for Ollama, off for baseline rules only |
| PULSE_DRAIN_SECONDS | 30 |
| PULSE_JUDGE_TIMEOUT | 120 seconds per HTTP request |
| OLLAMA_HOST | http://127.0.0.1:11434 on host, http://host.docker.internal:11434 in Compose |
| OLLAMA_MODEL | llama3.2:3b, or set qwen2.5-coder:7b |
| PULSE_OPENAI_BASE_URL | Unset. Set a compatible base URL ending in /v1 to allow fallback |
| PULSE_OPENAI_MODEL | gpt-4o-mini |
| OPENAI_API_KEY | Optional bearer token for the fallback |

Set judge variables on the **wrapper** for live capture and on the **API** for replay. Enabling remote fallback can send complete tool payloads to that endpoint. The database contains unredacted inputs and outputs. Keep it private. The API is unauthenticated and intended only for loopback. Token counts approximate one token per four formatted JSON characters.

### Replay and API

Replay repeats one selected client tool call in a new server session. It does not restore state from earlier calls. Only the built-in fixture is enabled by default. Configure a trusted target per transport on the API process before replaying other sessions:

```sh
PULSE_REPLAY_STDIO='["python","-m","demo_agent.server"]' mcp-pulse serve
```

For remote targets set `PULSE_REPLAY_HTTP` or `PULSE_REPLAY_SSE` to the server URL. Each setting applies to **all** captured sessions of that transport. Check the target before confirming, especially for tools with side effects. Remote replay uses the SDK's tool name and arguments. Stdio replay negotiates initialization and lists tools before resending the request with a fresh ID. Commands are never loaded from trace data.

- GET /sessions lists newest sessions first.
- GET /sessions/{id} returns ordered span snapshots.
- POST /replay/{span_id} requires the X-Pulse-Replay header with value confirm.
- ws://localhost:8765/ws sends ready and update messages.

## Run the checks

After native installation, run these commands from the repository root.

```sh
python -m unittest -v
python -m benchmarks.bench_proxy
python -m benchmarks.evaluate
python -m benchmarks.evaluate --offline
python -m benchmarks.live --transports
```

For the complete suite including Chromium and model inference, open the [notebook](notebooks/MCP-Pulse-Colab.ipynb) in a hosted Colab runtime and select **Runtime → Run all**. It includes a self-contained source snapshot. Changes to the repository do not update that snapshot automatically.

The [benchmark guide](docs/benchmarks.md) covers the optional model download, standalone tests, timing methodology and published results.
