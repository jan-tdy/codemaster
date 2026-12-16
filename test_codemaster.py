import pytest
from codemaster.constants import APP_NAME, APP_VERSION
from codemaster.persistence import load_config


def test_app_constants():
    assert APP_NAME == "Jadiv Code Master"
    assert isinstance(APP_VERSION, str)


def test_config_load():
    config = load_config()
    assert isinstance(config, dict)
    assert "username" in config
