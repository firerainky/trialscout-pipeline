# Security policy

Security fixes target the current main branch before the first release and
the latest stable version after release. Older versions may require upgrading.

## Report privately

On the hosting repository, use **Security → Report a vulnerability** when
available. See [GitHub's private reporting instructions](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability).
If unavailable, request a private contact from the maintainer without
posting details. For a locally distributed copy, contact the person who
provided it privately. Do not send reports about this edition to upstream.

Include the version or commit, affected component, impact, and minimal
reproduction using fabricated inputs. Withhold live credentials, patient
information, private papers, raw prompts and account exports. Coordinate
public disclosure with the maintainer. No response deadline is guaranteed.

## Local operation

- Run the CLI in a trusted workspace. Treat registry content, retrieved text,
  model output and suggested commands as untrusted input. Inspect them before
  acting, especially when using an agent.
- The development HTTP server binds to 127.0.0.1 and checks Host, Origin
  and cross-site Fetch Metadata. It has no authentication. Keep it local
  and do not expose it through a proxy or tunnel. CLI use requires no server.
- Keep provider settings local. If a credential is exposed, revoke or rotate
  it with the provider, check usage, and notify affected parties privately.
  Removing a committed file leaves earlier Git copies intact.
- Review [data handling](PRIVACY.md) before sharing logs or uploading papers.

## Scanning scope

Run `make audit` in a full Git checkout with Gitleaks 8.24.3, uv, npm and
network access to package advisory services. It scans the complete committed
snapshot and changes since the public upstream baseline `9bc5fe9`. It checks
locked npm and Python dependencies, including development and demo tools.
Scanner results are time-dependent. Review uncommitted files separately.

The original upstream history is preserved. A full-history scan flags six
copies of one expired institutional link in upstream CSVs from `e37aed3`.
The embedded expiry is in February 2023. Those files are excluded from
current packages. Do not redistribute old research snapshots as examples.
Do not share raw scanner output. No JWT rule or file pattern is disabled.

The Node lockfile overrides parse5 and css-what to patched major versions.
Test the registry parsers and Crossref extraction after dependency upgrades.
Remove overrides once the upstream packages accept patched releases directly.
