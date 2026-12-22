"""Minimal OpenAI-compatible structured-output HTTP provider."""

from __future__ import annotations

import json
import os
import re
import tomllib
from collections.abc import Callable
from enum import StrEnum
from http.client import IncompleteRead, RemoteDisconnected
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from pydantic import Field, field_validator

from ..models import FrozenModel

PostJSON = Callable[[str, dict[str, Any], dict[str, str], float], dict[str, Any]]
ENVIRONMENT_VARIABLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, code: str = "PROVIDER_ERROR") -> None:
        super().__init__(message)
        self.code = code


class ResponseFormatMode(StrEnum):
    JSON_SCHEMA = "json_schema"
    JSON_OBJECT = "json_object"


class OutputTokenParameter(StrEnum):
    MAX_TOKENS = "max_tokens"
    MAX_COMPLETION_TOKENS = "max_completion_tokens"


class OpenAICompatibleConfig(FrozenModel):
    base_url: str = Field(min_length=1)
    chat_completions_path: str = "/v1/chat/completions"
    model: str = Field(min_length=1)
    api_key_env: str = ""
    timeout_seconds: float = Field(default=180, gt=0)
    temperature: float = Field(default=0, ge=0, le=2)
    max_output_tokens: int = Field(default=8192, ge=1)
    output_token_parameter: OutputTokenParameter = OutputTokenParameter.MAX_TOKENS
    response_format_mode: ResponseFormatMode = ResponseFormatMode.JSON_SCHEMA

    @field_validator("base_url", "model")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("value cannot be blank")
        return value

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("base_url must use http or https")
        if parsed.scheme == "http" and parsed.hostname not in {
            "localhost",
            "127.0.0.1",
            "::1",
        }:
            raise ValueError("non-local provider base_url must use https")
        return value.rstrip("/")

    @field_validator("chat_completions_path")
    @classmethod
    def normalize_path(cls, value: str) -> str:
        value = value.strip()
        if not value.startswith("/") or "?" in value or "#" in value:
            raise ValueError("chat_completions_path must be an absolute URL path")
        return value

    @field_validator("api_key_env")
    @classmethod
    def validate_api_key_environment(cls, value: str) -> str:
        value = value.strip()
        if value and not ENVIRONMENT_VARIABLE_RE.fullmatch(value):
            raise ValueError("api_key_env must be an environment variable name")
        return value


def load_provider_config(path: Path) -> OpenAICompatibleConfig:
    try:
        with path.resolve().open("rb") as stream:
            document = tomllib.load(stream)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"could not read provider config: {path}") from exc

    provider = document.get("provider")
    if not isinstance(provider, dict):
        raise TypeError("provider config requires a [provider] table")
    return OpenAICompatibleConfig.model_validate(provider)


def _post_json(
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
) -> dict[str, Any]:
    request = Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise ProviderError(
            "provider rejected request",
            code=f"HTTP_{exc.code}",
        ) from exc
    except TimeoutError as exc:
        raise ProviderError("provider request timed out", code="TIMEOUT") from exc
    except (URLError, RemoteDisconnected, IncompleteRead, ConnectionError) as exc:
        raise ProviderError("provider connection failed", code="CONNECTION") from exc
    except json.JSONDecodeError as exc:
        raise ProviderError(
            "provider returned invalid JSON", code="INVALID_JSON"
        ) from exc

    if not isinstance(payload, dict):
        raise ProviderError(
            "provider returned a non-object response",
            code="INVALID_RESPONSE",
        )
    return payload


class OpenAICompatibleProvider:
    def __init__(
        self,
        config: OpenAICompatibleConfig,
        *,
        post_json: PostJSON = _post_json,
    ) -> None:
        self.config = config
        self._post_json = post_json
        self.identity = f"openai-compatible:{config.model}"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if not self.config.api_key_env:
            return headers

        api_key = os.environ.get(self.config.api_key_env)
        if not api_key:
            raise ProviderError(
                f"credential environment variable is not set: "
                f"{self.config.api_key_env}",
                code="CREDENTIAL_MISSING",
            )
        headers["Authorization"] = f"Bearer {api_key}"
        return headers

    def complete_json(
        self,
        *,
        prompt: str,
        response_schema: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, int]]:
        if self.config.response_format_mode is ResponseFormatMode.JSON_SCHEMA:
            response_format: dict[str, Any] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "trial_publication_comparison",
                    "strict": True,
                    "schema": response_schema,
                },
            }
            user_prompt = prompt
        else:
            response_format = {"type": "json_object"}
            rendered_schema = json.dumps(
                response_schema,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            user_prompt = f"""{prompt.rstrip()}

## Required output JSON Schema

Use the exact property names and structure in this schema. Return only the JSON
object, without Markdown fences or explanatory text.

```json
{rendered_schema}
```
"""

        body: dict[str, Any] = {
            "model": self.config.model,
            "temperature": self.config.temperature,
            self.config.output_token_parameter.value: self.config.max_output_tokens,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a clinical trial registration-publication reviewer. "
                        "Return only JSON that satisfies the supplied schema."
                    ),
                },
                {"role": "user", "content": user_prompt},
            ],
            "response_format": response_format,
        }
        result = self._post_json(
            f"{self.config.base_url}{self.config.chat_completions_path}",
            body,
            self._headers(),
            self.config.timeout_seconds,
        )

        try:
            choice = result["choices"][0]
            if choice.get("finish_reason") == "length":
                raise ProviderError(
                    "provider output reached the token limit",
                    code="OUTPUT_TRUNCATED",
                )
            content = choice["message"]["content"]
            parsed = json.loads(content) if isinstance(content, str) else content
        except ProviderError:
            raise
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ProviderError(
                "provider response does not contain valid JSON content",
                code="RESPONSE_CONTENT_INVALID",
            ) from exc

        if not isinstance(parsed, dict):
            raise ProviderError(
                "provider structured response is not an object",
                code="RESPONSE_NOT_OBJECT",
            )

        usage = {
            key: int(value)
            for key, value in (result.get("usage") or {}).items()
            if isinstance(value, int) and not isinstance(value, bool)
        }
        return parsed, usage
