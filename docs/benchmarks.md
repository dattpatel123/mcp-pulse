# Reproducing the evaluation

## Detection quality

The [fixture generator](../benchmarks/evaluate.py) creates 15 scenarios in each of 12 domains. Inputs are synthetic JSON-RPC exchanges with simulated timestamps. Each workflow starts with tool discovery and a lookup. Expected labels are separate from model inputs. After the recorder closes, the benchmark reads the stored span alerts from temporary SQLite.

A workflow is a positive prediction if any of its spans raised an alert. A faulty workflow with the wrong alert still counts as detected in this binary measure. The per-class scores in the JSON summaries show which specific labels were correct.

| Configuration | True positives | False positives | True negatives | False negatives |
| --- | ---: | ---: | ---: | ---: |
| [Base rules](rules-summary.json) | 84 | 12 | 48 | 36 |
| [Offline](offline-summary.json) | 96 | 12 | 48 | 24 |
| [Ollama](ollama-summary.json) | 108 | 18 | 42 | 12 |

All modes missed 12 slow retry loops and flagged 12 legitimate polling workflows. Adding Llama 3.2 3B to base rules caught all 12 hidden errors and all 12 irrelevant calls but also flagged six healthy workflows with permitted optional fields. Precision for the silent-failure and low-relevance labels was 34.3% and 22.2% respectively. The fixture patterns repeat and were visible during development. Production performance may differ.

## Stdio latency

The [latency benchmark](../benchmarks/bench_proxy.py) starts each process separately, warms up with 50 echo calls, then times 1,000 sequential calls per path. It pairs samples by index and calculates percentiles of the differences. SQLite and base rules run during capture. Model inference and process startup are excluded.

| Colab run, milliseconds | p50 | p95 | p99 |
| --- | ---: | ---: | ---: |
| Direct | 0.0482 | 0.0647 | 0.0825 |
| Wrapped | 0.5154 | 0.8678 | 1.1371 |
| Added latency | 0.4678 | 0.8212 | 1.0921 |

[Raw timings](latency.txt) · [Run status](status.json) · [Transport probes](transports.json) · [Native model probe](live.json)

## Live checks

The published numbers come from a hosted Colab run. The [notebook](../notebooks/MCP-Pulse-Colab.ipynb) runs the project inside a temporary VM and downloads Ollama and its model there. It also tests the OpenAI-compatible route against the same model. A passed model probe requires valid scores. Classification errors appear in the per-label results.

For local Docker checks, run `sh verify.sh` without a model. Run `sh verify.sh --full` to download the model locally and evaluate all 528 tool calls. Docker keeps the model cache. Generated results go under the ignored results directory. A failed run can leave earlier files in place, so check exit codes.

With a native editable install, an existing Ollama server and llama3.2:3b available, run:

```sh
python -m benchmarks.live
python -m benchmarks.evaluate --ollama
```

For the browser test, start the dashboard and API on ports 3000 and 8765 with a fresh, seeded demo database. The test confirms replay of the demo SQL call and creates one new demo session.

```sh
python -m pip install playwright
python -m playwright install chromium
python -m benchmarks.browser_check
```
