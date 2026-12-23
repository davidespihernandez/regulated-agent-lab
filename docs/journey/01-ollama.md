# Step 1: Ollama, the local model server

## What it is

Ollama is a program that **downloads, stores and runs open-weight LLMs** on your machine and exposes
them through an **HTTP API on `localhost:11434`**. You can think of it as "Docker for models":
`pull` a model, `run` it, and talk to it over a standard interface.

Under the hood it uses [llama.cpp](https://github.com/ggml-org/llama.cpp), an inference engine that
reads model files in **GGUF** format and, on Apple Silicon, runs them on the GPU through Metal.

## What happens when you start it

`brew services start ollama` launches a background server (a daemon). It does nothing until a request
arrives. On the first request for a model it:

1. reads the GGUF file from `~/.ollama/models` into (unified) memory,
2. keeps it loaded for a few minutes after the last request (`keep_alive`), then unloads it,
3. generates text token by token and streams it back.

Check what is loaded: `ollama ps`. Check what is downloaded: `ollama list`.

## Why we use it in this lab

- **Data never leaves the machine**: essential for regulated industries.
- **One API for many models**: changing the `model` field is enough to compare Qwen, Mistral, Gemma...
- **OpenAI-compatible endpoint** (`/v1/chat/completions`): the same client code can later point to
  other servers (vLLM, Bedrock-compatible gateways) by changing a base URL.
- **Also serves embeddings** (`/api/embed`), which the RAG step needs.

## Useful commands

```bash
ollama pull <model>      # download a model
ollama run <model>       # chat in the terminal
ollama list              # downloaded models
ollama ps                # models currently loaded in memory
ollama rm <model>        # delete a model
```

## Main API endpoints

| Endpoint | Purpose |
|---|---|
| `POST /api/chat` | Chat with a model (native API, supports tools) |
| `POST /api/generate` | Plain text completion |
| `POST /api/embed` | Turn text into vectors (for RAG) |
| `POST /v1/chat/completions` | Same as chat, OpenAI-compatible |

## Limits to keep in mind

- Models that fit a laptop are small; they pick tools and follow long instructions less reliably
  than large hosted models. Measuring that gap is part of this lab.
- Not every model supports tool calling. Check the model page on ollama.com for the "tools" tag.
- Models are large (4-20 GB each). Remove the ones you stop using.
