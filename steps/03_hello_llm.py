"""Step 3: Hello, LLM.

Four small experiments that show what an LLM call really is:
  1. a plain request and the numbers Ollama reports (tokens, speed)
  2. streaming: tokens arrive one by one
  3. temperature: the same prompt, deterministic vs creative
  4. statelessness: the model remembers nothing unless we resend the history

Run from the repo root:  python3 steps/03_hello_llm.py
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.llm import DEFAULT_MODEL, chat, chat_stream, stats  # noqa: E402

PROMPT = [{"role": "user", "content": "In one sentence, what is FHIR in healthcare?"}]


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def experiment_1_plain_call() -> None:
    section(f"1. Plain call ({DEFAULT_MODEL})")
    r = chat(PROMPT, temperature=0, num_predict=100)
    print(r["message"]["content"])
    print("stats:", stats(r))
    print("Note load_s: the first call after a pause includes loading the weights into memory.")


def experiment_2_streaming() -> None:
    section("2. Streaming: one chunk per token")
    start = time.perf_counter()
    first = None
    chunks = 0
    for part in chat_stream(PROMPT, temperature=0, num_predict=100):
        text = part["message"]["content"]
        if text and first is None:
            first = time.perf_counter() - start
        chunks += 1
        print(text, end="", flush=True)
    print(f"\n{chunks} chunks, first visible text after {first:.2f}s")


def experiment_3_temperature() -> None:
    section("3. Temperature: 0 vs 1.2 (three runs each)")
    prompt = [{"role": "user", "content": "Give me a name for a clinic app. Answer with the name only."}]
    for temp in (0, 1.2):
        print(f"\ntemperature={temp}")
        for i in range(3):
            r = chat(prompt, temperature=temp, num_predict=20)
            print(f"  run {i + 1}: {r['message']['content'].strip()}")


def experiment_4_no_memory() -> None:
    section("4. The model has no memory: we resend the history")
    history = [{"role": "user", "content": "My favourite resource type in FHIR is Observation. Just say OK."}]
    r = chat(history, temperature=0, num_predict=20)
    history.append(r["message"])
    question = {"role": "user", "content": "Which resource type did I say was my favourite?"}

    alone = chat([question], temperature=0, num_predict=40)
    print("Without history:", alone["message"]["content"].strip())

    with_history = chat(history + [question], temperature=0, num_predict=40)
    print("With history:   ", with_history["message"]["content"].strip())


if __name__ == "__main__":
    experiment_1_plain_call()
    experiment_2_streaming()
    experiment_3_temperature()
    experiment_4_no_memory()
