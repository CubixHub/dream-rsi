# Security Policy

## Supported versions

Security fixes are applied to the latest release on the `main` branch.

## Reporting a vulnerability

Please report suspected vulnerabilities privately through GitHub's
[private vulnerability reporting](https://github.com/CubixHub/dream-rsi/security/advisories/new)
rather than a public issue. Include the affected version, a description of the issue, and steps
to reproduce it. We aim to acknowledge reports within five business days.

## Security model

Dream-RSI orchestrates coding agents and runs code they produce. Operators should be aware that:

- **Worker agents run unattended.** Headless workers are started with the permission-bypass flag
  of the underlying harness (for example `--dangerously-skip-permissions`). Run them only in a
  project directory you trust, ideally in a container or virtual machine.
- **Evaluators are shell commands.** The evaluator command in `task.json` is executed through
  the shell in the task root. Treat a task definition as executable code.
- **Exploration policies are executed.** Generated `policy.py` modules are loaded in a child
  process. An opt-in sandbox hook is available; see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
- **Network access is optional.** The core loop makes no network calls. The Jev variant calls
  the TypeSafe System One API, and the optional memory backends call the servers you configure.
- **Credentials stay out of the repository.** API keys are read from the environment or from
  files outside the working tree. Never commit them.
