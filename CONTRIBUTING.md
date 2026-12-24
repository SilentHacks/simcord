# Contributing

Thanks for helping. A failing test is the best bug report: if your bot hits something SimCord
doesn't simulate, the error names it, so include it in the issue.

## Set up

The project uses [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/SilentHacks/simcord
cd simcord
uv sync --extra dev
uv run pre-commit install --install-hooks   # optional: ruff on commit, pyright on push
uv run pytest tests examples
uv run ruff check src tests examples benchmarks scripts
uv run ruff format --check src tests examples benchmarks scripts
uv run pyright src
```

Extra dependencies for some areas:

| Extra | Adds |
| --- | --- |
| `preview` | The non-browser Preview tests. Browser tests skip without Playwright. |
| `screenshot` | Playwright: the full Preview suite, `examples/preview_example.py`, and real types for pyright. Run `uv run playwright install --with-deps chromium` once. |
| `docs` | The documentation site |
| `bench` | The [benchmarks](maintainers/benchmarks.md) only |

`uv sync --extra dev --extra screenshot` matches the CI lint job. The weekly discord.py
`master` workflow installs the same dependencies; after installing that checkout, use
`uv run --no-sync` so the lock file doesn't put the released discord.py back.

### Coverage

Coverage includes the pytest plugin's real subprocess runs:

```bash
uv run coverage run -m pytest tests examples
uv run coverage combine
uv run coverage report
```

This needs coverage.py 7.10 or later for its
[subprocess support](https://coverage.readthedocs.io/en/stable/subprocess.html). Don't replace
those runs with mocked pytest calls or lower the coverage threshold.

### Preview's browser code

Preview's JavaScript needs Node 24:

```bash
npm ci --ignore-scripts
npm run check:preview
```

This strict JSDoc check covers every first-party `static/*.js` module. Vendored Highlight.js
stays behind narrow declarations. New first-party modules go in the checked root and in the
server's static allowlist. The Python pre-commit hooks don't run this check.

## Guidelines

- **Behave like Discord.** Use Discord's error codes, limits and payload shapes. Check the
  [Discord API docs](https://discord.com/developers/docs) and discord.py's `discord.types`.
  Where neither says, the choice is a SimCord policy: label it in the coverage page.
- **Never fake a success.** An unsimulated route raises `RouteNotImplemented`, an unsimulated
  field `UnsupportedField`.
- Each new route or feature needs an integration test in `tests/integration/` that drives the
  sample bot in `tests/fixtures/sample_bot/`, plus a coverage page update. Regenerate its
  generated sections with `uv run python -m simcord.parity docs/parity-matrix.md` (a unit test
  checks them) and edit the tables by hand. Pure backend logic gets unit tests in
  `tests/unit/`.
- State changes live on `Backend`, together with their gateway event. Route handlers parse,
  check permissions with `ctx.require_*_permissions`, call one backend method and serialize.
- Private discord.py APIs are used only in `src/simcord/_dpy_internals.py`.
- Public API lives on `Env` and the handles. There is no module-level state.
- Documentation samples live in `examples/docs/` and are embedded into pages, so the test
  suite runs them. Build the site with `uv run mkdocs build --strict`.
- Add a news fragment in `changes/` for user-visible changes, such as `changes/42.feature.md`
  (types: `feature`, `bugfix`, `doc`, `misc`).

[maintainers/](maintainers/README.md) has the internal design and the maintainer
procedures: recording Discord's behaviour, visual calibration and benchmarks.

## Releases

Maintainers set the version in `pyproject.toml`, then run
`uv run towncrier build --version X.Y.Z --yes`. Tag the commit with the new `CHANGELOG.md`
as `vX.Y.Z`; the release workflow checks the tag, the tests, the documentation and the
package metadata before publishing.
