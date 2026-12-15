# regulated-agent-lab

A hands-on learning lab for building **AI agents that run entirely on your own machine**, aimed at
regulated industries (healthcare, banking) where data cannot be sent to a third-party model API.

Each industry folder is a small, complete example: a **RAG** pipeline (retrieval over public
documents), **tools** (calls to a real local API), an **agent loop** written in plain Python, and an
**evaluation harness** that compares several open-weight LLMs on the same task so you can answer:
*which local model is good enough for this use case?*

The goal is educational. Every step explains **what** we do and **why**, and every step can be
reproduced from this repository.

## Principles

- **Local first.** Everything runs on a laptop: models (Ollama), vector store (Chroma), APIs (Docker).
- **Synthetic or public data only.** No real patient or customer data, ever.
- **Plain Python, no agent framework.** You see every piece of the loop. Frameworks come later, if at all.
- **Measure, don't guess.** Questions with known answers; models are compared with numbers.

## Repository layout

```
core/                      shared building blocks (LLM client, RAG, agent loop, eval harness)
steps/                     runnable scripts, one per learning step
docs/                      step-by-step notes explaining each concept
industries/
  healthcare-fhir/         FHIR developer assistant (first example)
```

Planned next: `industries/banking-compliance/` (API compliance reviewer).

## Prerequisites

| Tool | Why | Install (macOS) |
|---|---|---|
| [Ollama](https://ollama.com) | Runs open-weight LLMs locally and serves an HTTP API | `brew install ollama` |
| [uv](https://docs.astral.sh/uv/) | Fast Python environment and dependency manager | `brew install uv` |
| Docker | Runs the local FHIR server | Docker Desktop |

Start the Ollama server (keeps running in the background):

```bash
brew services start ollama
curl http://localhost:11434/api/version   # should print a version
```

Install the Python dependencies (from step 5 on) and run scripts through `uv`:

```bash
uv sync
uv run python steps/05c_ask.py
```

Hardware used while writing this lab: Apple Silicon, 48 GB unified memory. Models up to ~30B
parameters (4-bit quantised) fit comfortably; with 16 GB stick to 7-8B models.

## Steps

| # | Step | Notes |
|---|---|---|
| 1 | Install tools and start Ollama | [docs/01-ollama.md](docs/01-ollama.md) |
| 2 | Repository skeleton | this commit |
| 3 | "Hello, LLM": call a local model, see tokens and speed | [docs/03-hello-llm.md](docs/03-hello-llm.md), `python3 steps/03_hello_llm.py` |
| 4 | Local FHIR server with synthetic patients | [docs/04-fhir-server.md](docs/04-fhir-server.md), `python3 steps/04_load_fhir.py` |
| 5 | RAG over the FHIR specification | [docs/05-rag.md](docs/05-rag.md), `steps/05a`-`05c` |
| 6 | Tools: the model asks, our code runs (read-only FHIR search + spec search) | [docs/06-tools.md](docs/06-tools.md), `steps/06_tools.py` |
| 7 | The agent loop: decide, call a tool, observe, repeat, or abstain | [docs/07-agent-loop.md](docs/07-agent-loop.md), `core/agent.py`, `steps/07_agent.py` |
| 8 | Evals and model comparison (correct / abstained / WRONG, retrieval measured separately) | [docs/08-evals.md](docs/08-evals.md), `core/evals.py`, `steps/08_evals.py` |
| 9 | Optional: Astro packaging, Bedrock comparison, Postman | _coming_ |

See [industries/healthcare-fhir/README.md](industries/healthcare-fhir/README.md) for the first example.
