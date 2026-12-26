#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p results
compose_eval() { docker compose -f compose.eval.yml "$@"; }
compose_eval build checks
compose_eval run --rm checks benchmarks.evaluate
trap 'compose_eval down' EXIT
compose_eval run --rm checks benchmarks.evaluate --offline
compose_eval run --rm checks benchmarks.live --transports
case "${1:-}" in
    --full|--ollama) ;;
    *) exit 0 ;;
esac
compose_eval up --wait -d model
compose_eval exec -T model ollama pull "${OLLAMA_MODEL:-llama3.2:3b}" || echo "Model pull failed. Running both probes anyway."
compose_eval run --rm checks benchmarks.live
if [ "${1:-}" = "--full" ]; then
    compose_eval run --rm checks benchmarks.evaluate --ollama
fi
