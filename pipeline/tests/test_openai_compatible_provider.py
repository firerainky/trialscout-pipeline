import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from trial_pipeline.providers import (
    OpenAICompatibleConfig,
    OpenAICompatibleProvider,
    ProviderError,
    ResponseFormatMode,
    load_provider_config,
)


def test_load_provider_config(tmp_path: Path) -> None:
    path = tmp_path / "provider.toml"
    path.write_text(
        """[provider]
base_url = "https://api.example.test"
model = "example-model"
api_key_env = "TEST_PROVIDER_KEY"
response_format_mode = "json_object"
""",
        encoding="utf-8",
    )

    config = load_provider_config(path)

    assert config.base_url == "https://api.example.test"
    assert config.model == "example-model"
    assert config.response_format_mode is ResponseFormatMode.JSON_OBJECT


def test_config_rejects_credential_in_environment_variable_field() -> None:
    with pytest.raises(
        ValidationError,
        match="must be an environment variable name",
    ):
        OpenAICompatibleConfig(
            base_url="https://api.example.test",
            model="example-model",
            api_key_env="sk-secret-key",
        )


def test_config_rejects_insecure_remote_provider_url() -> None:
    with pytest.raises(
        ValidationError,
        match="non-local provider base_url must use https",
    ):
        OpenAICompatibleConfig(
            base_url="http://api.example.test",
            model="example-model",
            api_key_env="TEST_PROVIDER_KEY",
        )

    local = OpenAICompatibleConfig(
        base_url="http://127.0.0.1:11434",
        model="local-model",
    )
    assert local.base_url == "http://127.0.0.1:11434"
    assert local.api_key_env == ""


def test_provider_sends_structured_output_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_PROVIDER_KEY", "secret-value")
    captured: dict[str, Any] = {}

    def fake_post(
        url: str,
        body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> dict[str, Any]:
        captured.update(
            url=url,
            body=body,
            headers=headers,
            timeout=timeout,
        )
        return {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"content": json.dumps({"dimensions": []})},
                }
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }

    config = OpenAICompatibleConfig(
        base_url="https://api.example.test",
        model="example-model",
        api_key_env="TEST_PROVIDER_KEY",
    )
    provider = OpenAICompatibleProvider(config, post_json=fake_post)

    response, usage = provider.complete_json(
        prompt="Compare the documents.",
        response_schema={"type": "object"},
    )

    assert response == {"dimensions": []}
    assert usage == {"prompt_tokens": 100, "completion_tokens": 20}
    assert captured["url"] == "https://api.example.test/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer secret-value"
    assert captured["body"]["response_format"]["type"] == "json_schema"
    assert captured["body"]["messages"][1]["content"] == "Compare the documents."
    assert "secret-value" not in json.dumps(captured["body"])


def test_json_object_mode_embeds_schema_in_prompt() -> None:
    captured: dict[str, Any] = {}

    def fake_post(
        url: str,
        body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> dict[str, Any]:
        captured.update(body=body)
        return {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {"content": '{"dimensions": []}'},
                }
            ]
        }

    provider = OpenAICompatibleProvider(
        OpenAICompatibleConfig(
            base_url="https://api.example.test",
            model="example-model",
            response_format_mode="json_object",
        ),
        post_json=fake_post,
    )
    schema = {
        "type": "object",
        "properties": {"dimensions": {"type": "array"}},
        "required": ["dimensions"],
    }

    provider.complete_json(prompt="Compare the documents.", response_schema=schema)

    assert captured["body"]["response_format"] == {"type": "json_object"}
    user_prompt = captured["body"]["messages"][1]["content"]
    assert user_prompt.startswith("Compare the documents.")
    assert "## Required output JSON Schema" in user_prompt
    assert '"required": [' in user_prompt
    assert '"dimensions"' in user_prompt


def test_provider_requires_configured_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MISSING_PROVIDER_KEY", raising=False)
    provider = OpenAICompatibleProvider(
        OpenAICompatibleConfig(
            base_url="https://api.example.test",
            model="example-model",
            api_key_env="MISSING_PROVIDER_KEY",
        ),
        post_json=lambda *_args: {},
    )

    with pytest.raises(ProviderError, match="environment variable is not set") as error:
        provider.complete_json(prompt="prompt", response_schema={"type": "object"})

    assert error.value.code == "CREDENTIAL_MISSING"


def test_provider_rejects_invalid_response_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_PROVIDER_KEY", "secret-value")
    provider = OpenAICompatibleProvider(
        OpenAICompatibleConfig(
            base_url="https://api.example.test",
            model="example-model",
            api_key_env="TEST_PROVIDER_KEY",
        ),
        post_json=lambda *_args: {"choices": []},
    )

    with pytest.raises(ProviderError) as error:
        provider.complete_json(prompt="prompt", response_schema={"type": "object"})

    assert error.value.code == "RESPONSE_CONTENT_INVALID"
