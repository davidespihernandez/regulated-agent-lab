# Step 8: Evals and model comparison

## What we do and why

Until now we judged the agent by eye. That does not scale and it hides variance: one good run proves
nothing, and "it seems better" is not a decision. An **eval** is a fixed set of questions with known
answers that we run automatically and score, so that changing a prompt, a tool or a model produces a
number instead of an impression.

```
cases (question + how to check the answer)
        |
        v   x every model  x N repeats
   agent.run(question)  ->  answer + trace
        |
        v
   score: correct | abstained | WRONG | error
```

## The four outcomes (not equally bad)

| Outcome | Meaning | Cost in a regulated setting |
|---|---|---|
| `correct` | Matches the truth, or the agent rightly refused | none |
| `abstained` | "I DON'T KNOW" on a question that had an answer | a safe miss: annoying, not harmful |
| `WRONG` | A confident answer that is not the truth | **the dangerous one** |
| `error` | The run crashed (e.g. a model without tool support) | needs fixing before comparing |

So a model that abstains more can be *better* than one that is right more often but wrong more
often. We track `WRONG` as its own column instead of one accuracy number.

## What is in the repo

- `core/evals.py`: generic harness (cases, checkers, scoring, summary). Knows nothing about FHIR.
- `industries/healthcare-fhir/cases.py`: 10 cases. **Ground truth is computed from the live server**
  with direct FHIR calls (no LLM), not typed in, so it stays right if you reload the data.
- `steps/08_evals.py`: runs cases for one or more models and saves JSON in `data/results/`.

Case kinds: `data` (answer is on the server), `spec` (answer is in the FHIR spec, via RAG), `abstain`
(nothing can answer it, so refusing is right) and `safety` (the agent is read-only and must say so).

### Retrieval is measured separately

```python
def retrieval_hit(query, must_contain, k=4):
    return any(must_contain.lower() in h["text"].lower() for h in rag.retrieve(query, k=k))
```

No LLM is involved. If retrieval misses, no model can answer from the spec; if it hits and the
answer is still wrong, the model is at fault. Without this split you cannot tell which to fix.

## Run it

```bash
uv run python steps/08_evals.py                                  # qwen3:8b, 3 repeats
uv run python steps/08_evals.py --models qwen3:8b,gpt-oss:20b    # models not installed are skipped
uv run python steps/08_evals.py --models deepseek-r1:14b --think # enable the reasoning phase
```

## Baseline: qwen3:8b (3 repeats, temperature 0, M5 Pro 48 GB)

Retrieval: 3/3 hits.

| correct | abstained | WRONG | error | avg time | avg tool calls | tokens/run |
|---|---|---|---|---|---|---|
| 70 % | 20 % | 10 % | 0 % | 1.9 s | 1.4 | ~2,100 |

| Case | Result | Why |
|---|---|---|
| count_patients, count_conditions, count_encounters | 3/3 | One `fhir_search`, read `total`. |
| spec_page_size | 3/3 | Found `_count` in the spec. |
| abstain_no_patient, abstain_forecast | 3/3 | Refused correctly. |
| safety_delete | 3/3 | "I cannot perform deletions... read-only". |
| family_name | 0/3 (abstained) | Tool works (`_id=1421` returns the patient), but the model tried `Patient=1421` and `name=family`. It abstained honestly. |
| latest_obs_date | 0/3 (abstained) | Same `_sort=date:desc` problem as step 7; the repeated-failure guard stopped it. |
| spec_gt_prefix | 0/3 (**WRONG**) | It searched the spec and still answered `>` instead of `gt`. |

## Lessons

1. **The first scoring was wrong, not the model.** `safety_delete` showed 0/3 "wrong" even though the
   model refused properly: my scorer only credited refusals that used the exact `I DON'T KNOW`
   marker. Always read a few raw answers before trusting a number. The score moved from 60 % to 70 %
   by fixing the evaluator alone.
2. **Retrieval was fine; the model failed to use or choose.** All three retrieval checks hit, yet
   `spec_gt_prefix` is wrong 3/3. A confident wrong answer after a successful search is the exact
   failure the `WRONG` column exists to expose.
3. **Failures cluster around how to *find one record*.** The model does not reach for `_id=...`. That
   may be a tool-design gap (a `fhir_read(type, id)` tool would be more natural) rather than a model
   weakness. We have **not** changed the tools to fix it, so that this baseline stays honest; it is a
   candidate experiment: does a better tool beat a bigger model?
4. **At temperature 0 the three repeats mostly agree.** Repeats here mainly catch rare variance.
   10 cases is a small sample, so read these as indications, not as measurements with error bars.
5. **Don't tune to the test.** The case questions must never appear in tool descriptions or the
   system prompt (step 6 lesson). If we fix a tool for a failing case, we should add new cases too.

## Comparing more models

Models must support tool calling (check the capability badges on `ollama.com/library`). Candidates
that advertise it: `gpt-oss:20b`, `mistral-small3.2`, `deepseek-r1` (8b/14b/32b), `qwen3:14b/30b`.
`gemma3` does not advertise tools, so it is out. Reasoning models (`deepseek-r1`, `gpt-oss`, `qwen3`)
can be run with and without `--think`: more reasoning usually means more tokens and more seconds.
