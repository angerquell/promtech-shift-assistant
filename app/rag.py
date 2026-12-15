from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TOKEN_RE = re.compile(r"[a-zа-яё0-9][a-zа-яё0-9._-]*", re.I)


def tokenize(text: str) -> list[str]:
    return [t.casefold().replace("ё", "е") for t in TOKEN_RE.findall(text or "") if len(t) > 1]


@dataclass
class Chunk:
    doc_id: str
    doc_type: str
    title: str
    section: str
    source_file: str
    equipment: list[str]
    text: str
    tokens: list[str]


class BM25Index:
    """Small local BM25 retrieval index over the supplied PromTech corpus."""

    def __init__(self, corpus_dir: Path):
        self.corpus_dir = corpus_dir
        self.chunks: list[Chunk] = []
        self.doc_freq: dict[str, int] = {}
        self.avg_len = 0.0
        self._load()

    def _load(self) -> None:
        for path in sorted(self.corpus_dir.glob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            for record in payload.get("records", []):
                raw_text = str(record.get("text", "")).strip()
                if not raw_text:
                    continue
                # Split long regulatory records into paragraph-sized retrieval units.
                parts = [p.strip() for p in re.split(r"\n\s*\n", raw_text) if p.strip()]
                if not parts:
                    parts = [raw_text]
                for part in parts:
                    if len(part) > 1500:
                        part = part[:1500]
                    tokens = tokenize(part)
                    if not tokens:
                        continue
                    self.chunks.append(
                        Chunk(
                            doc_id=str(payload.get("doc_id", path.stem)),
                            doc_type=str(payload.get("type", "документ")),
                            title=str(payload.get("title", path.stem)),
                            section=str(record.get("section", "")),
                            source_file=str(payload.get("source_file", path.name)),
                            equipment=list(payload.get("equipment", [])),
                            text=part,
                            tokens=tokens,
                        )
                    )
        if not self.chunks:
            self.avg_len = 1.0
            return
        self.avg_len = sum(len(c.tokens) for c in self.chunks) / len(self.chunks)
        for chunk in self.chunks:
            for token in set(chunk.tokens):
                self.doc_freq[token] = self.doc_freq.get(token, 0) + 1

    def search(self, query: str, equipment_id: str | None = None, limit: int = 6) -> list[dict[str, Any]]:
        q_tokens = tokenize(query)
        if not q_tokens:
            return []
        n = len(self.chunks)
        scored: list[tuple[float, Chunk]] = []
        for chunk in self.chunks:
            if equipment_id and chunk.equipment and equipment_id not in chunk.equipment:
                # General regulations (equipment list empty) remain eligible.
                continue
            frequencies: dict[str, int] = {}
            for token in chunk.tokens:
                frequencies[token] = frequencies.get(token, 0) + 1
            score = 0.0
            for token in q_tokens:
                tf = frequencies.get(token, 0)
                if not tf:
                    continue
                df = self.doc_freq.get(token, 0)
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                k1, b = 1.5, 0.75
                denom = tf + k1 * (1 - b + b * len(chunk.tokens) / max(self.avg_len, 1))
                score += idf * tf * (k1 + 1) / denom
            # Small exact-ID/document metadata boost, never treated as evidence by itself.
            if equipment_id and equipment_id.casefold() in chunk.text.casefold():
                score += 1.0
            if score > 0:
                scored.append((score, chunk))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            {
                "doc_id": c.doc_id,
                "type": c.doc_type,
                "title": c.title,
                "section": c.section,
                "source_file": c.source_file,
                "equipment": c.equipment,
                "score": round(score, 4),
                "text": c.text,
            }
            for score, c in scored[: max(1, min(limit, 12))]
        ]

    def stats(self) -> dict[str, int]:
        return {"documents": len({c.doc_id for c in self.chunks}), "chunks": len(self.chunks)}
