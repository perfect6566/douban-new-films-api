from __future__ import annotations

import pytest

from app.config import Settings


def test_settings_defaults() -> None:
    settings = Settings(_env_file=None)

    assert settings.app_name == "Douban Top 10 API"
    assert settings.api_prefix == "/api/v1"
    assert settings.cache_ttl_seconds == 600
    assert settings.request_timeout_seconds == 10.0
    assert settings.http_retries == 1
    assert settings.retry_backoff_seconds == 0.5
    assert settings.serve_stale_on_error is True


def test_settings_reads_prefixed_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOUBAN_TOP10_CACHE_TTL_SECONDS", "42")
    monkeypatch.setenv("DOUBAN_TOP10_CORS_ORIGINS", '["https://example.com"]')
    monkeypatch.setenv("DOUBAN_TOP10_SERVE_STALE_ON_ERROR", "false")

    settings = Settings(_env_file=None)

    assert settings.cache_ttl_seconds == 42
    assert settings.cors_origins == ["https://example.com"]
    assert settings.serve_stale_on_error is False
