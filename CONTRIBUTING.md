# Contributing

Keep changes small and tested.

```bash
git clone https://github.com/denny1105kim/denny1105kim-Twinrally twinrally && cd twinrally
uv venv && uv pip install -e . pytest ruff      # or: python3 -m venv .venv && .venv/bin/pip install -e . pytest ruff
.venv/bin/python -m pytest -q                    # tests with real Beads run when `bd` is installed, and take some minutes
ruff check . && ruff format --check .
python3 scripts/leakcheck.py
```

- **A fix comes with a test that fails without it.** The tests use a fake agent, so they need no account and cost nothing.
- **A new rule needs a reason:** which incident would it have stopped, and how often? Better still, make it a custom rule in `examples/`.
- **No runtime dependencies.** The standard library has been enough so far.
- **Support for an agent** is a line in `config.PROVIDERS`, a row in the README, and a note in the pull request that you ran one item
  with it from start to end.
- Write errors that say what to do next. Someone will read them at a bad moment.

Pull requests are squashed. By sending one you agree that your work is under the MIT License.

## Releases

1. Set the version in `pyproject.toml` and `src/twinrally/__init__.py`, and add a section to `CHANGELOG.md`.
2. Merge to `main`, wait for green, then `git tag v0.2.0 && git push origin v0.2.0`.

The tag runs everything again, publishes to PyPI without a stored password, attests where the files come from, and writes the release.
