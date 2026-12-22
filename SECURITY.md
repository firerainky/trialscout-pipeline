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
- The optional development HTTP server enables CORS and does not restrict
  its listener to localhost. Keep it off shared networks. The demo and CLI
  do not require it.
- Keep provider settings local. If a credential is exposed, revoke or rotate
  it with the provider, check usage, and notify affected parties privately.
  Removing a committed file leaves earlier Git copies intact.
- Review [data handling](PRIVACY.md) before sharing logs or uploading papers.
