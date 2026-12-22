# Contributing to TrialScout

English and Chinese contributions are welcome. For a security concern use
[private reporting](SECURITY.md). For routine bugs, include the smallest
fictional input that reproduces the issue and the expected behavior.

## Local development

Start a branch from main. Install uv, Node.js 22.13+, npm and Make, then run
from the repository root:

```sh
make setup
make doctor
make check
make demo-offline
```

Missing provider keys are expected for offline development. No keys are
needed by CI. See [English](README.md) or [中文](README.zh-CN.md) for setup
without Make. Keep research inputs and generated files in ignored workspaces.
Use mock providers and synthetic fixtures. Avoid copying abstracts, names,
trial–paper mappings, real reviewer notes and raw logs into tests or issues.

## Changes and reviews

- Include a regression test for a bug or a focused example for a new behavior.
  Keep discovery classification separate from a confirmed linkage decision.
- Document user-facing changes in both READMEs. For changes to extraction,
  prompts or judgments, explain possible effects on existing analyses.
- Update the relevant lockfile with dependency changes. Check license terms
  and preserve copyright notices. Contributions must be yours to share
  under the project's [MIT license](LICENSE).
- Review `git diff --cached` for credentials, local paths and research data.
  Update [the package inventory](scripts/release-files.txt) for added or
  removed files. Each line identifies a file for source only, the Skill
  runtime, or the Skill entry point. All three groups ship in the source ZIP.
- Run `make check`. After committing locally, use `make release-check` to
  exercise the portable archives. Describe tests and open limitations in
  the pull request. Maintainers handle version bumps and releases.
