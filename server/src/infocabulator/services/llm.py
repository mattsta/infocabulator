"""Optional local language model (M7.9) for naming topics. Off unless INFOCAB_LLM_URL is set.

Speaks the OpenAI-compatible chat API that llama-server, Ollama and LM Studio serve
locally. Structured output (JSON schema), temperature 0, validated (research notes:
structured outputs + validation; small batches).
"""

from __future__ import annotations

import json
import logging

import httpx

log = logging.getLogger(__name__)

_SCHEMA = {
    "name": "topic_label",
    "schema": {
        "type": "object",
        "properties": {"label": {"type": "string"}},
        "required": ["label"],
        "additionalProperties": False,
    },
}


class LocalLLM:
    def __init__(self, base_url: str, model: str, client: httpx.Client | None = None) -> None:
        self._base = base_url.rstrip("/")
        self._model = model
        self._client = client or httpx.Client(timeout=60.0)

    def label_topic(self, keywords: str, titles: list[str]) -> str:
        """A short (≤ 5 words) human name for a group, from its keywords and titles."""
        prompt = (
            "These saved web pages and videos were grouped together by meaning.\n"
            f"Keywords: {keywords}\nTitles:\n"
            + "\n".join(f"- {t}" for t in titles[:8])
            + "\n\nGive the group a short, specific name (at most 5 words)."
        )
        try:
            response = self._client.post(
                f"{self._base}/chat/completions",
                json={
                    "model": self._model,
                    "temperature": 0,
                    "messages": [{"role": "user", "content": prompt}],
                    "response_format": {"type": "json_schema", "json_schema": _SCHEMA},
                },
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            label = json.loads(content).get("label", "")
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            log.warning("local model labelling failed: %s", exc)
            return ""
        words = " ".join(str(label).split()).strip(" .\"'")
        return " ".join(words.split()[:5])
