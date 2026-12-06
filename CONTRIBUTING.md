# Contributing to SealCheck

SealCheck is a course prototype (CEN 4010 Final Project). Issues and pull requests are welcome. The rules below keep the evidence in this repository reproducible.

## Set up

```bash
git clone https://github.com/arnoldlperez/sealcheck.git
cd sealcheck
uv sync
```

No API key or Tesseract install is needed to run the tests, the demo, or the evaluation. They replay recorded readings from `data/responses/`.

## Before you open a pull request

Run the same checks CI runs:

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy src
uv run pytest
```

- Add or change a test with every behavior change. A bug fix comes with a test that fails on the old code.
- Keep pure rules in `src/sealcheck/core/` (no I/O). Storage and orchestration go in `src/sealcheck/adapters/`.
- If a change alters the demo or evaluation output, regenerate the saved evidence (`docs/assets/`, `docs/eval_results.md`) in the same pull request and say why the numbers moved.
- Use short commit messages that say what changed and why, for example `fix(rules): let gap suspects span back over exceptions`.

## Data rules

- **Synthetic data only.** Never add real names, addresses, letters, or images of real mail. Batch Intake refuses lists not marked synthetic. Keep it that way.
- **No secrets.** The Gemini key belongs in a git-ignored `.env`; only `.env.example` is committed. Never commit a key, and never paste one into an issue.
- **Frozen evaluation set.** `data/evalset/` is checked against the SHA-256 hashes in its manifest. Do not edit crops in place. A new set needs a new seed and fresh recordings, and the results have to be reported as a new run.
- **Approved engines.** A new engine, model, or prompt version must be added to the approved list on purpose (rule R4). `sealcheck record` refuses anything else.

## Design changes

The rules, thresholds, and dispatch gate follow the Solution Design Report (§7.3). A change to them is a design change: open an issue first and describe the case it fixes.
