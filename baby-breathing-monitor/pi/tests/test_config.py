from pathlib import Path

import pytest

from breathmon.config import Config

EXAMPLE = Path(__file__).parent.parent / "config.example.toml"


def test_example_config_loads():
    cfg = Config.load(EXAMPLE)
    assert cfg.processing.min_bpm == 15
    assert cfg.server.host == "127.0.0.1"


def test_unknown_key_rejected(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[processing]\nmin_bmp = 6\n")
    with pytest.raises(ValueError, match="processing.min_bmp"):
        Config.load(p)
