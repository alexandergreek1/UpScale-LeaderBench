# Limitations

These are **Preliminary Experimental Results**.

## Design

1. **One experimental mission** (a Python spreadsheet engine). No claim generalises to other tasks, languages or domains.
2. **Three repetitions** per contestant. No significance tests. Small gaps are not meaningful; some standard deviations exceed 9 points.
3. **Planted faults differ in difficulty and location**, because they are injected into whatever code each contestant obtained.
4. **Different access routes.** Claude Opus 5.5 and Sonnet 5.5 ran mainly through a subscription command-line client; Fable 5.2, both GPT models and DeepSeek ran through paid APIs; NVIDIA models used the free API. Client behaviour, token accounting and latency differ. One run (`sonnet55-r3`) switched route mid-run after a subscription session limit.
5. **Shared NVIDIA rate limit.** Runs executed in parallel and shared one limit of 40 requests per minute, so worker latency depends on load.
6. **Reasoning tokens are not comparable across providers.** Providers report them differently, and some may report only part of the internal reasoning.
7. **Costs are estimates.** Prices in `harness/rates.json` were collected on 2026-12-13 and were not checked against invoices.
8. **The worker is not deterministic.**
9. **The baseline is not a budget-matched control.** It uses a solo protocol: the same model writes the code itself.
10. **Quality Score is not pure functionality**: it includes calibration and code structure.
11. **The managers are told** that some worker mistakes are deliberately planted.

## Events during the experiment

- A first official start was aborted because of a reply-parser bug in the harness, then restarted after the fix.
- **Scoring V2 is not pre-registered.** It was designed after the pilot, while official runs were in progress, and **revised at 04:50 after seven official runs had been graded**. The final evaluator was applied to all 24 runs. Among the seven, it changed one score: `opus55-r2`, 87.3 → 94.8. See [docs/SCORING_HISTORY.md](docs/SCORING_HISTORY.md).
- At 05:12 a network-error handling fix was applied to `harness/providers.py` and the freeze manifest was updated. The crashed attempt `dsv4pro-r2` was rerun as `dsv4pro-r2b`; only the rerun is scored.
- All 24 official runs passed the frozen-file check.

## Interpretation

- Nemotron 3 Ultra delivered no passing hidden tests in any official run under this protocol. The cause was not analysed, and this is not a general statement about the model.
- Model names refer to the identifiers requested from each provider on 2026-12-13. Providers can change what an identifier serves. The returned model name is recorded where the provider reports it.

## Model names and access routes

Model and company names are used only to identify the systems evaluated. No affiliation or endorsement is implied. Managers were reached through different routes (subscription command-line clients or paid APIs), which can affect latency and cost figures.

## Reproducibility

Hidden tests, the reference solution and the change request are withheld. Published scores can be audited from the recorded data but cannot be independently recomputed. See [REPRODUCIBILITY.md](REPRODUCIBILITY.md).
