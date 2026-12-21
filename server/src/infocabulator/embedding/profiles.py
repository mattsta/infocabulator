"""Embedding model profiles: how each model must be run and prompted.

Prompts are the ones published in each model's sentence-transformers config (as
recorded and reference-audited in an earlier project; the GGUF files come from each
model's official Hugging Face repository).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

PURPOSES = ("query", "document", "clustering")


@dataclass(frozen=True, slots=True)
class EmbeddingProfile:
    name: str
    file: str  # GGUF file name under <models dir>/<name>/
    repo: str  # official Hugging Face repository the file comes from (`infocab models install`)
    port: int
    context: int  # tokens; llama.cpp errors (never truncates) above this
    dims: int
    pooling: str | None = None
    prompts: dict[str, str] = field(default_factory=dict)
    titled_documents: bool = False  # "title: {title} | text: " style document prompt
    chunk_tokens: int = 512

    def gguf(self, models_dir: Path) -> Path:
        return models_dir / self.name / self.file

    def prompt(self, purpose: str, title: str | None = None) -> str:
        if purpose not in PURPOSES:
            raise ValueError(f"unknown purpose {purpose!r}")
        if purpose == "document" and self.titled_documents:
            clean = " ".join((title or "none").split())[:200] or "none"
            return f"title: {clean} | text: "
        return self.prompts.get(purpose, self.prompts.get("document", ""))

    @property
    def chunk_budget(self) -> int:
        longest_prompt = 64  # generous upper bound on prompt tokens incl. a title
        return max(32, min(self.chunk_tokens, self.context - longest_prompt - 16))


PROFILES: dict[str, EmbeddingProfile] = {
    p.name: p
    for p in (
        EmbeddingProfile(
            name="embeddinggemma-300m",
            file="embeddinggemma-300M-Q8_0.gguf",
            repo="ggml-org/embeddinggemma-300M-GGUF",
            port=18761,
            context=2048,
            dims=768,
            prompts={
                "query": "task: search result | query: ",
                "clustering": "task: clustering | query: ",
            },
            titled_documents=True,
        ),
        EmbeddingProfile(
            name="bge-m3",
            file="bge-m3-q8_0.gguf",
            repo="ggml-org/bge-m3-Q8_0-GGUF",
            port=18762,
            context=8192,
            dims=1024,
            prompts={"query": "", "document": ""},
        ),
        EmbeddingProfile(
            name="qwen3-embedding-0.6b",
            file="Qwen3-Embedding-0.6B-Q8_0.gguf",
            repo="Qwen/Qwen3-Embedding-0.6B-GGUF",
            port=18763,
            context=16384,
            dims=1024,
            pooling="last",
            prompts={
                "query": "Instruct: Given a web search query, retrieve relevant passages "
                "that answer the query\nQuery:",
                "document": "",
            },
        ),
    )
}
DEFAULT_PROFILE = "embeddinggemma-300m"
