# Security

## Reporting

Report vulnerabilities or accidentally published sensitive data privately to contact@upscalegroup.eu. Please do not open a public issue containing secrets.

## Running the harness safely

- **The harness executes model-generated Python code** (tests run against the delivered code). It is not sandboxed. Use a disposable virtual machine or container with no credentials.
- Never commit `.env` files. Keep API keys in environment variables.
- Command-line routes start external tools; review `harness/providers.py` before use.
- Paid routes are disabled unless you pass `--allow-paid`.
