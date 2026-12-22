# GitHub and Zenodo handoff

This checklist covers public distribution after the [local build](RELEASING.md).
The local commands do not create remotes, tags, releases or deposits.

## Repository profile

Use the first heading of the English README for the display name.
Suggested repository slug: `trialscout-pipeline`. Confirm availability before use.
Suggested description for GitHub:

> Discover clinical trial publications, review trial–paper links and compare registered outcomes with published evidence. Includes a reproducible offline demo.

Suggested topics include `clinical-trials`, `evidence-synthesis`,
`research-transparency`, `systematic-review`, `python` and `nodejs`.

## Before making the project public

- Confirm the new repository's owner and name. Keep upstream attribution in
  NOTICE and under references in CITATION.cff. Do not put the upstream URL
  in the top-level repository-code field for this edition.
- Confirm the citation byline with contributors. Record only verified ORCIDs
  and affiliations. Add the new HTTPS repository URL as top-level
  `repository-code` once assigned. Do not substitute a Git username for a
  person's bibliographic name without their consent.
- Complete the local release checklist, including license review, a fresh
  history scan and an inspection of both archives. Review which branches and
  tags will be public. Preserve the public upstream ancestry through `9bc5fe9`. Never
  publish private development refs. A full clone includes historical upstream
  research files. The distribution ZIPs omit those files.
- Once authorized, create a GitHub fork of the upstream project under the
  intended account. This local checkout alone does not create a GitHub fork.
  Check the target owner, compare the fork branch with this checkout, and
  reconcile new upstream commits before any push. Do not force-push. This
  checkout has no remote and sets `push.default=nothing` locally.
- Confirm the security contact, enable private reporting where available,
  and check the CI result for the exact revision. Protect main with the
  successful checks after they have run. Keep repository write permissions
  out of untrusted workflows.

## Archiving when authorized

1. Use [CITATION.cff](../CITATION.cff) for both platforms. Zenodo
   [gives .zenodo.json precedence](https://help.zenodo.org/docs/vcs/describe-software/zenodo-json/).
   A second metadata file is intentionally omitted.
2. Before publishing the GitHub release, have the repository owner
   [connect the repository to Zenodo](https://help.zenodo.org/docs/vcs/enable-repository/).
   Confirm the exact account and repository. Check the license, title, author
   list and version against the [Zenodo citation guidance](https://help.zenodo.org/docs/vcs/describe-software/citation-file/).
3. Use the verified commit for the release tag. Review the generated bilingual
   notes and remove the draft marker only after approval. Upload the source
   ZIP, Skill ZIP and SHA256SUMS from that build. GitHub's automatically
   generated source downloads are separate from these checksummed files.
4. After publication, inspect the Zenodo record and its file list. Verify
   the version, creators, license and actual archived content. Do not assume
   the separate Skill attachment is archived. Check for an existing record
   before attempting another deposit.
5. Record the assigned version DOI in the release notes and use it when
   citing this exact release. Use the concept DOI for a project-wide link
   only if one was issued. Keep version-specific identifiers out of future
   release metadata. Never move a published tag to add a DOI.
