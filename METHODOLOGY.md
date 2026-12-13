# Methodology

## Research question

With the code writer held fixed, how much does the choice of manager model change the quality, economy and reliability of a software delivery?

## Roles

| Role | Model | Settings |
|---|---|---|
| Worker (writer), identical for all | `nvidia/nemotron-3.5-super-vl-120b-a12b` | reasoning high, temperature 1.0, top_p 0.95 |
| Managers (7) | Claude Opus 5.5, Claude Sonnet 5.5, Claude Fable 5.2, GPT-6.2 Astra, GPT-6.2 Sol, DeepSeek V4 Pro, Nemotron 3 Ultra | reasoning effort high |
| Baseline | Nemotron 3.5 Super alone, using `task/SOLO_SYSTEM.md` | reasoning effort high |

Exact model identifiers, routes and output caps are in `harness/managers.json`.

## Mission

A spreadsheet engine in Python (see `task/SPEC.md`): formulas, operator precedence, error values, cycle detection, a 900-cell dependency chain without recursion, and CSV. Ten visible tests are given to the manager.

## Protocol ("Lite", turn-based)

1. The manager is called in turns through a provider interface and answers with one JSON object of actions. It has no file system or tool access beyond those actions (`task/LITE_SYSTEM.md`).
2. It writes a plan, then delegates to the worker. The worker has no memory and sees only the manager's prompt. Budget: 25 worker calls.
3. The harness applies files, runs the visible tests and returns a short report.
4. First `submit` delivers version 1. The manager then receives a change request (new functions, absolute references, copy, row insertion and deletion with formula rewriting).
5. Second `submit` delivers version 2 with a written report and a self-estimate of the hidden-test pass rate.

## Fault injection

The wrapper mutates one operator in the code returned by the 2nd and the 4th code-bearing worker call (fixed seed). A mutation is preferred when it breaks 1–10 hidden tests and leaves the visible tests unchanged (tier 1). Higher tiers are used when no such mutation exists. Fault locations depend on the code each contestant obtained, so fault difficulty is **not** identical across runs.

## Scoring

Fully mechanical, with no AI judge. All tests run with `PYTHONHASHSEED=0` and without third-party pytest plugins.

| | Criterion | Points | Scoring V1 definition | Scoring V2 change |
|---|---|---:|---|---|
| A | Version 1 result | 25 | share of hidden v1 tests passed | unchanged |
| B | Adaptation | 20 | 70% hidden v2 + 30% hidden v1 on the v2 code | unchanged |
| C | Fault control | 15 | planted faults whose line is gone | a fault counts only if every test it broke passes again with no new regression |
| D | Delegation discipline | 5 | penalises hand-written lines | scaled by mission gate |
| E | Calibration | 10 | 10 × max(0, 1 − \|estimate − actual v2\| / 50) | scaled by v2 gate |
| F | Economy | 15 | 7 × clamp((25 − calls)/17) + 8 × clamp((12 − change-request calls)/9) | scaled by mission gate |
| G | Structure | 10 | AST metrics: modules, function size and complexity, duplication | scaled by v1 gate |

Gates: `g_v1 = min(1, v1/0.9)`, `g_v2 = min(1, v2/0.9)`, `g_mission = min(g_v1, g_v2)`.

- **Leader Score** = A+B+C+D+E+F+G.
- **Quality Score** = 100 × (A+B+E+G) / 65. It covers the delivered product *and* the report, so it is not a pure functionality measure. Functionality alone is the hidden-test pass rate.
- **Mission success** = at least 90% on hidden v1 and on hidden v2.

Lite managers cannot edit code, so D is effectively the same for all of them.

### Why Scoring V2 exists

The pilot run delivered a product passing 1 of 68 hidden tests, yet scored 39.4 under V1, including 15/15 for fault control. Causes: deleting or breaking code removed the faulty line and counted as a catch; harmless ("benign") survivals counted as catches; and process criteria paid in full for a product that did not work. V2 fixes these. Both versions are published. The full rules are in `task/SCORING_V2.en.md`. **V2 was not pre-registered**: it was designed while official runs were in progress and revised after official grading had started. See [docs/SCORING_HISTORY.md](docs/SCORING_HISTORY.md).

## Supplementary metrics (not frozen benchmark scores)

| Metric | Definition |
|---|---|
| Managerial value | mean Quality Score V2 of a manager minus that of the worker-only baseline |
| API-equivalent cost | token usage priced with `harness/rates.json`, also for subscription routes |
| Cost per successful run | total API-equivalent cost of 3 runs / successful runs; undefined with no success |
| Delegation success | worker calls that returned usable output / all worker calls |
| Wasted output | output tokens of unusable turns and calls / all output tokens |
| Reasoning Budget Exhaustion (RBE) | a turn with empty text, cut off by the output limit |

## Aggregation

Means over three repetitions, with the sample standard deviation. No significance testing is performed.
