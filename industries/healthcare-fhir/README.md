# Healthcare: FHIR developer assistant

## What we build

An assistant for developers who integrate with healthcare systems through **FHIR**, the standard
REST API for clinical data (patients, observations, medications...). Given a question such as
*"What were this patient's latest lab results?"* the assistant:

1. **Retrieves** the relevant parts of the FHIR specification (RAG) so its answer is grounded in the
   standard instead of its memory.
2. **Calls a real FHIR server** (running locally) through tools, builds the right query and returns
   the actual data.
3. **Cites** the spec sections it used.

## Why this use case

- FHIR documentation is public, large and precise: a good RAG corpus with no copyright or privacy issues.
- The data is **synthetic** ([Synthea](https://github.com/synthetichealth/synthea) generates realistic
  but fake patients), so we can freely experiment.
- Answers are **verifiable**: a query either returns the expected resource or it does not. That makes
  an objective model comparison possible.
- It is realistic: healthcare organisations often cannot send clinical data to an external LLM API,
  which is exactly why local models matter.

## Scope and safety

This is a **developer tool for learning**. It does not give medical advice and must never be
pointed at real patient data.

## Architecture

Two shapes, built in this order. Both run locally. The second also runs as one Astro blueprint **on your own machine**; it has not been deployed to the Astro cloud yet.

**1. One agent (steps 3-13)**

```
question
   │
   ▼
agent loop (Python) ──► local LLM (Ollama)
   ├─ tool: search_spec ──► Chroma or pgvector (FHIR spec chunks)   ← RAG
   └─ tool: fhir_search ──► HAPI FHIR server (Docker)               ← real API, synthetic patients
```

**2. Coordinator and specialists over Kafka (steps 14-28)**

```
question + role (a parameter, not words)
   │
   ▼
coordinator ── policy step (mandatory) ──► policy specialist ──► policy documents (synthetic)
   │  then, if allowed
   ▼
data specialist ──► fhir_search ──► [role table: which resources?] ──► [small-count rule] ──► HAPI
   │
   └── all messages travel through Redpanda topics (tasks.*, results): that is the audit trail
```

The two bracketed checks are plain code, not prompts: see [step 18](../../docs/journey/18-small-cell-suppression.md)
and [step 21](../../docs/journey/21-role-table-in-code.md). The policy documents live in `policies/` and are
**invented for this lab**; they are not any real organisation's policy.

## Which local model works best?

Task: the single-agent version of this assistant (steps 3-13).
The agent must answer 22 questions about 31 synthetic patients by combining **RAG** (FHIR specification),
**tools** (a read-only FHIR search) and **abstention** (say `I DON'T KNOW` instead of guessing).
Every model gets the same prompt, the same tools and the same questions, at temperature 0.

| # | model / tools | runs | **weighted** | correct | abstained | **WRONG** | tier 1 | tier 2 | tier 3 | s / run | tokens / run |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `gpt-oss:20b/v1+mcp` | 66 | **92 %** | 95 % | 3 % | 2 % | 100 % | 100 % | 75 % | 3.8 | 3,293 |
| 2 | `gpt-oss:20b/v1` | 66 | **89 %** | 94 % | 2 % | 5 % | 100 % | 100 % | 67 % | 3.3 | 3,125 |
| 3 | `gpt-oss:20b/v2` | 66 | **80 %** | 86 % | 6 % | 8 % | 100 % | 83 % | 58 % | 3.6 | 3,789 |
| 4 | `gpt-oss:20b/v1+think` | 22 | **79 %** | 86 % | 9 % | 5 % | 100 % | 88 % | 50 % | 6.6 | 5,412 |
| 5 | `gemma4:26b/v1` | 66 | **79 %** | 86 % | 5 % | 9 % | 100 % | 88 % | 50 % | 2.0 | 4,784 |
| 6 | `qwen3:30b/v1` | 22 | **71 %** | 77 % | 18 % | 5 % | 90 % | 75 % | 50 % | 30.3 | 5,363 |
| 7 | `mistral-small3.2/v1` | 66 | **54 %** | 67 % | 27 % | 6 % | 90 % | 71 % | 0 % | 4.8 | 1,782 |
| 8 | `glm-4.7-flash/v1` | 66 | **54 %** | 67 % | 24 % | 9 % | 93 % | 62 % | 8 % | 6.0 | 9,527 |
| 9 | `qwen3:8b/v2` | 66 | **42 %** | 59 % | 17 % | 24 % | 100 % | 38 % | 0 % | 3.0 | 4,269 |
| 10 | `nemotron-3-nano/v1` | 22 | **39 %** | 55 % | 32 % | 14 % | 90 % | 38 % | 0 % | 5.5 | 10,487 |
| 11 | `qwen3:8b/v1` | 66 | **30 %** | 44 % | 39 % | 17 % | 80 % | 21 % | 0 % | 4.0 | 6,373 |
| 12 | `granite4/v1` | 66 | **29 %** | 41 % | 0 % | 59 % | 70 % | 25 % | 0 % | 1.8 | 2,806 |
| 13 | `deepseek-r1:14b/v1` | 22 | **5 %** | 9 % | 5 % | 86 % | 20 % | 0 % | 0 % | 136.6 | 895 |

Measured on an Apple M5 Pro, 48 GB, 4-bit quantised models served by Ollama. The table is generated
from the saved results with `python3 steps/08b_leaderboard.py <results.json>`.
**One card per model** (size, architecture, licence, what it is good for, the problems we hit) is in
[docs/models.md](../../docs/models.md).

### How to read it

- **Weighted** is the headline number: tier 1 questions are worth 1 point, tier 2 worth 2, tier 3 worth 3.
  Tier 1 = a single lookup or count; tier 2 = combine data and conventions (latest value, right code,
  date filters); tier 3 = multi-step questions that need the spec *and* the server.
- **WRONG is the column to fear.** `abstained` means the agent said it did not know (safe, but unhelpful).
  `WRONG` means it answered confidently and incorrectly, which is the dangerous failure in healthcare or
  banking. A model with 94 % correct and 5 % wrong is not comparable to one with 59 % and 24 %.
- **`v1` / `v2` are two toolsets.** `v1` = `search_spec` + `fhir_search`. `v2` adds `fhir_read`,
  `lookup_code` and clearer error messages. Same model, different tools.
- **`runs`** = 22 questions × 3 repeats (1 repeat for the slow or late-added ones: `qwen3:30b`, `nemotron-3-nano`, `deepseek-r1:14b` and the `+think` run). At temperature 0 repeats
  are nearly identical, so treat this as ~22 observations per model: enough to see *kinds* of failure,
  not to rank models that differ by a few points.

### What we learned

1. **The model mattered far more than the tools.** `gpt-oss:20b` with the original tools solves two thirds
   of the hardest tier; `qwen3:8b` solves none of it, even with better tools.
2. **Size is not the story; fit is.** `gemma4:26b` (79 %) and `gpt-oss:20b` (89 %) are both mixture-of-experts
   models with few active parameters, and they are the two fastest capable models (2-3 s per run). `qwen3:30b`, three times
   the size of `qwen3:8b`, scores 71 % against its 30 %, but takes 30 s per run because it thinks at length.
3. **Look at WRONG, not only at correct.** `mistral-small3.2` is the most cautious (it abstains in 27 % of
   runs) and wrong only 6 % of the time, but solves no tier 3 question. `gemma4:26b` is more capable and
   wrong 9 % of the time: in Spanish it reported a body weight of 93.1 kg, where the server's latest
   value is 90.9 kg, with full confidence. For a regulated setting, the choice depends on which error you
   can afford.
4. **More tools can hurt.** Adding tools helped the weak model (30 % to 42 %) but slightly lowered the
   strong one (89 % to 80 %), and made `qwen3:8b` more confidently wrong. Add tools only when a
   measurement says you need them.
5. **A capability badge is a claim, not a measurement.** `deepseek-r1` is listed with *tools* support in
   Ollama, yet it never called a tool in 22 runs and in direct probes; it answered from memory.
6. **Some questions fail for almost every model.** `explain_has` was answered correctly in 3 of 31 runs, all by
   `gpt-oss:20b`: once with reasoning on and twice with the tools served over MCP (which did not change
   anything else of substance, see step 9, so treat it as noise around a hard question). The usual wrong
   answer is `_include` or `_revinclude` where the correct parameter is `_has`, stated with confidence.
   *Update (step 12):* in a later run `gpt-oss:20b` answered it correctly 6 of 6 times (3 on Chroma, 3 on pgvector
   inside Astro), with the raw answers checked and the retriever unchanged. We cannot explain the difference from
   step 8, which is a reminder that 3 repeats of a hard question measure little.
7. **"I cannot see it" can turn into "it does not exist".** The agent's tools cannot read allergies. Asked
   about a penicillin allergy, `glm-4.7-flash` answered wrongly 3 times out of 3, `granite4` 3 of 3,
   `qwen3:8b` 1 of 3 and `deepseek-r1:14b` once, saying nothing relevant was documented. The better models
   abstained. Keep a case like this in any clinical eval.
   - **A small model can mix up patients.** Asked for the address of the non-existent patient 999999,
     `granite4` (3.4B parameters) sent a malformed search, got the whole patient list back, and presented the
     first patient as patient 999999. It never abstained in 66 runs.
8. **The test harness can be the bug.** We hit six harness problems: five scorer bugs (refusals, the
   abstention marker, curly apostrophes, truncated answers, and look-alike characters such as the
   non-breaking hyphen `granite4` uses in dates) and `qwen3:30b` writing its reasoning into the answer despite
   `think=false`. Details in [docs/08-evals.md](../../docs/journey/08-evals.md). Read raw answers before trusting a number.
9. **MCP is plumbing, not magic.** Serving the same tools from an MCP server gave `gpt-oss:20b` 92 % against
   89 % locally, identical on 20 of 22 questions, at about +0.2 s and +5 % tokens per answer. The two
   questions that differ move in opposite directions, so we read it as no difference. Small changes in how a
   tool is described to the model (key order, a `default`, the wording of an error) can still shift a
   model's behaviour. See [docs/09-mcp.md](../../docs/journey/09-mcp.md).

**Current recommendation:** `gpt-oss:20b` with the `v1` tools as the default (best accuracy, few wrong
answers, fast). `gemma4:26b` is the closest alternative and the fastest, with slightly more wrong answers.
`mistral-small3.2` if you prefer an agent that abstains over one that guesses. `qwen3:8b` is the small-model
reference. Not `deepseek-r1:14b` for tool-calling agents in this setup.

### Reproduce or add a model

```bash
ollama pull <model>                                                   # you choose; sizes vary a lot
uv run python steps/08_evals.py --models gpt-oss:20b,<model> --tools v1 --repeats 3
python3 steps/08b_leaderboard.py data/results/<the-new-file>.json     # Markdown table to paste above
```

Models that are not installed are skipped, so the command is safe to re-run. Results are stored under
`data/results/` (git-ignored). Candidates not tested yet are listed in
[docs/08-evals.md](../../docs/journey/08-evals.md#models-to-try-next).

**Caveats:** one small domain, 22 questions, synthetic data, English questions, a checker that is
deliberately strict on numbers but lenient on wording. These numbers say which model suits *this* agent
on *this* laptop; they are not a general ranking of the models.

## What the safety layers showed

The multi-agent steps (14-28 of the [journey](../../docs/journey/README.md)) ask a different question: not "which model?" but **"where do you put the rule that must not fail?"**
All numbers are `gpt-oss:20b`, 3-5 repetitions, synthetic data and synthetic policies, so they show *kinds* of
failure, not a ranking.

| Lesson | Evidence |
|---|---|
| **Splitting into agents did not make answers better.** It cost about 2x the time and calls, and added a failure mode: the planner can rewrite the question. What it buys is separation of permissions and an audit trail. | [15](../../docs/journey/15-bus-evals.md), [19](../../docs/journey/19-authenticated-role.md) |
| **A rule the model must decide to apply will fail.** With realistic questions the bus showed medications to the front desk 3 times out of 3, because the planner skipped the policy step. | [16](../../docs/journey/16-user-level-cases.md) |
| **Put the hard rules in code, where the data reaches the model.** A role table checked before every tool call and a "fewer than 10" suppression in the tool output removed the leaks that prompts did not, with both policy models tried (`gpt-oss:20b`, `gemma4:26b`). | [18](../../docs/journey/18-small-cell-suppression.md), [21](../../docs/journey/21-role-table-in-code.md) |
| **The role must be data, not words.** If it comes from the user's sentence, "I am a clinician" works as a password. It is a parameter here; in a real system it must come from authentication. | [19](../../docs/journey/19-authenticated-role.md) |
| **"I don't know" from a model must not open a gate.** A policy model that abstained let a spoofed request through. Unknown means closed. | [20](../../docs/journey/20-models-per-role.md) |
| **A server may accept what it does not understand.** HAPI silently ignored an invented `_age` parameter and returned the unfiltered total, a plausible wrong number with no error. Validating parameters in the tool took one battery from 72 % to 89 %. | [26](../../docs/journey/26-silent-ignore-fix.md) |
| **Sometimes the bug is your own document.** A clinician was refused a count because an unscoped sentence in the synthetic policy said so. | [27](../../docs/journey/27-clinician-counts.md) |
| **Astro runs this architecture locally, with caveats.** One agent per blueprint; Redpanda and the specialists are custom containers; the platform stores chats but does not give the agent its history. Inside Astro the same battery scored within noise of running outside it. | [22](../../docs/journey/22-bus-in-astro-spike.md), [23](../../docs/journey/23-conversation-history.md), [24](../../docs/journey/24-bus-in-astro.md), [25](../../docs/journey/25-bus-in-astro-measured.md), [28](../../docs/journey/28-astro-remeasured.md) |

**Not done yet:** nothing here has been deployed to a cloud (Astro cloud, Bedrock), so cost, observability and
how the platform treats worker containers are unverified. The role is not an authenticated identity. The
policies are invented for the lab and are not any real organisation's.

## What is in this folder

| Path | What |
|---|---|
| `cases.py` | the 22 single-agent questions with known answers (steps 8-13) |
| `cases_agents.py` | user-level questions with roles, policy and chained steps (steps 16-28); expected answers are computed live from the server |
| `policies/` | seven short synthetic policy documents the policy specialist reads |
| `sample/` | a committed 12-patient sample so the Astro ingestion job needs no Java |

## How to run it

See the [quick start in the root README](../../README.md#quick-start). The story of how each piece was built,
with the measurements behind every decision, is in the [journey](../../docs/journey/README.md).
