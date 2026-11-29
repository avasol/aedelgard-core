# Contributing to Aedelgard

Thank you for your interest in contributing to Aedelgard. This project is built around a simple premise: a personal AI agent should run on the user's own machine, keep its memory in an open format, and remain completely free to leave any model provider or cloud service.

## Getting Started

1. Fork the repository and clone your fork locally.
2. Create a Python 3.12+ virtual environment and install dependencies:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate   # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```

3. Copy `.env.example` to `.env`, configure a provider key, and run:

   ```bash
   python main.py
   ```

   Tower opens on `http://127.0.0.1:8080` (loopback only).

## Repository Map

- `harness/` — Core agent loop, providers, local keyring, MemPalace wrapper, scheduler, safety adjudicator, and sandboxed worker drone orchestration.
- `tower/` — Local Flask web UI (`app.py`, `templates/`, `static/`, Edge widget integration).
- `extensions_builtin/` — Built-in extensions (Discord, Voice, Security Adjudicator).
- `config/` — Blank-slate seed defaults (`default_skills/`, templates). Must never contain personal or operator-specific data.
- `vendor/mempalace_patches/` — Local Living-Memory patches over pinned `mempalace==3.8.0`.
- `tests/` — Unit, integration, security-boundary, and Playwright browser tests.

## Engineering Invariants

Before opening a pull request, please verify:

1. **Tests first, surgical diffs.** Add or update tests covering your change. Keep diffs focused on the problem you are solving without unrelated refactors.
2. **Clean blank-slate seed.** Never commit personal names, account IDs, tokens, or `.env` files. Run:

   ```bash
   python -m pytest tests/test_no_private_names.py tests/test_no_undefined_names.py -q
   python scripts/check_seed_clean.py
   ```

3. **Code health & boundaries.** Respect module size ceilings (`tests/test_code_health_ratchet.py`), loopback-only security boundaries on local Tower endpoints, and zero third-party tracking or telemetry.
4. **Targeted test suite.** Run the relevant `pytest` suites locally and note what you verified in the PR description.

## Pull Request Process

- Open an issue first for large architectural changes or new extensions so we can align on design and trust boundaries.
- Keep commits clear and descriptive.
- By submitting a pull request, you agree that your contributions will be licensed under the repository's [MIT License](LICENSE).
