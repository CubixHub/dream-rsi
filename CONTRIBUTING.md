# Contributing

Thank you for your interest in Dream-RSI. Contributions of bug reports, fixes, documentation and
new harness integrations are welcome.

## Before you start

- Search existing issues and pull requests to avoid duplicate work.
- For a substantial change, open an issue first to discuss the approach.
- Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/SPEC.md](docs/SPEC.md) for the
  design, and [AGENTS.md](AGENTS.md) if you are working with a coding agent.

## Development

The core plugin has no runtime dependencies beyond Python 3.

```bash
cd plugins/dream-rsi && bash tests/run_tests.sh       # unit and integration tests, no network
cd plugins/dream-rsi-jev && bash tests/run_tests.sh   # Jev-variant tests (mock client)
./plugins/dream-rsi/bin/dreamrsi selftest             # two mock iterations of the toy task
```

All three must pass before a pull request is merged.

## Pull requests

- Keep each pull request focused on one change.
- Add or update tests for behaviour you change.
- Update `CHANGELOG.md` and the relevant document under `docs/`.
- Use [Conventional Commits](https://www.conventionalcommits.org/) for commit messages
  (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
- Do not commit local tool state, run directories (`.dream-rsi/`), absolute local paths,
  credentials or personal data.

## Reporting security issues

Do not open a public issue for a vulnerability. Follow [SECURITY.md](SECURITY.md).

## License

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).
