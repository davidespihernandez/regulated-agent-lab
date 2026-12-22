"""Minimal client for the Ollama HTTP API (standard library only).

Ollama exposes POST /api/chat. We send JSON and get JSON back, nothing more.
Keeping this client tiny makes it obvious what an "LLM call" really is.
"""

import json
import os
import urllib.request
from collections.abc import Iterator

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
DEFAULT_MODEL = os.environ.get("LAB_MODEL", "qwen3:8b")  # export LAB_MODEL=gpt-oss:20b to switch


def _post(path: str, payload: dict, timeout: float = 300):
    req = urllib.request.Request(
        OLLAMA_URL + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    return urllib.request.urlopen(req, timeout=timeout)


def chat(
    messages: list[dict],
    model: str = DEFAULT_MODEL,
    think: bool = False,
    tools: list[dict] | None = None,
    format: str | dict | None = None,
    timeout: float = 300,
    **options,
) -> dict:
    """One request, one complete answer.

    `options` are model settings such as temperature, seed or num_predict
    (the maximum number of tokens to generate).
    `think=False` turns off Qwen3's "reasoning" phase so we see only the answer.
    `tools` is the catalogue of functions the model may ask us to run (step 6). The model never runs
    them: it can answer with `message["tool_calls"]`, and our code executes them.
    `format="json"` (or a JSON schema) makes Ollama constrain the output to valid JSON (step 14, the planner).
    `timeout` is the most seconds to wait for the answer (step 20). The reply is not streamed, so nothing
    arrives before it is complete and this is, in practice, a limit on the whole call. When it runs out,
    `TimeoutError` is raised (a kind of `OSError`).
    """
    payload = {"model": model, "messages": messages, "stream": False, "think": think, "options": options}
    if tools:
        payload["tools"] = tools
    if format:
        payload["format"] = format
    with _post("/api/chat", payload, timeout) as resp:
        return json.load(resp)


def chat_stream(messages: list[dict], model: str = DEFAULT_MODEL, think: bool = False, **options) -> Iterator[dict]:
    """Same request, but the server sends one JSON line per generated chunk (about one token each)."""
    payload = {"model": model, "messages": messages, "stream": True, "think": think, "options": options}
    with _post("/api/chat", payload) as resp:
        for line in resp:
            if line.strip():
                yield json.loads(line)


EMBED_MODEL = os.environ.get("LAB_EMBED_MODEL", "nomic-embed-text")


def embed(texts: list[str], model: str = EMBED_MODEL) -> list[list[float]]:
    """Turn texts into vectors (embeddings). Texts with similar meaning get nearby vectors.

    Ollama's /api/embed accepts a list, so we can embed a whole batch in one request.
    """
    with _post("/api/embed", {"model": model, "input": texts}) as resp:
        return json.load(resp)["embeddings"]


def stats(response: dict) -> dict:
    """Turn Ollama's timing fields (nanoseconds) into readable numbers."""
    ns = 1e9
    gen_s = response.get("eval_duration", 0) / ns
    return {
        "prompt_tokens": response.get("prompt_eval_count", 0),
        "generated_tokens": response.get("eval_count", 0),
        "load_s": round(response.get("load_duration", 0) / ns, 2),
        "total_s": round(response.get("total_duration", 0) / ns, 2),
        "tokens_per_s": round(response.get("eval_count", 0) / gen_s, 1) if gen_s else None,
    }
