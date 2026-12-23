# Step 5: RAG over the FHIR specification

Goal: give the model the right pages of the FHIR specification at question time, instead of trusting
what it remembers from training.

Code: [`core/rag.py`](../../core/rag.py) and three scripts in [`steps/`](../../steps):
`05a_download_spec.py`, `05b_build_index.py`, `05c_ask.py`.

## Why RAG

An LLM answers from patterns learned in training. For a precise, versioned standard like FHIR that
means plausible but sometimes wrong details (we will see examples below). **Retrieval-Augmented
Generation** fixes the input rather than the model:

1. **Index once**: split the documents into chunks, turn each chunk into a vector, store them.
2. **At question time**: turn the question into a vector, fetch the closest chunks, paste them into
   the prompt, and tell the model to answer from them and cite them.

## The ideas, in order

**Embeddings.** An embedding model (here `nomic-embed-text`, served by Ollama at `/api/embed`) maps a
text to a list of 768 numbers so that texts with similar *meaning* end up close together. The
distance we use is **cosine distance**: 0 means identical direction, larger means less related.
Note the model was trained with a task prefix, so documents are embedded with `search_document: `
and questions with `search_query: `. Forgetting this silently degrades retrieval.

**Chunking.** We cannot embed a whole page: the vector would be a blurry average. We split each page
by headings and pack lines into chunks of at most 1,200 characters, and we prepend
`Page > Section` to every chunk so it still makes sense on its own. Too big: unfocused. Too small:
no context. There is no perfect size, which is why the eval step (8) matters.

**Two kinds of source.**
- The narrative pages (`patient.html`, `search.html`, `http.html`...): HTML → text. Only the content
  `<div id="segment-content">` is kept, and code samples are skipped as noise.
- `search-parameters.json`: FHIR publishes every search parameter as structured data, so each one
  becomes a precise one-paragraph chunk. Structured sources beat scraped HTML whenever they exist.

**Vector store.** Chroma keeps text, vectors and metadata (source URL, section) in `.chroma/`.
We compute the embeddings ourselves (with Ollama) so nothing is downloaded behind our back, and we
disable Chroma's telemetry so nothing leaves the machine.

Result for 10 sources: **549 chunks**, average 815 characters, embedded in ~7 seconds.

## Reproduce

```bash
ollama pull nomic-embed-text                 # embedding model, ~270 MB
uv add chromadb                              # vector database (already in pyproject.toml / uv.lock)
uv run python steps/05a_download_spec.py     # FHIR R4 pages (CC0 licence) -> data/fhir-spec/
uv run python steps/05b_build_index.py       # chunk + embed + store -> .chroma/
uv run python steps/05c_ask.py               # three questions, with and without RAG
uv run python steps/05c_ask.py "your own question"
```

Environment gotchas we hit:

- **Credential proxy / corporate TLS**: if `HTTPS_PROXY` and `SSL_CERT_FILE` point to a local proxy
  CA, `uv` fails with `UnknownIssuer`. Run it as
  `env -u HTTPS_PROXY -u SSL_CERT_FILE -u REQUESTS_CA_BUNDLE -u NODE_EXTRA_CA_CERTS uv add chromadb`.
- **python.org Python has no system certificates**: `urllib` fails with `CERTIFICATE_VERIFY_FAILED`
  while `curl` works. That is why `05a` downloads with `curl`.
- **Context window**: Ollama truncates prompts that exceed `num_ctx`. `05c` sets `num_ctx=8192` so the
  retrieved chunks are not silently cut.

## What we measured (qwen3:8b, temperature 0)

| Question | Without RAG | With RAG | Verdict |
|---|---|---|---|
| Search parameter for the Observation date + prefixes | Right parameter (`date`), wrong prefixes (`>`, `<`, `:`) | Wrong parameter (`effective`), right-ish prefixes (`eq ne gt lt ge le`, missing `sa eb ap`) | **Mixed** |
| Next page of results | Invented `_offset`, `_page` | Same invention, with a citation | **Retrieval miss** |
| Observations of a patient, newest first | Answered with SQL | `patient` and `date` right, but `_sort=date:desc` | **Almost** |

The correct answers, from the spec: the parameter is **`date`** (its FHIRPath expression is
`Observation.effective`, which the model mixed up); prefixes are `eq ne gt lt ge le sa eb ap`; paging
is done by following the `Bundle.link` whose relation is **`next`**; descending sort is
**`_sort=-date`**.

## Lessons (these shape the rest of the lab)

1. **Retrieval is the bottleneck, not the model.** For "next page", the right chunk (`Page Count`) was
   ranked 17th and we only pass the top 4. For sorting, the right chunk existed in the index but
   ranked below 60 for the full question, while the short query `sort search results` returned it
   first. A long question mixes several intents ("list", "observations", "one patient", "newest
   first") and its single vector is dominated by the main nouns.
2. **A citation is not proof.** The model cited `[4]` for `_sort=date:desc`, but chunk 4 does not
   say that. It filled a gap from memory and made it look sourced. Citations must be checked.
3. **RAG can make things worse.** The model read `Observation.effective` in the FHIRPath expression
   and answered `effective`. Small models over-trust whatever is in the context.
4. **Fix ideas, in order of cost:** let the model search several times with short focused queries
   (that is what an agent does, step 7); retrieve more and re-rank; combine vector search with
   keyword search; try other embedding models. We will compare them with numbers in step 8, measuring
   *retrieval* (was the right chunk found?) separately from *answers* (was the result right?).
5. **For API questions the live system is the ultimate source of truth.** In step 6 the agent can run
   its query against the FHIR server and see whether it works, instead of trusting the text.
