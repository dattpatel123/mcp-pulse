"""Conservative local checks. No request to an inference service."""
import json
import re

FAILURE = re.compile(r"^(?:error\s*:|failed to\s+|permission denied\b|access denied\b|exception\s*:|request timed out\b)", re.I)


def failure(value):
    if isinstance(value, str):
        value = value.strip()
        if FAILURE.match(value):
            return True
        if value.startswith("{"):
            try:
                value = json.loads(value)
            except (ValueError, RecursionError):
                return False
    return isinstance(value, dict) and (
        bool(value.get("error")) or value.get("success") is False
        or value.get("ok") is False or value.get("status") in ("error", "failed")
    )


def inspect_output(span, allowed):
    alerts = span["alerts"]
    span["judge"] = "Offline rules"
    if allowed and span["name"] not in allowed:
        alerts["OUT_OF_SCOPE"] = f"{span['name']} is outside the configured tool list."
    result = span["response"].get("result")
    if "TOOL_ERROR" in alerts or not isinstance(result, dict):
        return
    blocks = result.get("content")
    texts = [b.get("text") for b in blocks if isinstance(b, dict)] if isinstance(blocks, list) else []
    if any(failure(v) for v in [result, result.get("structuredContent"), *texts]):
        alerts["TOOL_FAILURE_SILENT"] = "The response indicates failure despite no explicit MCP error."
