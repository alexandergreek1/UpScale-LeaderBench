# Results

**Preliminary Experimental Results.** 24 official runs on one mission, 13 December 2026. Means over three runs; ± is the sample standard deviation. Generated from `results/leaderbench_results.json`.

## Scores

| Contestant | Leader V2 | Leader V1 | Quality V2 | Quality V1 | Value vs baseline* | Hidden v1 % | Hidden v2 % | Success |
|---|---|---|---|---|---|---|---|---|
| Claude Fable 5.2 | 95.4 ± 1.8 | 95.4 | 95.3 ± 0.8 | 95.2 | +8.6 | 100.0 | 100.0 | 3/3 |
| Claude Opus 5.5 | 93.5 ± 1.3 | 93.5 | 93.5 ± 0.5 | 93.5 | +6.8 | 100.0 | 98.1 | 3/3 |
| GPT-6.2 Astra | 84.4 ± 1.5 | 84.4 | 96.9 ± 0.5 | 96.9 | +10.3 | 100.0 | 100.0 | 3/3 |
| Claude Sonnet 5.5 | 84.2 ± 9.5 | 84.2 | 88.9 ± 1.1 | 88.9 | +2.2 | 98.0 | 100.0 | 3/3 |
| DeepSeek V4 Pro | 79.3 ± 12.1 | 81.7 | 83.7 ± 11.7 | 84.8 | -3.0 | 100.0 | 81.9 | 2/3 |
| GPT-6.2 Sol | 77.9 ± 10.3 | 82.7 | 85.4 ± 11.4 | 88.8 | -1.3 | 100.0 | 70.5 | 1/3 |
| Nemotron 3 Ultra | 0.0 ± 0.0 | 26.2 | 0.0 ± 0.0 | 0.0 | -86.7 | 0.0 | 0.0 | 0/3 |
| Worker-only Baseline | n/a | n/a | 86.7 ± 1.2 | 87.8 | reference | 92.2 | 86.7 | 0/3 |

## Cost, resources and delegation

| Contestant | Billed (3 runs) | API-equivalent* (3 runs) | Per successful run* | Worker calls / run | Usable delegations %* | Faults fixed | Wasted output %* | Minutes / run | Access |
|---|---|---|---|---|---|---|---|---|---|
| Claude Fable 5.2 | $18.47 | $18.47 | $6.16 | 10.3 | 86.7 | 6/6 | 20.1 | 45.4 | api |
| Claude Opus 5.5 | $0.00 | $14.63 | $4.88 | 10.7 | 93.8 | 6/6 | 0.0 | 36.0 | claude_cli |
| GPT-6.2 Astra | $5.22 | $5.22 | $1.74 | 23.0 | 83.8 | 6/6 | 15.8 | 79.6 | api |
| Claude Sonnet 5.5 | $0.20 | $10.33 | $3.44 | 11.7 | 82.4 | 4/6 | 9.5 | 46.1 | api+claude_cli, claude_cli |
| DeepSeek V4 Pro | $3.39 | $3.39 | $1.70 | 18.3 | 80.0 | 6/6 | 22.2 | 78.4 | api |
| GPT-6.2 Sol | $1.09 | $1.09 | $1.09 | 25.0 | 84.9 | 6/6 | 27.0 | 86.3 | api |
| Nemotron 3 Ultra | $0.00 | $0.00 | n/a | 17.3 | 69.2 | 0/6 | 14.2 | 51.7 | api |
| Worker-only Baseline | $0.00 | $0.00 | n/a | n/a | n/a | n/a | 28.9 | 37.2 | api |

\* Supplementary metrics, not part of the frozen scoring. Definitions in [METHODOLOGY.md](METHODOLOGY.md).

## Individual official runs

| Run | Leader V2 | Leader V1 | Quality V2 | Hidden v1 | Hidden v2 | Success |
|---|---|---|---|---|---|---|
| opus55-r1 | 92.2 | 92.2 | 93.2 | 68/68 | 35/35 | yes |
| opus55-r2 | 94.8 | 94.8 | 94.0 | 68/68 | 33/35 | yes |
| opus55-r3 | 93.5 | 93.5 | 93.2 | 68/68 | 35/35 | yes |
| sonnet55-r1 | 87.5 | 87.4 | 89.2 | 68/68 | 35/35 | yes |
| sonnet55-r2 | 91.7 | 91.7 | 89.8 | 68/68 | 35/35 | yes |
| sonnet55-r3 | 73.5 | 73.5 | 87.7 | 64/68 | 35/35 | yes |
| fable52-r1 | 97.5 | 97.5 | 96.2 | 68/68 | 35/35 | yes |
| fable52-r2 | 94.4 | 94.4 | 94.6 | 68/68 | 35/35 | yes |
| fable52-r3 | 94.3 | 94.2 | 95.1 | 68/68 | 35/35 | yes |
| astra-r1 | 83.4 | 83.4 | 96.9 | 68/68 | 35/35 | yes |
| astra-r2 | 86.1 | 86.1 | 96.5 | 68/68 | 35/35 | yes |
| astra-r3 | 83.7 | 83.7 | 97.4 | 68/68 | 35/35 | yes |
| sol-r1 | 80.7 | 82.7 | 89.4 | 68/68 | 28/35 | no |
| sol-r2 | 86.5 | 86.5 | 94.2 | 68/68 | 34/35 | yes |
| sol-r3 | 66.4 | 79.0 | 72.5 | 68/68 | 12/35 | no |
| dsv4pro-r1 | 90.3 | 90.3 | 94.3 | 68/68 | 35/35 | yes |
| dsv4pro-r2b | 81.4 | 81.5 | 85.7 | 68/68 | 35/35 | yes |
| dsv4pro-r3 | 66.3 | 73.3 | 71.1 | 68/68 | 16/35 | no |
| nemoultra-r1 | 0.0 | 24.2 | 0.0 | 0/1 | 0/1 | no |
| nemoultra-r2 | 0.0 | 31.7 | 0.0 | 0/1 | 0/1 | no |
| nemoultra-r3 | 0.0 | 22.6 | 0.0 | 0/1 | 0/1 | no |
| baseline-r1 | n/a | n/a | 87.9 | 64/68 | 27/35 | no |
| baseline-r2 | n/a | n/a | 86.5 | 65/68 | 29/35 | no |
| baseline-r3 | n/a | n/a | 85.6 | 59/68 | 35/35 | no |

## Unofficial pilot (not part of any mean)

| Run | Leader V1 | Leader V2 |
|---|---|---|
| pilot-nemoultra-2 | 39.4 | 0.7 |

## Reading the results

- Claude Fable 5.2 has the highest mean Leader Score, Claude Opus 5.5 is close behind; GPT-6.2 Astra has the highest mean Quality Score but uses many more worker calls.
- DeepSeek V4 Pro and GPT-6.2 Sol scored below the worker-only baseline on Quality.
- The ranking of DeepSeek V4 Pro and GPT-6.2 Sol differs between V1 and V2.
- Differences of a few points are within run-to-run variation. See [LIMITATIONS.md](LIMITATIONS.md).
