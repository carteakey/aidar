from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass
class PatternResult:
    pattern_id: str
    category: str
    raw_value: float
    normalized_score: float
    weight: float
    label: str
    pattern_version: int = 1
    pattern_hash: str = ""


@dataclass
class ScoreVector:
    tropes: float = 0.0
    punctuation: float = 0.0
    phrases: float = 0.0
    structure: float = 0.0
    emoji: float = 0.0
    vocabulary: float = 0.0
    pattern_results: list[PatternResult] = field(default_factory=list)

    def as_dict(self) -> dict[str, float]:
        return {
            "tropes": self.tropes,
            "punctuation": self.punctuation,
            "phrases": self.phrases,
            "structure": self.structure,
            "emoji": self.emoji,
            "vocabulary": self.vocabulary,
        }

    def results_by_category(self, category: str) -> list[PatternResult]:
        return [r for r in self.pattern_results if r.category == category]


@dataclass
class AggregateResult:
    url: str | None
    file_path: str | None
    word_count: int
    score_vector: ScoreVector
    aggregate_score: int
    label: str
    scanned_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    published_date: str | None = None  # ISO date from article metadata e.g. "2024-03-15"
    title: str | None = None
    source_url: str | None = None  # Original URL when fetched through an archive/snapshot
    excluded_quote_words: int = 0
    model_match: dict[str, float] | None = None

    def as_dict(self) -> dict:
        return {
            "url": self.url,
            "file_path": self.file_path,
            "word_count": self.word_count,
            "published_date": self.published_date,
            "title": self.title,
            "source_url": self.source_url,
            "excluded_quote_words": self.excluded_quote_words,
            "aggregate_score": self.aggregate_score,
            "label": self.label,
            "scanned_at": self.scanned_at.isoformat(),
            "score_vector": self.score_vector.as_dict(),
            "pattern_results": [
                {
                    "pattern_id": r.pattern_id,
                    "category": r.category,
                    "raw_value": r.raw_value,
                    "normalized_score": r.normalized_score,
                    "label": r.label,
                    "pattern_version": r.pattern_version,
                    "pattern_hash": r.pattern_hash,
                }
                for r in self.score_vector.pattern_results
            ],
            "model_match": self.model_match,
        }
