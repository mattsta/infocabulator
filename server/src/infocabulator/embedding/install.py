"""Put a profile's GGUF file in place: link from a folder you already have, or download it.

Downloading the official file from Hugging Face is a one-time, user-invoked setup step —
not a lookup about anything you browse (ADR-0008 is about browsing data).
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path

import httpx

from .profiles import EmbeddingProfile

CHUNK = 1 << 20


class InstallError(RuntimeError):
    pass


def model_url(profile: EmbeddingProfile) -> str:
    return f"https://huggingface.co/{profile.repo}/resolve/main/{profile.file}"


def find_in(folder: Path, file: str) -> Path | None:
    """The file anywhere under ``folder`` (case-insensitive name match)."""
    wanted = file.lower()
    return next((p for p in sorted(folder.rglob("*.gguf")) if p.name.lower() == wanted), None)


def link_or_copy(source: Path, target: Path) -> str:
    try:
        os.link(source, target)  # no extra disk space; same volume only
        return "hard-linked"
    except OSError:
        shutil.copy2(source, target)
        return "copied"


def install(
    profile: EmbeddingProfile,
    models_dir: Path,
    source: Path | None = None,
    *,
    dry_run: bool = False,
    client: httpx.Client | None = None,
    say: Callable[[str], None] = print,
) -> Path:
    target = profile.gguf(models_dir)
    if target.exists():
        say(f"✓ {profile.name}: already installed ({target})")
        return target
    if source is not None:
        found = find_in(source, profile.file)
        if found is None:
            raise InstallError(f"{profile.name}: no {profile.file} under {source}")
        if dry_run:
            say(f"✓ {profile.name}: would link {found}")
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        say(f"✓ {profile.name}: {link_or_copy(found, target)} {found} → {target}")
        return target

    url = model_url(profile)
    http = client or httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30, read=120))
    try:
        if dry_run:
            response = http.head(url)
            if response.status_code != 200:
                raise InstallError(f"{profile.name}: {url} answered {response.status_code}")
            size = int(response.headers.get("content-length", 0))
            say(f"✓ {profile.name}: {url} ({size / 1e6:.0f} MB)")
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_suffix(".part")
        say(f"… {profile.name}: downloading {url}")
        with http.stream("GET", url) as response:
            if response.status_code != 200:
                raise InstallError(f"{profile.name}: {url} answered {response.status_code}")
            with partial.open("wb") as out:
                for chunk in response.iter_bytes(CHUNK):
                    out.write(chunk)
        partial.rename(target)  # only a complete file ever has the real name
        say(f"✓ {profile.name}: {target} ({target.stat().st_size / 1e6:.0f} MB)")
        return target
    except httpx.HTTPError as exc:
        raise InstallError(f"{profile.name}: download failed: {exc}") from exc
    finally:
        if client is None:
            http.close()
