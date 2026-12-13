# Reproducibility

**Partial.** You can inspect the harness, run your own sessions and audit the published data. You cannot recompute the published scores, because required material is withheld.

## What is public and what is private

| Item | First study | Status |
|---|---|---|
| Harness, Scoring V1 and V2 | used | public |
| Specification, brief, manager and solo prompts | used | public |
| 10 visible tests | used | public |
| Per-run scores, tokens, costs, fault records | produced | public (sanitized) |
| 103 hidden tests (68 v1, 35 v2) | used | **private** |
| Reference solution | used | **private** |
| Change request text | used | **private** |
| Raw transcripts, worker outputs, delivered snapshots, logs | produced | **private** |
| NVIDIA worker and rate limiter used in the official runs | used | not included (belongs to separate infrastructure) |
| Tests for any future official evaluation | not yet created or used | private |

## Integrity of published files

`harness/FROZEN.json` and `harness/FROZEN_V2.json` are the original freeze manifests. `docs/source_hashes.json` lists each published file with its original and published SHA-256.

Four files were changed for publication, only to remove local machine paths:

- `harness/providers.py`: location of the NVIDIA adapter module
- `harness/config.json`, `harness/new_run.py`: worker path and work folder
- `harness/managers.json`: path to the private environment file

The harness will therefore report these as changed, and the withheld files as missing, against the freeze manifests. `.gitattributes` disables line-ending conversion so hashes survive a clone.

## Environment

- Python 3.12, `pytest` 8.3.4
- `anthropic` 2.20.0, only for the Anthropic API route
- Optional: `claude` or `codex` command-line clients for subscription routes
- Official runs were executed on Windows 11

## Run the offline tests

```bash
python -m pip install -r requirements.txt
python -m pytest harness
```

No model is called.

## Run your own session

1. Replace `/ABSOLUTE/PATH/TO/REPO` in `harness/config.json`.
2. Set the keys you need as environment variables (see `.env.example`). The harness does not load `.env` files automatically unless `env_file` is set in `harness/managers.json`.
3. Provide your own hidden tests and change request under `_hidden/` with this layout:
   - `_hidden/CHANGE_REQUEST.md`
   - `_hidden/tests/test_hidden_v1.py`
   - `_hidden/tests/test_hidden_v2.py`
4. Run and grade:

```bash
python harness/lite.py mytest-1 --manager nemoultra
python harness/grade.py mytest-1
python harness/grade_v2.py mytest-1
```

Paid routes require `--allow-paid` and may cost money.

`adapters/nvidia_worker.py` is a replacement written for this release. It was not used in any official run and has not been validated against the official results. Scores obtained with your own hidden tests are **not comparable** with the published ones.

## Independent verification

Researchers who want to verify the published scores can contact contact@upscalegroup.eu about controlled access.
