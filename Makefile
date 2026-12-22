UV = uv run --project pipeline --locked
DEMO = $(UV) --no-dev

.PHONY: help demo demo-offline setup config doctor test

help:
	@echo "make audit         Audit dependencies and scan committed files (requires Gitleaks)"
	@echo "make demo          Run a synthetic review (uv only)"
	@echo "make demo-offline  Repeat with networking disabled in uv"
	@echo "make setup         Install Python and Node dependencies and create local configs"
	@echo "make config        Create missing config files without replacing existing files"
	@echo "make doctor        Check local settings without contacting providers"
	@echo "make test          Run Python and Node tests after setup"
	@echo "make check         Run tests and static checks"
	@echo "make package-skill Build a standalone Skill ZIP"
	@echo "make release       Build versioned local ZIPs and checksums"
	@echo "make release-check Build and verify in a temporary directory"

demo:
	$(DEMO) python scripts/demo.py

demo-offline:
	$(DEMO) --offline python scripts/demo.py

setup:
	@node -e 'const [major,minor]=process.versions.node.split(".").map(Number); if(major<22 || (major===22 && minor<13)){console.error("Node.js 22.13+ required");process.exit(1)}'
	uv sync --project pipeline --locked
	npm ci --prefix tool --no-fund --no-audit
	$(MAKE) config

config:
	$(UV) --no-dev python scripts/settings.py init

doctor:
	$(UV) --no-dev python scripts/settings.py check

test:
	$(UV) pytest pipeline/tests -q
	npm test --prefix tool

DIST ?= dist
.PHONY: check package-skill release release-check

check: test
	$(UV) ruff check --select E9,F,B020,PLR1704 pipeline/src pipeline/tests scripts
	$(UV) python -m compileall -q pipeline/src scripts

package-skill:
	$(UV) python scripts/package_trialscout_skill.py "$(DIST)/trialscout-workflow.zip"

release:
	$(UV) python scripts/package_trialscout_skill.py --release "$(DIST)"

release-check:
	@set -eu; dir=$$(mktemp -d); \
	$(MAKE) release DIST="$$dir"; \
	$(UV) python scripts/check_release.py "$$dir"; \
	echo "Verified packages in $$dir"

.PHONY: audit
audit:
	sh scripts/audit.sh
