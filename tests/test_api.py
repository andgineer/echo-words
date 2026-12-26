from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from echo_words.api import create_app
from echo_words.config import Settings
from echo_words.languages import LanguagesConfigError


def test_built_page_is_served_at_the_root(client: TestClient):
    response = client.get("/")
    assert response.status_code == 200
    assert "echo-words" in response.text


def test_app_starts_without_a_built_page(settings: Settings, tmp_path: Path):
    app = create_app(settings.model_copy(update={"static_dir": tmp_path / "never-built"}))
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/").status_code == 404


def test_missing_languages_config_stops_the_startup(tmp_path: Path):
    app = create_app(Settings(_env_file=None, languages_config=tmp_path / "absent.toml"))
    with pytest.raises(LanguagesConfigError), TestClient(app):
        pass  # pragma: no cover
