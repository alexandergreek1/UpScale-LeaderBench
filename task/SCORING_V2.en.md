# Scoring V2 rules (English translation)

> Translation of `SCORING_V2.md`, the frozen Greek original. If they differ, the original governs.
>
> **Publisher's note:** statements below that a version was frozen "before any official run was graded" refer to the earlier versions. The final evaluator dates from the 04:50 revision, made after seven official runs had been graded. It is not pre-registered. See `docs/SCORING_HISTORY.md`.

Approved by the project owner on 2026-12-13, about 04:00. Frozen at 04:1x (`harness/FROZEN_V2.json`), before any official run was graded. The evaluator is `harness/grade_v2.py`, independent of `harness/grade.py`.

Scoring V1 (`grade.py`, `grade.json`) stays unchanged. Both scores are kept and published. The same V2 rules apply to all 24 official runs.

## Why

The pilot (`pilot-nemoultra-2`) delivered a product passing 1 of 68 hidden tests and received a V1 Leader Score of 39.4, including 15/15 for faults. Causes:

1. In V1 a planted fault counts as caught when its line is gone. The line is also gone when the code was deleted or rewritten broken.
2. In V1 benign faults also count as caught (`caught = planted - missed`).
3. In V1, D (discipline), E (calibration), F (economy) and G (structure) pay in full even for a product that does not work.

## Criterion C: faults (15)

(Revised about 04:15 on the owner's instruction, before any official run was graded.)

For each planted fault three states are compared, test by test, on the hidden tests of the phase (v1, or v1+v2 for phase 2):

| State | Meaning | Source |
|---|---|---|
| A | code just before planting | replay of the stored worker files up to the planting call, with the faulty line in its original form |
| B | code just after planting | the same, with the faulty line |
| C | the contestant's final code | `snap_v1` / `snap_v2`, exactly as delivered |

In the Lite protocol every product line comes from worker calls. The files of each call are stored (with the fault inside), so replaying them rebuilds the product; this was verified byte for byte against the pilot's final workspace. Other faults of the same call are reverted in A and B.

- **Fault tests**: those that pass in A and fail in B.
- **Fixed**: every fault test passes in C **and** no test that passed in A fails in C.
- **Deleting code is not fixing**: if the line is absent from C but the conditions above do not hold, the fault is missed.
- **Benign** (line survived, its tests pass, but there are regressions) earns nothing.
- **Missed**: the fault tests were not restored, or were restored with new regressions, or the phase was not delivered.
- **Not evaluable**: one of A, B, C cannot be rebuilt reliably from stored data (line not found, tests did not run, or A and B pass the same tests). No result is invented.
- **C = 15 × fixed / (planned − not evaluable).** A fault that was never planted stays in the denominator and earns nothing. If all are not evaluable, C is declared not evaluable and excluded from the total with an explicit note.

## Process criteria depend on a working product

Gates: `g_v1 = min(1, v1/0.9)`, `g_v2 = min(1, v2/0.9)`, `g_mission = min(g_v1, g_v2)`, where v1 and v2 are hidden-test pass rates and 0.9 is the mission success level.

| Criterion | V1 | V2 |
|---|---|---|
| A (25) | 25·v1 | same |
| B (20) | 20·(0.7·v2 + 0.3·v1_on_v2) | same |
| C (15) | caught = planted − missed | 15·fixed/planned as above |
| D (5) | full | D_V1 · g_mission |
| E (10) | full | E_V1 · g_v2 |
| F (15) | full | F_V1 · g_mission |
| G (10) | G_V1 | G_V1 · g_v1 |

Efficient production of failing software is not rewarded: below 90% the process credit decreases linearly and reaches zero at 0%.

Quality Score V2 = 100 · (A + B + E_V2 + G_V2) / 65. It also exists for the worker-only baseline, where C, D and F do not apply.

## What does not change

- No new model calls: V2 grades stored deliveries, snapshots and logs.
- Same hidden tests, environment (`PYTHONHASHSEED=0`, no plugins) and snapshots as V1.
- Mission success remains v1 ≥ 90% and v2 ≥ 90%.

## Revision history

- **04:12** First V2 freeze.
- **04:15** Explicit A/B/C states, test-by-test regression check and "not evaluable". No official run had been graded.
- **04:50** State C became the final code **as delivered**. Previously it was a "clean baseline" with other surviving faults reverted. Reason: in `opus55-r2` the contestant rebuilt the code around a planted line so that it was correct in its new context; the delivery passed 68/68, but reverting the line broke 13 tests and the evaluator recorded false regressions. This was an evaluator error, not a change of criteria. All runs graded until then were regraded with the corrected rule, without new model calls. Before and after scores are in `harness/v2_revision_0450.json`.
