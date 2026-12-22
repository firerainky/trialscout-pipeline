"""Build deterministic ZIPs from reviewed files in a clean Git checkout."""

import argparse
import hashlib
import json
import re
import subprocess
import tomllib
from pathlib import Path
from zipfile import ZipFile, ZipInfo

REPO = Path(__file__).resolve().parents[1]
SKILL = "trialscout-workflow"
ENTRY = f".agents/skills/{SKILL}/SKILL.md"
INVENTORY = "scripts/release-files.txt"


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=REPO)


def inventory() -> dict[str, str]:
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("Commit tracked changes before packaging.")
    files = {}
    for row in (REPO / INVENTORY).read_text(encoding="utf-8").splitlines():
        group, name = row.split(maxsplit=1)
        if group not in {"source", "runtime", "entry"} or name in files:
            raise SystemExit(f"Invalid inventory row: {row}")
        if (group == "entry") != (name == ENTRY):
            raise SystemExit("Unexpected Skill entry point")
        if (
            not re.fullmatch(r"[a-zA-Z0-9_./-]+", name)
            or name.startswith("/")
            or ".." in name
        ):
            raise SystemExit(f"Unsafe path: {name}")
        path = Path(name)
        if path.name in {".env", "provider.toml", "regcheck.toml"} or set(
            path.parts
        ) & {
            ".git",
            ".trialscout",
            "workspace",
            "node_modules",
            ".venv",
            "raw",
            "datasets",
        }:
            raise SystemExit(f"Private path: {name}")
        files[name] = group
    tracked = set()
    for item in git("ls-tree", "-r", "-z", "HEAD").decode().rstrip("\0").split("\0"):
        header, name = item.split("\t", 1)
        if not header.startswith(("100644 blob ", "100755 blob ")):
            raise SystemExit(f"Only regular files are supported: {name}")
        tracked.add(name)
    if tracked != set(files):
        raise SystemExit(
            f"Review {INVENTORY}, unmatched files: {sorted(tracked ^ set(files))}"
        )
    return files


def version() -> str:
    project = tomllib.loads((REPO / "pipeline/pyproject.toml").read_text())["project"]
    value = project["version"]
    package = json.loads((REPO / "tool/package.json").read_text())
    lock = json.loads((REPO / "tool/package-lock.json").read_text())
    if not re.fullmatch(r"\d+\.\d+\.\d+", value) or any(
        obj["version"] != value for obj in [package, lock, lock["packages"][""]]
    ):
        raise SystemExit("Check Python and Node release versions")
    if f'version: "{value}"' not in (REPO / "CITATION.cff").read_text().splitlines():
        raise SystemExit("Update CITATION.cff version")
    if f"## {value} " not in (REPO / "CHANGELOG.md").read_text():
        raise SystemExit("Update CHANGELOG.md")
    title = (REPO / "README.md").read_text(encoding="utf-8").splitlines()[0]
    if (
        not title.startswith("# ")
        or title
        != (REPO / "README.zh-CN.md").read_text(encoding="utf-8").splitlines()[0]
    ):
        raise SystemExit("Check both README titles")
    if f'title: "{title[2:]}"' not in (REPO / "CITATION.cff").read_text().splitlines():
        raise SystemExit("Check CITATION.cff title")
    return value


def archive(files: dict[str, str], output: Path, source: bool, release: str) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "x") as bundle:
        for name, group in sorted(files.items()):
            if source:
                member = f"trialscout-{release}/{name}"
            elif group == "entry":
                member = f"{SKILL}/SKILL.md"
            elif group == "runtime":
                member = f"{SKILL}/runtime/{name}"
            else:
                continue
            info = ZipInfo(member)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, git("show", f"HEAD:{name}"))
    print(output)


def draft(release: str, checksums: str) -> str:
    title = (REPO / "README.md").read_text(encoding="utf-8").splitlines()[0][2:]
    revision = git("rev-parse", "HEAD").decode().strip()
    return f"""# {title} v{release} · Draft / 发布草稿

Target commit `{revision}`

## English

Review trial–publication links and compare registered outcomes with published
evidence. This independent MIT edition extends Love Ahnström's TrialScout discovery
engine with a review and comparison pipeline. Git history preserves upstream
research materials. The release ZIPs exclude them.

- Download `trialscout-{release}-source.zip` and run `make demo` from the
  extracted folder with uv and Make. First use may download dependencies.
- For agent use, extract `trialscout-workflow-{release}.zip` into your skills
  directory and follow SKILL.md. Live discovery also needs Node.js 22.13+,
  npm and your own service credentials.
- The fictional demo uses preset judgments. It demonstrates one discrepancy
  and five dimensions with insufficient evidence. Check original evidence
  before interpreting real results. External services may receive private
  data and charge fees. Read PRIVACY.md before submitting any material.

## 简体中文

本版本在 Love Ahnström 的 TrialScout 检索引擎上扩展审核与比对流程，采用 MIT 许可证。
Git 历史保留原版研究资料，发布 ZIP 不包含这些资料。
可审核试验与论文的关联，并对照注册结局和发表证据。

- 下载并解压 `trialscout-{release}-source.zip`。安装 uv 和 Make 后，在根目录
  运行 `make demo`。首次运行可能需要下载依赖。
- 使用 Agent 时，将 `trialscout-workflow-{release}.zip` 解压到技能目录，
  按 SKILL.md 配置。在线检索还需要 Node.js 22.13+、npm 和自己的服务凭据。
- 合成演示使用预设判断，展示一项差异和五项证据不足的维度。
  研究使用前请核实原始证据。在线服务可能接收私有材料并收费，
  提交前请阅读 PRIVACY.md。

## SHA-256

```text
{checksums.rstrip()}
```
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("output", nargs="?", type=Path, help="New Skill ZIP")
    target.add_argument(
        "--release", type=Path, help="Directory for both ZIPs and hashes"
    )
    args = parser.parse_args()
    files = inventory()
    release = version()
    if args.output:
        archive(files, args.output, False, release)
        return
    directory = args.release
    source = directory / f"trialscout-{release}-source.zip"
    skill = directory / f"{SKILL}-{release}.zip"
    sums = directory / "SHA256SUMS"
    notes = directory / "RELEASE-DRAFT.md"
    if any(p.exists() for p in (source, skill, sums, notes)):
        raise SystemExit("Choose a fresh output directory to preserve existing builds.")
    archive(files, source, True, release)
    archive(files, skill, False, release)
    with sums.open("x", encoding="ascii", newline="\n") as stream:
        for path in (source, skill):
            stream.write(
                f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
            )
    print(sums)
    with notes.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(draft(release, sums.read_text(encoding="ascii")))
    print(notes)


if __name__ == "__main__":
    main()
