"""Initialize local settings and check configuration without printing credentials."""

import argparse
import os
import shutil
import subprocess
from pathlib import Path

from trial_pipeline.providers.openai_compatible import load_provider_config

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = {
    "tool/.env": "tool/.env.example",
    "pipeline/configs/provider.toml": "pipeline/configs/provider.example.toml",
}


def initialize(root: Path) -> None:
    for target, template in TEMPLATES.items():
        content = (root / template).read_bytes()
        try:
            with open(
                root / target,
                "xb",
                opener=lambda path, flags: os.open(path, flags, 0o600),
            ) as handle:
                handle.write(content)
        except FileExistsError:
            print(f"Kept     {target}")
        else:
            print(f"Created  {target}")


def check(root: Path) -> None:
    print("Local checks only. No provider requests or key validation.")
    if shutil.which("node") and (root / "tool/node_modules/dotenv").is_dir():
        result = subprocess.run(
            ["node", "check-settings.js"],
            cwd=root / "tool",
            capture_output=True,
            check=False,
            text=True,
        )
        print(
            result.stdout.strip()
            if result.returncode == 0
            else "Discovery: check Node.js 22.13+ and run make setup"
        )
    else:
        print("Discovery: install Node.js 22.13+ and run make setup")
    path = root / "pipeline/configs/provider.toml"
    if not path.exists():
        print("AI comparison: run make config")
        return
    try:
        config = load_provider_config(path)
    except (TypeError, ValueError, OSError):
        print("AI comparison: invalid provider.toml, check the example template")
        return
    if (
        config.base_url == "https://api.example.com"
        or config.model == "replace-with-model-name"
    ):
        print("AI comparison: set base_url and model in provider.toml")
    elif config.api_key_env and not os.getenv(config.api_key_env, "").strip():
        print("AI comparison: export the variable named in api_key_env")
    else:
        print("AI comparison: settings present")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "check"])
    args = parser.parse_args()
    if args.action == "init":
        initialize(ROOT)
    else:
        check(ROOT)
