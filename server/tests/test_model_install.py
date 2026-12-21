"""`infocab models install`: link from a folder, or download the official file."""

import httpx
import pytest

from infocabulator.embedding.install import InstallError, install, model_url
from infocabulator.embedding.profiles import PROFILES

GEMMA = PROFILES["embeddinggemma-300m"]


def test_every_profile_names_its_official_source():
    for profile in PROFILES.values():
        assert model_url(profile).startswith("https://huggingface.co/")
        assert model_url(profile).endswith(profile.file)


def test_links_from_a_folder_case_insensitively(tmp_path):
    source = tmp_path / "elsewhere" / "nested"
    source.mkdir(parents=True)
    (source / GEMMA.file.lower()).write_bytes(b"GGUF")
    target = install(GEMMA, tmp_path / "models", tmp_path / "elsewhere", say=lambda _: None)
    assert target.read_bytes() == b"GGUF"
    assert target.stat().st_nlink == 2  # hard link: no second copy on disk


def test_missing_in_folder_is_a_clear_error(tmp_path):
    with pytest.raises(InstallError, match="no embeddinggemma"):
        install(GEMMA, tmp_path / "models", tmp_path, say=lambda _: None)


def test_download_writes_complete_file_only(tmp_path):
    def handler(request):
        assert str(request.url) == model_url(GEMMA)
        return httpx.Response(200, content=b"GGUF" * 1000)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    target = install(GEMMA, tmp_path, client=client, say=lambda _: None)
    assert target.stat().st_size == 4000 and not target.with_suffix(".part").exists()
    # second run is a no-op
    assert install(GEMMA, tmp_path, client=client, say=lambda _: None) == target


def test_failed_download_leaves_no_model(tmp_path):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    with pytest.raises(InstallError, match="404"):
        install(GEMMA, tmp_path, client=client, say=lambda _: None)
    assert not GEMMA.gguf(tmp_path).exists()
