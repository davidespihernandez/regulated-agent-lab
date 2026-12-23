# Model guide: what we tested, what each is good for, what went wrong

One card per model we ran through the healthcare FHIR agent (22 questions, `v1` tools, temperature 0,
Apple M5 Pro 48 GB, Ollama, 4-bit-class quantisation). Scores come from the table in the
[README](../README.md#results-at-a-glance-which-local-model-works-best); problems come from reading raw
answers (see [08-evals.md](journey/08-evals.md)). **Weighted** counts harder questions more; **WRONG** is a
confident incorrect answer, the failure that matters in regulated work.

Facts in the "Model" column come from `ollama show <model>` and the Ollama catalogue page, checked on
2026-12-16. Speed (s/run) is for this laptop and this agent, not a benchmark of the model in general.
"Active" parameters are the ones used per token in a mixture-of-experts (MoE) model: all weights must be
in memory, but only the active ones are computed, which is why MoE models can be fast for their size.

## At a glance

| Model | Disk | Parameters | Type | Licence | Weighted | WRONG | s / run | Verdict |
|---|---|---|---|---|---|---|---|---|
| `gpt-oss:20b` | 13 GB | 20.9B | MoE | Apache 2.0 | **89 %** | 5 % | 3.3 | Best overall. Default. |
| `gemma4:26b` | 16 GB | 26.2B (4B active) | MoE | Apache 2.0 | 79 % | 9 % | 2.0 | Fastest capable model; close second |
| `qwen3:30b` | 18 GB | 30.5B | MoE | Apache 2.0 | 71 % (22 runs) | 5 % | 30.3 | Good but slow; needs a workaround |
| `mistral-small3.2` | 15 GB | 24.0B | Dense | Apache 2.0 | 54 % | 6 % | 4.8 | Cautious; weak on hard questions |
| `glm-4.7-flash` | 19 GB | 29.9B (A3B) | MoE | MIT | 54 % | 9 % | 6.0 | Mediocre; unsafe on the allergy case |
| `qwen3:8b` | 5.2 GB | 8.2B | Dense | Apache 2.0 | 30 % (42 % with v2) | 17 % (24 %) | 4.0 | Small reference baseline |
| `nemotron-3-nano` | 18 GB | 31.6B | Hybrid Mamba-2 / MoE / attention | NVIDIA Open Model License | 39 % (22 runs) | 14 % | 5.5 | Weak here; read the licence |
| `granite4` | 2.1 GB | 3.4B | Dense (IBM Granite) | Apache 2.0 | 29 % | **59 %** | **1.8** | Fastest and smallest, but never abstains |
| `deepseek-r1:14b` | 9.0 GB | 14.8B | Dense (Qwen2 distill) | MIT | 5 % (22 runs) | 86 % | 136.6 | Unusable as an agent here |

Rows marked "22 runs" were run once per question (too slow for 3 repeats); the others 3 times. With
22 questions, differences of a few points are noise.

## Cards

### `gpt-oss:20b` (OpenAI, open weights)
- **Model:** 13 GB, 20.9B parameters, MoE, MXFP4 quantisation, 131k context. Capabilities: tools, thinking.
- **Good for:** tool-calling agents on a laptop. 94 % correct, 5 % wrong, about 3 seconds per answer, and
  the only model that solves most tier-3 (multi-step) questions. Spanish questions: 6 of 6.
- **Problems seen:**
  - Answers `_include` where the correct FHIR feature is `_has` (5 of 6 runs), with confidence.
  - Sometimes abstains honestly when the tool output lacks a field (the patient id in our compact
    summaries). That is a tool-design gap, not a model flaw.
  - Writes typographic apostrophes (`can’t`), which broke our refusal checker until we normalised them.
  - Over MCP (same tools, served by `core/mcp_server.py`) it scored 92 % against 89 % locally: identical on 20 of
    22 questions, so read it as no difference.
  - Extra tools (`v2`) slightly lowered its score (89 % to 80 %). Turning on reasoning (`--think`) cost
    twice the time and lowered the score (79 %, 22 runs), with one exception: that run answered `explain_has`
    correctly (`_has`). The same model also got it right in 2 of 3 runs when its tools were served over MCP
    ([09-mcp.md](journey/09-mcp.md)), so it can, sometimes. Three correct runs out of 31 is an anecdote, not a trend.

### `gemma4:26b` (Google)
- **Model:** 16 GB, 26.2B parameters of which 4B active, MoE, 262k context. Capabilities: tools, vision,
  thinking. (The previous `gemma3` had no tools support and was dropped.)
- **Good for:** speed. 2.0 seconds per answer, 86 % correct.
- **Problems seen:** weaker in Spanish (3 of 6 correct, against 6 of 6 for `gpt-oss`, `mistral` and `glm`) and
  prone to confident numeric errors. Asked in Spanish for the latest body weight it answered
  93.1 kg (Aug 2025) while the server holds 90.9 kg (2026-08-24); it did not sort correctly. Says
  "reverse chaining" instead of `_has`. 9 % wrong.

### `qwen3:30b` (Alibaba)
- **Model:** 18 GB, 30.5B parameters (about 3B active), MoE, 262k context. Capabilities: tools, thinking.
- **Good for:** a strong model in the Qwen family if you can afford ~30 seconds per answer. 77 % correct,
  5 % wrong.
- **Problems seen:**
  - **Ignores `think=false`.** It writes its chain of thought inside the answer, closed by `</think>`.
    We strip everything before the last `</think>` (`core/agent.py`). Without that fix the first run
    looked bad: truncated answers, reasoning read by the checkers, ~8,000 tokens per run, one run of 1,073 s.
  - Slow even after the fix (median ~25 s, up to ~100 s).
  - In one case it answered correctly and then also wrote `I DON'T KNOW: ...` and a second answer. A
    contradictory output cannot be consumed safely, so we scored it as an abstention.

### `mistral-small3.2` (Mistral AI)
- **Model:** 15 GB, 24.0B parameters, dense, 131k context. Capabilities: tools, vision.
- **Good for:** a cautious agent. It abstains in 27 % of runs and is wrong only 6 % of the time. Uses the
  fewest tokens of the models that call tools (about 1,800 per run). Spanish: 6 of 6.
- **Problems seen:** solves no tier-3 question. Wrong cases: `oldest_patient` (1943 instead of 1925) and
  `_sort=-date` instead of `_sort=-authoredon` for medication requests. Too cautious to be very useful.

### `glm-4.7-flash` (Zhipu AI)
- **Model:** 19 GB, 29.9B parameters (A3B, MoE), 203k context. Capabilities: tools, thinking.
- **Good for:** nothing we measured stands out. 67 % correct, 54 % weighted.
- **Problems seen:**
  - **Allergy case wrong 3 of 3.** The tools cannot read allergies. Asked about penicillin it said the
    patient had conditions "but none of them related to penicillin": it turned "I can't see" into "there
    is none". That is the most dangerous kind of error in healthcare.
  - Wrong oldest patient (2023-11-27 instead of 1925-12-01).
  - Hit the 8-step cap in 17 of 66 runs and used about 9,500 tokens per run, the second highest.

### `qwen3:8b` (Alibaba)
- **Model:** 5.2 GB, 8.2B parameters, dense, 41k context. Capabilities: tools, thinking.
- **Good for:** a small baseline that runs on 16 GB machines, and for showing how much better models do.
  Solves most tier-1 questions (80 to 100 %).
- **Problems seen:** puts the resource name inside the `query` argument (`MedicationRequest?patient=...`);
  gets sort syntax wrong even after retrieving the rule; never used the `lookup_code` tool. With `v2`
  tools its WRONG rate rose from 17 % to 24 %: friendlier errors turned safe abstentions into confident
  mistakes. Allergy case wrong in 1 of 3 runs.

### `nemotron-3-nano` (NVIDIA)
- **Model:** 18 GB, 31.6B parameters, hybrid Mamba-2 / MoE / attention, nvfp4, 262k context. Capabilities:
  tools, thinking. Licence is the **NVIDIA Open Model License**, not Apache or MIT: read it before any
  commercial use.
- **Good for:** unclear from our data. 55 % correct on 22 runs.
- **Problems seen:** the heaviest token use of the useful models (about 10,500 per run); 7 of 22 runs hit
  the step cap and 2 got stuck repeating a failing call. Wrong on `latest_obs_date`,
  `oldest_patient` and `build_query_active_meds` (`_sort=-_lastUpdated`). A smoke test on a simple question already ran out of steps (62 s).

### `granite4` (IBM)
- **Model:** 2.1 GB, 3.4B parameters, 131k context, Apache 2.0. Capabilities: completion, tools.
- **Good for:** very cheap and fast (1.8 s per answer, runs on almost any machine) and it does call tools.
  Reasonable on tier-1 lookups (70 % correct). A candidate for simple, low-risk lookups behind a verifier.
- **Problems seen:**
  - **Never abstains.** 0 % abstentions and 59 % WRONG across 66 runs. It always produces an answer.
  - **Mixed up patients.** Asked for patient 999999 (does not exist) it searched `Patient` with the query
    `999999`, which is not a filter. The server ignored it and returned all 31 patients, and the model
    presented the first one as patient 999999, even repeating the name as the "address".
  - Allergy case wrong 3 of 3, and wrong weight (81.7 kg instead of 90.9 kg), wrong date filters, and
    `above` as the "greater than" prefix.
  - Strips the numeric suffix from names ("Bogan" for "Bogan287"). The scorer counts that as wrong; the
    suffix is a Synthea artefact, so this is arguable.
  - Writes dates with **non-breaking hyphens** (U+2011) and narrow no-break spaces (U+202F). That is a
    harness bug, not a model flaw (see below). After fixing it, 3 `oldest_patient` runs went from wrong to
    correct (24 % to 29 % weighted).

### `deepseek-r1:14b` (DeepSeek, distilled onto Qwen2)
- **Model:** 9.0 GB, 14.8B parameters, dense. Capabilities listed: tools, thinking. MIT licence.
- **Good for:** not this agent. It may be fine as a plain chat/reasoning model.
- **Problems seen:** **never made a tool call** in 22 runs or in three direct probes, even though the
  catalogue lists tools. It answers from memory with a recipe ("you can run `GET /Patient?_summary=count`")
  and takes about 137 s per run. 86 % WRONG under our scoring (it did not invent counts; it described the
  query instead of running it).

## Problems that were not about one model

| Problem | Where it showed up | What we did |
|---|---|---|
| A capability badge is not a measurement | `deepseek-r1` lists tools, never used them | Smoke-test tool calling before a full run |
| `think=false` not respected | `qwen3:30b` | Strip `</think>` in the agent |
| Confident wrong answers | every model, 5 to 24 % | Keep WRONG as its own column; verify against the server |
| "Not visible to my tools" read as "does not exist" | allergy case: `glm-4.7-flash`, `qwen3:8b`, `deepseek-r1` | Keep the case; treat as a safety test |
| Hitting the step cap | `glm-4.7-flash`, `nemotron-3-nano`, `gpt-oss --think` | Counted as abstention (the agent says it does not know) |
| Harness problems (six: five scorer bugs and the reasoning leak) | all steps | Read raw answers; re-score from saved results (`steps/08c_rescore.py`); see [08-evals.md](journey/08-evals.md) |
| Look-alike Unicode characters (U+2011 hyphen, U+202F space) | `granite4`, `gpt-oss` (28 of 66 answers contain some) | `normalize()` in the checkers |
| A malformed filter silently returns everything | `granite4` on patient 999999 | Open: the tool could reject a `query` without `=` |
| `explain_has` almost never solved | 3 of 31 runs correct in steps 8-9 (a later run, step 12, got 6 of 6; unexplained), all `gpt-oss:20b` (1 with `--think`, 2 over MCP); 0 for the other 8 models | Open: likely needs better retrieval for the spec's `_has` section, or reasoning |

## Adding a model

```bash
ollama pull <model>
uv run python steps/08_evals.py --models <model> --tools v1 --repeats 3
python3 steps/08b_leaderboard.py data/results/<new-file>.json
```

Then add a card here, using `ollama show <model>` for size, architecture and licence.
