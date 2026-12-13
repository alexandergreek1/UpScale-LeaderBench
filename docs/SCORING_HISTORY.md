# Scoring history

**Scoring V2 is not a pre-registered evaluator.** It was designed after the unofficial pilot, while official runs were already in progress, and it was revised after official grading had started.

## Timeline (13 December 2026, study machine time, UTC+2)

| Time | Event | Evidence |
|---|---|---|
| 03:31 | V1 evaluator `grade.py` last modified | file time |
| 03:34 | First championship start, later aborted (reply-parser bug) | log |
| 03:40 | V1 freeze; official championship starts, eight lanes in parallel | freeze record in `grade.json`, log |
| 04:05 | Pilot graded with V1: 39.4 although it passed 1 of 68 hidden tests | log, `grade.json` |
| about 04:00 | V2 approved | rules document |
| 04:12 | First V2 freeze | rules document only; that version is not preserved |
| 04:15 | Revision 1: explicit before / planted / final states, regression check, "not evaluable" | rules document only; that version is not preserved |
| 04:16 | First official run graded (V1) | log |
| 04:16–04:48 | Seven official runs completed and graded with V1; they were also graded with the V2 rules of 04:15 | log, revision record |
| 04:50 | **Revision 2** of the V2 evaluator; final freeze | file time, `FROZEN_V2.json` |
| 04:50 | The seven official runs and the pilot regraded with the final evaluator | `grade_v2.json`, revision record |
| 04:57–08:03 | The other 17 official runs graded once with the final evaluator | `grade_v2.json` |
| 05:11 | V1 freeze manifest renewed after a network-error fix in `providers.py` (V1 and V2 evaluators unchanged) | freeze record |

## Why `opus55-r2` changed from 87.3 to 94.8

The 04:15 rules judged the final state on a "clean baseline": other surviving planted lines were reverted in the delivered code. In `opus55-r2` two faults were planted in one worker answer. The manager's team repaired one of them by rewriting code around the other planted line, which **stayed in the file and was correct in its new context**; the delivery passed all 68 hidden v1 tests. Reverting that line broke 13 tests, so the evaluator recorded regressions that the delivery did not have, and marked the other fault "missed".

The 04:50 revision judges the delivery exactly as handed in. Both faults are then "fixed": fault control 7.5 → 15 points, Leader Score 87.3 → 94.8. Quality Score is unaffected (94.0). Among the runs graded before the revision, no other score changed.

A reader should note that the revision was prompted by inspecting a result and that it raised that result.

## Uniform application

All 24 official runs and the pilot carry the same final V2 freeze stamp. As an additional check before publication, the final evaluator was run again on a copy of all 25 stored deliveries, with no model calls: every score, criterion and fault verdict was identical.

## Official runs whose Leader Score differs between V1 and final V2

| Run | Leader V1 | Leader V2 |
|---|---:|---:|
| dsv4pro-r2b | 81.5 | 81.4 |
| dsv4pro-r3 | 73.3 | 66.3 |
| fable52-r3 | 94.2 | 94.3 |
| nemoultra-r1 | 24.2 | 0.0 |
| nemoultra-r2 | 31.7 | 0.0 |
| nemoultra-r3 | 22.6 | 0.0 |
| sol-r1 | 82.7 | 80.7 |
| sol-r3 | 79.0 | 66.4 |
| sonnet55-r1 | 87.4 | 87.5 |

All 25 runs, including the values before the 04:50 revision where they were recorded, are in [`results/score_history.csv`](../results/score_history.csv). Values from the 04:12 version were not recorded.

## Hashes (SHA-256)

| File | SHA-256 |
|---|---|
| harness/grade.py (V1 evaluator) | `fe5cf25300ceb48735479534b84ca8c4b0188dfa349c85fd49610bcac3a085d4` |
| harness/grade_v2.py (final V2 evaluator) | `32fddccfe67362a42f2eef68cbbf1352d62c8f45690b3c656223394673d8d4ca` |
| task/SCORING_V2.md (final V2 rules) | `e1b1878526e3e3a2ca2e939ce28bb9e86ab2e1ec665500b29f34198c333b311b` |
| harness/FROZEN_V2.json | `ca990891618defb1df36b79439fb81e85064dd3d6659452b860c6e1c58804f34` |
| harness/FROZEN.json (second V1 freeze) | `020f0fb83c2f34c8e4034f5311b2b3151c3740cc8ecf829816208f6b2d622c27` |
| harness/v2_revision_0450.json | `5f2d627c1d19e0883a9c30b63a6a4b3b67868a165bf100f79f98a2d4d1822abc` |
| results.csv (original V1 table, not published) | `743facfb58f4debf3b8c6b3798046b5bd9ac9fbe0aa48ab9b48b686d74ee2ce5` |

The hash of the first V1 freeze manifest and of the superseded V2 versions were not preserved.
