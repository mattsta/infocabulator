"""One ``llama-server --embeddings`` per profile, started and supervised by our server."""

from __future__ import annotations

import logging
import math
import shutil
import subprocess
import threading
import time
from pathlib import Path

import httpx
import numpy as np

from .profiles import EmbeddingProfile

log = logging.getLogger(__name__)
START_TIMEOUT = 90.0


class EmbeddingUnavailable(RuntimeError):
    pass


class LlamaServer:
    """Starts lazily, restarts on bad output, stops with the app. Thread-safe."""

    def __init__(self, profile: EmbeddingProfile, models_dir: Path, log_dir: Path) -> None:
        self.profile = profile
        self._models_dir = models_dir
        self._log_dir = log_dir
        self._proc: subprocess.Popen | None = None
        self._lock = threading.RLock()
        self._client = httpx.Client(timeout=120.0)
        self.restarts = 0

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.profile.port}"

    @property
    def available(self) -> bool:
        return (
            shutil.which("llama-server") is not None
            and self.profile.gguf(self._models_dir).exists()
        )

    def command(self) -> list[str]:
        p = self.profile
        cmd = [
            shutil.which("llama-server") or "llama-server",
            "-m", str(p.gguf(self._models_dir)),
            "--embeddings",
            "--host", "127.0.0.1",
            "--port", str(p.port),
            "-c", str(p.context),
            "-b", str(p.context),
            "-ub", str(p.context),  # llama.cpp embeds each input within one ubatch
            "--no-webui",
        ]  # fmt: skip
        if p.pooling:
            cmd += ["--pooling", p.pooling]
        return cmd

    def healthy(self) -> bool:
        try:
            return self._client.get(f"{self.base}/health", timeout=2).status_code == 200
        except httpx.HTTPError:
            return False

    def ensure(self) -> None:
        with self._lock:
            if self.healthy():
                return
            if not self.available:
                raise EmbeddingUnavailable(
                    f"llama-server or model file missing for {self.profile.name}"
                )
            self._start()

    def _start(self) -> None:
        self._log_dir.mkdir(parents=True, exist_ok=True)
        logfile = open(self._log_dir / f"llama-{self.profile.name}.log", "ab")  # noqa: SIM115
        log.info("starting %s", " ".join(self.command()))
        self._proc = subprocess.Popen(self.command(), stdout=logfile, stderr=logfile)
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                raise EmbeddingUnavailable(f"llama-server exited ({self._proc.returncode})")
            if self.healthy():
                return
            time.sleep(0.3)
        self.stop()
        raise EmbeddingUnavailable("llama-server did not become healthy in time")

    def stop(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
            self._proc = None

    def restart(self) -> None:
        with self._lock:
            self.stop()
            self.restarts += 1
            self._start()

    # -- calls --------------------------------------------------------------------------
    def count_tokens(self, text: str) -> int:
        self.ensure()
        response = self._client.post(f"{self.base}/tokenize", json={"content": text})
        response.raise_for_status()
        return len(response.json()["tokens"])

    def embed(self, texts: list[str]) -> list[np.ndarray | None]:
        """Unit vectors in input order; ``None`` for an input that never comes back valid.

        Invalid output (NaN/inf/empty) → restart and retry the batch; still invalid →
        one input at a time with a restart after each failure (the earlier project's
        recovery for llama.cpp's post-long-input NaNs on Metal).
        """
        if not texts:
            return []
        self.ensure()
        vectors = self._embed_batch(texts)
        if vectors is not None:
            return vectors
        self.restart()
        vectors = self._embed_batch(texts)
        if vectors is not None:
            return vectors
        out: list[np.ndarray | None] = []
        for text in texts:
            single = self._embed_batch([text])
            if single is None:
                log.warning("dropping an input that never embedded validly (%d chars)", len(text))
                self.restart()
                out.append(None)
            else:
                out.append(single[0])
        return out

    def _embed_batch(self, texts: list[str]) -> list[np.ndarray] | None:
        with self._lock:
            response = self._client.post(
                f"{self.base}/v1/embeddings", json={"input": texts, "model": self.profile.name}
            )
        response.raise_for_status()
        data = sorted(response.json()["data"], key=lambda d: d["index"])
        vectors = []
        for row in data:
            values = row.get("embedding") or []
            if not values or any(v is None or not math.isfinite(v) for v in values):
                return None
            vector = np.asarray(values, dtype=np.float32)
            norm = float(np.linalg.norm(vector))
            if norm == 0.0:
                return None
            vectors.append(vector / norm)
        return vectors if len(vectors) == len(texts) else None
