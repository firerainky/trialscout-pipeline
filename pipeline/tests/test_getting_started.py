"""Acceptance checks for the public quick start."""

import runpy
import socket
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_offline_demo_matches_public_report_and_preserves_previous_run(
    tmp_path, monkeypatch
):
    def no_connection(*args, **kwargs):
        raise AssertionError("The offline demo tried to connect to a network")

    monkeypatch.setattr(socket.socket, "connect", no_connection)
    demo = runpy.run_path(str(ROOT / "scripts/demo.py"))
    first = demo["run"](tmp_path)
    expected = (ROOT / "examples/report.md").read_text(encoding="utf-8")
    assert first.read_text(encoding="utf-8") == expected
    first.write_text("Local notes", encoding="utf-8")
    second = demo["run"](tmp_path)
    assert second != first
    assert second.read_text(encoding="utf-8") == expected
    assert first.read_text(encoding="utf-8") == "Local notes"


def test_config_preserves_existing_settings_and_hides_invalid_input(tmp_path, capsys):
    settings = runpy.run_path(str(ROOT / "scripts/settings.py"))
    for name in settings["TEMPLATES"].values():
        template = tmp_path / name
        template.parent.mkdir(parents=True, exist_ok=True)
        template.write_bytes((ROOT / name).read_bytes())
    settings["initialize"](tmp_path)
    for name, template in settings["TEMPLATES"].items():
        target = tmp_path / name
        assert target.read_bytes() == (ROOT / template).read_bytes()
        target.write_text("private-local-value", encoding="utf-8")
    settings["initialize"](tmp_path)
    settings["check"](tmp_path)
    for name in settings["TEMPLATES"]:
        assert (tmp_path / name).read_text(encoding="utf-8") == "private-local-value"
    output = capsys.readouterr()
    assert "invalid provider.toml" in output.out
    assert "private-local-value" not in output.out + output.err
