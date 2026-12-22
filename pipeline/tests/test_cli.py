from pathlib import Path

import pytest

from trial_pipeline import cli


def test_entrypoint_renders_expected_error_without_traceback(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = cli.entrypoint(
        [
            "review",
            "show",
            "missing__review",
            "--workspace",
            str(tmp_path),
        ]
    )

    assert exit_code == 1
    error = capsys.readouterr().err
    assert error.startswith("error: could not read review:")
    assert "TRIAL_PIPELINE_DEBUG=1" in error
    assert "Traceback" not in error


def test_entrypoint_debug_mode_preserves_exception(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TRIAL_PIPELINE_DEBUG", "1")

    with pytest.raises(ValueError, match="could not read review"):
        cli.entrypoint(
            [
                "review",
                "show",
                "missing__review",
                "--workspace",
                str(tmp_path),
            ]
        )


def test_entrypoint_handles_keyboard_interrupt(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def interrupt(_argv: object = None) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "main", interrupt)

    assert cli.entrypoint([]) == 130
    assert capsys.readouterr().err == "error: interrupted\n"
