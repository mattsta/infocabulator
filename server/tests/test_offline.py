"""INFOCAB_LOOKUPS=0: nothing leaves the machine (no oEmbed, no page fetches)."""

from infocabulator.config import Settings
from infocabulator.container import Container


def test_lookups_off_means_no_resolvers(tmp_path, monkeypatch):
    monkeypatch.setenv("INFOCAB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("INFOCAB_LOOKUPS", "0")
    settings = Settings.from_env()
    assert settings.lookups is False
    container = Container.build(Settings(data_dir=tmp_path, embed_profile="", lookups=False))
    assert container.worker._resolvers == []


def test_lookups_on_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("INFOCAB_LOOKUPS", raising=False)
    monkeypatch.setenv("INFOCAB_DATA_DIR", str(tmp_path))
    assert Settings.from_env().lookups is True
