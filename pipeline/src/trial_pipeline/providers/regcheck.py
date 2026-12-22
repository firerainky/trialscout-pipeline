"""Authenticated client and configuration for the hosted RegCheck API."""

from __future__ import annotations

import csv
import json
import mimetypes
import os
import re
import subprocess
import tempfile
import tomllib
import uuid
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from pydantic import Field, field_validator

from ..models import FrozenModel

ENVIRONMENT_VARIABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
SUPPORTED_UPLOAD_SUFFIXES = {".pdf", ".docx", ".txt", ".html", ".htm", ".xml"}


class RegCheckError(RuntimeError):
    """A user-facing error that never includes the API credential."""


class RegCheckConfig(FrozenModel):
    base_url: str = "https://regcheck.app"
    api_key_env: str = "REGCHECK_API_KEY"
    client: str = "openai"
    parser_choice: str = "pymupdf"
    reasoning_effort: str | None = "low"
    append_previous_output: bool = False
    visibility: str = "private"
    timeout_seconds: float = Field(default=60, gt=0)
    max_upload_mib: int = Field(default=20, ge=1)
    upload_transport: str = "urllib"

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("base_url must use http or https")
        if parsed.scheme == "http" and parsed.hostname not in {
            "localhost",
            "127.0.0.1",
            "::1",
        }:
            raise ValueError("non-local RegCheck base_url must use https")
        return value

    @field_validator("api_key_env")
    @classmethod
    def validate_api_key_env(cls, value: str) -> str:
        value = value.strip()
        if not ENVIRONMENT_VARIABLE_RE.fullmatch(value):
            raise ValueError("api_key_env must be an environment variable name")
        return value

    @field_validator("client", "parser_choice", "visibility")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("value cannot be blank")
        return value

    @field_validator("upload_transport")
    @classmethod
    def validate_upload_transport(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in {"urllib", "curl"}:
            raise ValueError("upload_transport must be urllib or curl")
        return value


def load_regcheck_config(path: Path) -> RegCheckConfig:
    try:
        with path.resolve().open("rb") as stream:
            document = tomllib.load(stream)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"could not read RegCheck config: {path}") from exc
    section = document.get("regcheck")
    if not isinstance(section, dict):
        raise TypeError("RegCheck config requires a [regcheck] table")
    return RegCheckConfig.model_validate(section)


def load_dimensions_csv(path: Path) -> list[dict[str, str]]:
    try:
        with path.resolve().open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames or not {"dimension", "definition"}.issubset(
                reader.fieldnames
            ):
                raise ValueError(
                    "dimensions CSV must contain dimension and definition columns"
                )
            dimensions = [
                {
                    "dimension": (row.get("dimension") or "").strip(),
                    "definition": (row.get("definition") or "").strip(),
                }
                for row in reader
                if (row.get("dimension") or "").strip()
            ]
    except OSError as exc:
        raise ValueError(f"could not read dimensions CSV: {path}") from exc
    if not dimensions or any(not item["definition"] for item in dimensions):
        raise ValueError("dimensions CSV contains an empty dimension or definition")
    return dimensions


@dataclass(frozen=True)
class RegCheckClient:
    api_key: str
    config: RegCheckConfig

    @classmethod
    def from_config(cls, config: RegCheckConfig) -> RegCheckClient:
        api_key = os.environ.get(config.api_key_env, "").strip()
        if not api_key:
            raise RegCheckError(
                f"credential environment variable is not set: {config.api_key_env}"
            )
        return cls(api_key=api_key, config=config)

    def list_reports(self) -> Any:
        return self._get_json("/api/v1/reports")

    def submit_comparison(
        self,
        *,
        preregistration: Path,
        paper: Path,
        dimensions: list[dict[str, str]],
        preregistration_filename: str | None = None,
        paper_filename: str | None = None,
    ) -> dict[str, Any]:
        self.validate_submission(preregistration=preregistration, paper=paper)
        fields = {
            "client": self.config.client,
            "parser_choice": self.config.parser_choice,
            "append_previous_output": (
                "yes" if self.config.append_previous_output else "no"
            ),
            "clinical_registration": "no",
            "visibility": self.config.visibility,
            "dimensions_data": json.dumps(dimensions, ensure_ascii=False),
        }
        if self.config.reasoning_effort:
            fields["reasoning_effort"] = self.config.reasoning_effort
        result = self._post_multipart_json(
            "/api/v1/compare",
            fields,
            {
                "preregistration": (
                    preregistration,
                    _validate_upload_filename(
                        preregistration_filename or preregistration.name,
                        ".txt",
                    ),
                ),
                "paper": (
                    paper,
                    _validate_upload_filename(paper_filename or paper.name, ".pdf"),
                ),
            },
        )
        if not isinstance(result, dict) or not isinstance(result.get("task_id"), str):
            raise RegCheckError("RegCheck submission response has no task_id")
        _validate_task_id(result["task_id"])
        return result

    def validate_submission(self, *, preregistration: Path, paper: Path) -> None:
        """Validate local upload inputs without making a network request."""

        max_bytes = self.config.max_upload_mib * 1024 * 1024
        _validate_upload(preregistration, "preregistration", max_bytes)
        _validate_upload(paper, "paper", max_bytes)

    def get_status(self, task_id: str) -> dict[str, Any]:
        result = self._get_json(f"/api/v1/status/{_validate_task_id(task_id)}")
        if not isinstance(result, dict):
            raise RegCheckError("RegCheck returned an invalid status response")
        return result

    def get_report(self, task_id: str) -> dict[str, Any]:
        result = self._get_json(f"/api/v1/reports/{_validate_task_id(task_id)}")
        if not isinstance(result, dict):
            raise RegCheckError("RegCheck returned an invalid report response")
        return result

    def delete_report(self, task_id: str) -> Any:
        """Permanently delete one report owned by the authenticated account."""

        return self._send_json(
            Request(
                f"{self.config.base_url}/api/v1/reports/{_validate_task_id(task_id)}",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Accept": "application/json",
                    "User-Agent": "trial-pipeline/0.1",
                },
                method="DELETE",
            )
        )

    def _get_json(self, path: str) -> Any:
        return self._send_json(
            Request(
                f"{self.config.base_url}{path}",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Accept": "application/json",
                    "User-Agent": "trial-pipeline/0.1",
                },
                method="GET",
            )
        )

    def _post_multipart_json(
        self,
        path: str,
        fields: dict[str, str],
        files: dict[str, tuple[Path, str]],
    ) -> Any:
        content_type, body = _encode_multipart(fields, files)
        if self.config.upload_transport == "curl":
            return self._upload_with_curl(path, content_type, body)
        return self._send_json(
            Request(
                f"{self.config.base_url}{path}",
                data=body,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Accept": "application/json",
                    "Content-Type": content_type,
                    "User-Agent": "trial-pipeline/0.1",
                },
                method="POST",
            )
        )

    def _upload_with_curl(self, path: str, content_type: str, body: bytes) -> Any:
        """Upload through curl without placing the credential in process arguments."""

        with tempfile.NamedTemporaryFile(
            prefix="trial-pipeline-regcheck-", suffix=".bin"
        ) as upload:
            upload.write(body)
            upload.flush()
            try:
                response = subprocess.run(
                    [
                        "curl",
                        "--silent",
                        "--show-error",
                        "--request",
                        "POST",
                        "--connect-timeout",
                        "20",
                        "--max-time",
                        str(self.config.timeout_seconds),
                        "--header",
                        "@-",
                        "--data-binary",
                        f"@{upload.name}",
                        "--write-out",
                        "\n%{http_code}",
                        f"{self.config.base_url}{path}",
                    ],
                    input=(
                        f"Authorization: Bearer {self.api_key}\n"
                        "Accept: application/json\n"
                        f"Content-Type: {content_type}\n"
                    ),
                    text=True,
                    capture_output=True,
                    timeout=self.config.timeout_seconds + 5,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise RegCheckError(
                    "RegCheck upload transport failed; inspect the account before "
                    "retrying"
                ) from exc
        if response.returncode:
            raise RegCheckError(
                f"RegCheck curl upload failed (exit {response.returncode}); inspect "
                "the account before retrying"
            )
        payload, separator, raw_status = response.stdout.rpartition("\n")
        if not separator or not raw_status.isdigit():
            raise RegCheckError(
                "RegCheck upload returned an invalid response; inspect the account "
                "before retrying"
            )
        status = int(raw_status)
        if not 200 <= status < 300:
            raise RegCheckError(f"RegCheck upload returned HTTP {status}")
        try:
            return json.loads(payload)
        except json.JSONDecodeError as exc:
            raise RegCheckError(
                "RegCheck upload returned invalid JSON; inspect the account before "
                "retrying"
            ) from exc

    def _send_json(self, request: Request) -> Any:
        try:
            with urlopen(request, timeout=self.config.timeout_seconds) as response:
                payload = response.read()
        except HTTPError as exc:
            raise RegCheckError(
                f"RegCheck API returned HTTP {exc.code}: {_safe_error_detail(exc)}"
            ) from exc
        except (URLError, TimeoutError, HTTPException, ConnectionError) as exc:
            raise RegCheckError(
                "RegCheck connection failed; if this was a submission, check the "
                "account before retrying"
            ) from exc
        if not payload:
            return None
        try:
            return json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise RegCheckError("RegCheck API returned invalid JSON") from exc


def _validate_upload(path: Path, label: str, max_bytes: int) -> None:
    if not path.is_file():
        raise ValueError(f"{label} file does not exist: {path}")
    if path.suffix.lower() not in SUPPORTED_UPLOAD_SUFFIXES:
        raise ValueError(f"unsupported {label} file type: {path.suffix}")
    size = path.stat().st_size
    if not size:
        raise ValueError(f"{label} file is empty: {path}")
    if size > max_bytes:
        raise ValueError(
            f"{label} file is {size / 1024 / 1024:.1f} MiB, above RegCheck's "
            f"configured {max_bytes / 1024 / 1024:.0f} MiB client limit: {path}"
        )


def _validate_task_id(task_id: str) -> str:
    try:
        return str(uuid.UUID(task_id))
    except (ValueError, AttributeError) as exc:
        raise ValueError("task_id must be a UUID") from exc


def _validate_upload_filename(filename: str, suffix: str) -> str:
    if Path(filename).name != filename or not filename.endswith(suffix):
        raise ValueError(f"invalid RegCheck upload filename: {filename}")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", filename):
        raise ValueError(f"invalid RegCheck upload filename: {filename}")
    return filename


def _encode_multipart(
    fields: dict[str, str], files: dict[str, tuple[Path, str]]
) -> tuple[str, bytes]:
    boundary = f"----trial-pipeline-regcheck-{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields.items():
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                value.encode(),
                b"\r\n",
            ]
        )
    for name, (path, filename) in files.items():
        mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        chunks.extend(
            [
                f"--{boundary}\r\n".encode(),
                (
                    f'Content-Disposition: form-data; name="{name}"; '
                    f'filename="{filename}"\r\n'
                ).encode(),
                f"Content-Type: {mime_type}\r\n\r\n".encode(),
                path.read_bytes(),
                b"\r\n",
            ]
        )
    chunks.append(f"--{boundary}--\r\n".encode())
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


def _safe_error_detail(exc: HTTPError) -> str:
    try:
        parsed = json.loads(exc.read(4096).decode("utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return "request failed"
    if isinstance(parsed, dict):
        for key in ("error", "message", "detail"):
            value = parsed.get(key)
            if isinstance(value, str) and value:
                return value[:500]
    return "request failed"
