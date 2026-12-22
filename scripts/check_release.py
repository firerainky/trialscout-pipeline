"""Check both archives and exercise the installed Skill in a temporary directory."""

import argparse
import hashlib
import os
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

from package_trialscout_skill import REPO, SKILL, archive, draft, inventory, version


def run(*command: str, cwd: Path) -> None:
    env = os.environ.copy()
    for key in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "PYTHONPATH"):
        env.pop(key, None)
    subprocess.run(command, cwd=cwd, env=env, check=True, stdout=subprocess.DEVNULL)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    directory = parser.parse_args().directory.resolve()
    files = inventory()
    release = version()
    expected = ""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for source, filename in [
            (True, f"trialscout-{release}-source.zip"),
            (False, f"{SKILL}-{release}.zip"),
        ]:
            path = directory / filename
            reference = root / filename
            archive(files, reference, source, release)
            if reference.read_bytes() != path.read_bytes():
                raise SystemExit(f"Build mismatch: {filename}")
            expected += f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {filename}\n"
            with ZipFile(path) as bundle:
                bundle.extractall(root)
        if (directory / "SHA256SUMS").read_bytes() != expected.encode():
            raise SystemExit("SHA256SUMS mismatch")
        if (directory / "RELEASE-DRAFT.md").read_bytes() != draft(
            release, expected
        ).encode():
            raise SystemExit("Draft does not match this revision and its checksums")
        runtime = root / SKILL / "runtime"
        for name in ("LICENSE", "NOTICE", "PRIVACY.md", "SECURITY.md", "CITATION.cff"):
            if (runtime / name).read_bytes() != (REPO / name).read_bytes():
                raise SystemExit(f"Missing or different notice: {name}")
        run("uv", "sync", "--project", "pipeline", "--locked", "--no-dev", cwd=runtime)
        run(
            "uv",
            "run",
            "--project",
            "pipeline",
            "--locked",
            "--no-dev",
            "trial-pipeline",
            "--help",
            cwd=runtime,
        )
        run(
            "uv",
            "run",
            "--project",
            "pipeline",
            "--locked",
            "--no-dev",
            "trial-pipeline",
            "convert-trialscout",
            "--input",
            "pipeline/tests/fixtures/trialscout_live_payload.json",
            "--output-dir",
            "workspace/smoke",
            cwd=runtime,
        )
        if len(list((runtime / "workspace/smoke/reviews").glob("*/review.json"))) != 1:
            raise SystemExit("Expected one synthetic review in the installed Skill")
        run("npm", "ci", "--omit=dev", "--no-audit", "--no-fund", cwd=runtime / "tool")
        run("node", "src/runner/live.js", "--help", cwd=runtime / "tool")
        run("make", "demo", cwd=root / f"trialscout-{release}")
        run("make", "demo-offline", cwd=root / f"trialscout-{release}")
    print("Verified both ZIPs, checksums, runtime entry points and offline demo.")


if __name__ == "__main__":
    main()
