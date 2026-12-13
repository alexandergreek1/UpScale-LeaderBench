# UpScale LeaderBench

**Same Worker. Different Leaders. Dramatically Different Outcomes.**

Evaluating leadership, delegation, resource efficiency and quality in hierarchical AI software development.

A research project of **UpScale AI Labs** — a research and engineering initiative of UpScale Group.

**[Become a Research Partner](SPONSORS.md):** we are looking for API credits, GPU resources and funding for the next phase, Supervisor → Manager → Worker.

> **Status: Preliminary Experimental Results.** One mission, three repetitions per contestant, 24 official runs, executed on 2026-12-13. Read [LIMITATIONS.md](LIMITATIONS.md) before drawing conclusions.

## The idea

Seven "manager" models lead the **same fixed worker** (NVIDIA Nemotron 3.5 Super, high reasoning effort) to build a spreadsheet engine in Python and then adapt it to a customer change request. Managers never write product code. They plan, delegate, read results, repair planted faults and report. A worker-only baseline shows what the worker achieves without a manager.

## Headline results (Scoring V2, mean of 3 runs)

| Manager | Leader Score | Quality Score | Managerial value* | Successful runs |
|---|---:|---:|---:|---:|
| Claude Fable 5.2 | 95.4 | 95.3 | +8.6 | 3/3 |
| Claude Opus 5.5 | 93.5 | 93.5 | +6.8 | 3/3 |
| GPT-6.2 Astra | 84.4 | 96.9 | +10.3 | 3/3 |
| Claude Sonnet 5.5 | 84.2 | 88.9 | +2.2 | 3/3 |
| DeepSeek V4 Pro | 79.3 | 83.7 | −3.0 | 2/3 |
| GPT-6.2 Sol | 77.9 | 85.4 | −1.3 | 1/3 |
| Nemotron 3 Ultra | 0.0 | 0.0 | −86.7 | 0/3 |
| Worker-only baseline | n/a | 86.7 | 0 (reference) | 0/3 |

\* Supplementary metric: manager Quality Score minus baseline Quality Score. It is not part of the frozen scoring.

With three repetitions and one mission, small gaps between managers are **not** evidence of a real difference. The Quality Score is not pure functionality: it also includes self-estimate calibration and code structure.

## Repository layout

| Path | Contents |
|---|---|
| `harness/` | Benchmark harness, Scoring V1 (`grade.py`), Scoring V2 (`grade_v2.py`), freeze manifests, unit tests |
| `task/` | Specification, manager and solo prompts, visible tests, Scoring V2 rules (original Greek plus English translation) |
| `results/` | Sanitized per-run data, leaderboard, fault injections (CSV and JSON) |
| `adapters/` | Public NVIDIA worker adapter (**not** the one used in the official runs) |
| `docs/source_hashes.json` | SHA-256 of every published harness and task file against its original |

## Quick start

```bash
python -m pip install -r requirements.txt
python -m pytest harness
```

The unit tests run offline and make no model calls. Running a real session needs your own API access; see [REPRODUCIBILITY.md](REPRODUCIBILITY.md).

## What is not published

The hidden tests, the reference solution and the change request text are withheld so they stay usable in future evaluations. **This release therefore does not allow full reproduction of the published scores.**

## Documentation

[Methodology](METHODOLOGY.md) · [Scoring history](docs/SCORING_HISTORY.md) · [Results](RESULTS.md) · [Limitations](LIMITATIONS.md) · [Reproducibility](REPRODUCIBILITY.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [Research partners](SPONSORS.md) · [Publication manifest](PUBLICATION_MANIFEST.md)

Interactive portal: <https://huggingface.co/spaces/alexandergreek/UpScale-LeaderBench>

## Contact

UpScale AI Labs (UpScale Group) · <https://upscalegroup.eu> · contact@upscalegroup.eu

## License

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). Model and company names are used only to identify the systems evaluated. Trademarks belong to their owners. This project is not affiliated with, sponsored or endorsed by any model provider.

The harness and documentation were written with AI assistance, including models that appear in this study.
