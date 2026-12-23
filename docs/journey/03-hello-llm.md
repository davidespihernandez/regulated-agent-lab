# Step 3: Hello, LLM

Goal: understand what an LLM call really is, before adding RAG or agents on top.

Code: [`core/llm.py`](../../core/llm.py) (a ~50 line client) and
[`steps/03_hello_llm.py`](../../steps/03_hello_llm.py) (four experiments).

```bash
python3 steps/03_hello_llm.py        # no dependencies to install
```

## Why the standard library only?

An LLM call is just an HTTP POST with JSON to `http://localhost:11434/api/chat`. Using `urllib`
instead of an SDK keeps that visible. Later steps may add libraries, but each one will be added for a
reason we can explain.

The request:

```json
{
  "model": "qwen3:8b",
  "messages": [{"role": "user", "content": "..."}],
  "stream": false,
  "think": false,
  "options": {"temperature": 0, "num_predict": 100}
}
```

## What each experiment teaches

### 1. A plain call and its numbers

The response carries more than text. Ollama reports, among others:

| Field | Meaning |
|---|---|
| `prompt_eval_count` | Tokens in the input (prompt + history) |
| `eval_count` | Tokens the model generated |
| `eval_duration` | Time spent generating (nanoseconds) |
| `load_duration` | Time spent loading the weights into memory |

Speed is `eval_count / eval_duration`. Typical result on an M5 Pro with `qwen3:8b`:
**~50 tokens/second** for generation.

`load_s` is ~0 when the model is already in memory. To see the cold-start cost, unload it first
(`ollama stop qwen3:8b`) and run again.

### 2. Streaming

With `"stream": true` the server sends one JSON line per chunk (about one token). The model still
generates one token at a time; streaming just shows them as they appear. The time to the first
visible text (~0.03 s here) is what users perceive as "responsiveness".

### 3. Temperature

The model produces a probability for every possible next token; temperature controls how a token is
picked from that distribution.

| Temperature | Behaviour | Use |
|---|---|---|
| 0 | Almost always the most likely token | Tool calls, extraction, evals |
| ~0.7-1.2 | More varied | Brainstorming, creative text |

Observed output for "name for a clinic app":

```
temperature=0    HealHub / HealHub / HealHub
temperature=1.2  HealthHub Connect / MediFlow / HealthHubMD
```

**Caveat we observed:** even at `temperature=0`, experiments 1 and 2 returned slightly different
sentences for the same prompt. Floating point maths on a GPU is not perfectly reproducible, so
"deterministic" means "very stable", not "identical". Evals later in this lab must account for that
(run several times, use checks that tolerate wording changes).

### 4. No memory

The model is stateless. Asked "Which resource type did I say was my favourite?" with no history, it
cannot answer. With the earlier messages resent, it answers `Observation`. A chat or an agent is
therefore a program that **keeps the message list and sends it all every time**. This is also why
long conversations cost more tokens: the whole history is re-read on each call.

## Qwen3 and "thinking"

Qwen3 is a reasoning model: by default it first writes an internal chain of thought and then the
answer. That is useful for hard problems but slow and noisy for simple ones. We pass `"think": false`
to skip it. Later we will test whether turning it on improves tool selection enough to justify the
extra tokens.

## Takeaways

- An LLM call is JSON in, JSON out. The model keeps no state.
- Tokens are the unit of cost, speed and context size.
- Temperature trades repeatability for variety; use low values for agents.
- "Deterministic" is approximate: design evals accordingly.
