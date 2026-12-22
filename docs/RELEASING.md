# Prepare a release

All Make targets build locally. The CI workflow has read-only repository
permissions. Pushes to main and pull requests run the checks. A manual run
also retains two ZIPs and their checksums for seven days. No workflow
creates a tag, publishes a release or uploads to a package registry.

## Candidate checklist

1. Use a clean full clone with Git, Gitleaks 8.24.3, uv, Node.js 22.13+, npm and Make. Review
   `git status`, the Git history and the explicit [inventory](../scripts/release-files.txt).
   Reject credentials, real trials, private paths and unpublished materials.
   Check third-party notices, dependency licenses and advisories.
2. Synchronize the version in `pipeline/pyproject.toml`, `pipeline/uv.lock`,
   `tool/package.json`, `tool/package-lock.json`, `CITATION.cff` and
   `CHANGELOG.md`. Run `uv lock --project pipeline` after Python metadata
   changes. Preserve upstream attribution. Review any changes to the rubric,
   PDF parser and prompts for reproducibility.
3. Commit reviewed files locally. From the root run:

```sh
make audit
make setup
make check
make demo-offline
uvx --python 3.12 cffconvert==2.0.0 --validate
make release DIST=dist/candidate
uv run --project pipeline --locked python scripts/check_release.py dist/candidate
```

The builder reads regular files from HEAD. Untracked and ignored files are
excluded. Existing bundles are never replaced. Choose a fresh DIST for each
build. Verification rebuilds both ZIPs, compares their bytes and SHA-256
manifest, installs the unpacked Skill, checks both CLI help commands and
runs the source demo twice. Downloads may be required. No provider keys
are needed. `make release-check` performs the build and verification in a
fresh temporary directory. `make package-skill` builds only the Skill.

4. Inspect both archives and scan Git history and the unpacked files for
   secrets using redacted output. See [known upstream findings](../SECURITY.md#scanning-scope). Check README links. Test on a clean host.
   Verify downloaded files against the separately obtained checksum manifest,
   e.g. `shasum -a 256 -c SHA256SUMS` in the download directory on macOS.
   Hashes detect file changes but do not authenticate the publisher.
5. Before public release confirm project ownership, citation authors and
   the canonical repository URL. Enable and test a private reporting channel.
   Resolve security findings. Replace the changelog's unreleased marker with
   the actual date and update citation metadata. Rebuild and verify from
   the final commit. Review CI on the hosting service before publishing.

## Distribution after approval

Use a version tag matching the verified commit. Prepare draft notes from
the changelog, including compatibility limits and the exact commit ID.
Attach the verified source ZIP, Skill ZIP and SHA256SUMS as separate files.
The Skill contains one top-level `trialscout-workflow/` directory. Extract it
under a compatible agent's skills directory. Read `SKILL.md` first. The
bundled runtime includes source, templates and lockfiles. Dependencies and
user credentials are installed separately. Keep local credentials when updating.

For a faulty release, mark the affected version clearly, advise users which
version to use, and distribute a corrected version with fresh checksums.
Do not silently replace a published artifact.

For repository settings, author confirmation and DOI handling see the
[GitHub and Zenodo handoff](PUBLISHING.md). Keep a copy of the generated
`RELEASE-DRAFT.md` alongside the candidate. It records the target commit and
hashes for review. Regenerate the draft after any change to the release.
