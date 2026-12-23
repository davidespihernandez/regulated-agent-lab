# Step 28: the bus inside Astro again, with the two fixes

Step 25 measured the bus inside Astro (70 % correct) before two fixes made outside Astro: validation of FHIR
search parameters (step 26) and the scoped small-count policy (step 27). This step restarts the blueprint with
both (`ast project start -b`, where `-b` means *background*, not rebuild; I wrongly wrote "rebuild" at the time.
I checked inside the containers that the new `tools.py` and policy file were there, so the code was current;
`--rebuild` forces a no-cache rebuild if you ever doubt it),
loads the same 31 patients and runs the same 20 cases x 3 through `ast chat`.

| | Correct | Wrong | Weighted | Median | p90 | Max | Errors |
|---|---|---|---|---|---|---|---|
| Outside Astro (step 27) | 92 % | 8 % | 93 % | 8.5 s | 12.3 s | 17 s | 0 |
| Inside Astro (this step) | 88 % | 12 % | 91 % | 10.1 s | 13.8 s | 18 s | 0 |
| Inside Astro, step 25 (before the fixes) | 70 % | 30 % | 73 % | 5.6 s | 18.8 s | 37 s | 0 |

The two fixes carry over: inside Astro the battery goes from 70 % to 88 %, and 19 of the 20 cases score the
same as outside Astro.

## The one difference

`born_before_1960` (no role given; truth 9): 3/3 outside, **1/3** inside. In two runs the policy specialist
withheld the count ("fewer than 10") because the scoped rule says counts released outside the care team are
suppressed, and with no role the question does not say it comes from the care team. A two-run difference with
3 repetitions is within noise, but it fits a real side effect of step 27: scoping the rule made "no role"
ambiguous. Outside Astro the same case happened to pass 3/3. I did not run it more times to settle it.

The other two "wrong" are `auth_clinician_small_count` ("Nine patients were born before 1960"), the known
checker false negative from step 27 (the checker looks for the digit).

## Limitations

- 3 repetitions, one model, one server of synthetic patients, regular-expression scoring.
- The two runs happened at different times and the median is 1.6 s slower inside Astro; I did not isolate
  whether that is Astro's messaging sidecar or noise.
- `eval:` and the role prefix are demo-only modes of the coordinator adapter.
- Local only; nothing was deployed to the Astro cloud.
