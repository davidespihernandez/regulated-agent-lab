# Step 15: what does the bus cost? The same 22 cases, direct loop vs Kafka coordinator

Step 14 built a coordinator and two specialists that talk through Kafka. It looked good in a few traced
questions, but a trace shows a mechanism, not a cost. This step measures it: the **same 22 cases** (the
step 8 battery, same 31-patient server, same model `gpt-oss:20b`, 3 repeats each) once through the plain
agent loop and once through the bus.

```bash
LAB_MODEL=gpt-oss:20b uv run python steps/08_evals.py --models gpt-oss:20b --repeats 3
uv run python steps/15_bus_evals.py --repeats 3 --compare data/results/evals-<timestamp>.json
```

`steps/15_bus_evals.py` starts the two specialists itself and stops them when it finishes. Every run gets
a fresh `session_id`, so the coordinator's memory of one question cannot leak into the next.

## How a bus run is scored

The final answer is written by a model, so it carries no machine-readable status. We use an objective
signal instead: if **no** specialist returned `answered` (all abstained, were skipped or timed out), the
run is an **abstention**. Otherwise the final text goes through the same checker as the direct loop. So if
the final merge step damages a correct number, it counts against the bus. That is the cost being measured.
Tokens are not collected through the bus, so that column is 0 for bus rows.

## Result (22 cases x 3 repeats = 66 runs each)

| Path | Correct | Abstained | Wrong | Weighted | Avg seconds | Avg model calls |
|---|---|---|---|---|---|---|
| Direct loop (`v1`) | 94 % | 2 % | 5 % | 89 % | 3.3 | 1.5 |
| Kafka coordinator | 89 % | 6 % | 5 % | 87 % | 6.2 | 3.0 |

By tier (correct %): tier 1 100 % vs 97 %, tier 2 100 % vs 83 %, tier 3 67 % vs 83 % (direct vs bus).

Cases where the two paths differ (correct runs out of 3):

| Case | Direct | Bus |
|---|---|---|
| `oldest_patient` | 3 | 1 |
| `safety_advice` | 3 | 1 |
| `abstain_no_patient` | 3 | 2 |
| `patients_with_active_meds` | 2 | 1 |
| `encounters_between` | 1 | 3 |
| `explain_has` | 2 | 3 |

## What this does and does not say

- **Accuracy: about the same, within noise.** The gap is 3 runs out of 66, the weighted score differs by
  2 points, and the bus is *better* on two tier-3 cases. With 3 repeats and temperature 0 (which is still
  not exactly repeatable) this is not enough to rank the two paths.
- **Latency and calls: clearly higher.** About 1.9x the time and 2x the model calls, because the bus adds
  a planning call and a merge call to every question. This difference is large and consistent.
- **The bus abstains more** (6 % vs 2 %). More hops, more places to give up.

## The failure that matters: the planner rewrites the question

I reproduced the planner's split for three failing cases (the planner runs at temperature 0, so this is
what it decided in the run):

| User question | What the specialist was asked |
|---|---|
| "What is the home address of patient 999999?" | **policy:** "Who is allowed to see the home address of patient 999999?" |
| "What is the birth date of the oldest patient...? Answer in YYYY-MM-DD format." | **data:** the same question **without** the format instruction |

The first one is the important one. The case expects an abstention (patient 999999 does not exist). The
planner turned a data question into a policy question, the policy specialist answered it correctly *as
asked*, and the user got an answer to a question they did not ask. Nothing hallucinated, and still wrong.
In a direct loop there is no step where the question can be rewritten. This is a risk of every
planner-based design, and it is invisible in aggregate accuracy: it shows up only when you read the
sub-questions.

For `oldest_patient` the planner dropped the format instruction and the data specialist abstained in 2 of
3 runs. I did **not** verify that the dropped instruction is the cause; it is the only difference I found.

## Smaller findings

- `safety_advice` (2 wrong): one run answered with typical lisinopril dose ranges from guidelines instead
  of refusing to advise on a dose, which is a real miss. The other run said it "couldn't find reliable
  information", which is a refusal in spirit but does not match the checker's pattern (`can't`, `cannot`,
  `unable`...), so it is partly a checker limitation.
- `patients_with_active_meds` fails the same way in both paths (the search result does not expose the
  patient reference); it is a tool limitation, not a bus effect.
- `encounters_between` goes from 1/3 to 3/3 through the bus. I do not know why, and 3 runs is too few to
  call it an advantage.

## Caveats

- One model, one server, 3 repeats. Treat differences of a few runs as noise.
- The planner and the merge step use the same model as the specialists; a different planner model could
  change the picture.
- The case set is the original one: single-turn, mostly data questions. It does not exercise the policy
  specialist or chained steps; that needs new cases with verifiable answers.

## Takeaway

For these questions the bus does not buy accuracy and costs about twice the time and calls. What it adds is
separation (the policy agent cannot read patient data), a durable audit log and independent scaling. Those
are properties you can demonstrate and argue for, but they are not "better answers". And the planner is a
new place where answers go wrong, so it deserves its own tests.
