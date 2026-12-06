from __future__ import annotations

from pathlib import Path

import pytest

from aidar.core.analyzer import Analyzer
from aidar.core.scorer import compute_aggregate
from aidar.models.config import AppConfig, ClusterParams, WeightConfig
from aidar.models.result import PatternResult
from aidar.patterns.loader import load_patterns, load_weight_config
from aidar.patterns.registry import PatternRegistry


def test_analyzer_aggregate_preserves_pattern_weights() -> None:
    analyzer = Analyzer.__new__(Analyzer)
    analyzer.aggregation = "mean"
    analyzer.cluster = ClusterParams()
    results = [
        PatternResult("light", "phrases", 1.0, 0.2, 0.2, "hit"),
        PatternResult("strong", "phrases", 1.0, 1.0, 0.8, "hit"),
        PatternResult("disabled", "phrases", 1.0, 1.0, 0.0, "hit"),
    ]

    assert analyzer._aggregate(results).phrases == pytest.approx(0.84)


def test_repository_patterns_load_and_score() -> None:
    patterns_dir = Path("patterns")
    patterns = load_patterns(patterns_dir)
    registry = PatternRegistry(patterns)
    config = AppConfig(
        patterns_dir=str(patterns_dir),
        weights=load_weight_config(patterns_dir),
    )
    text = (
        "It is not merely a tool, but a platform. Not because it is easy, but because it is useful."
    )

    vector = Analyzer(registry).run(text, len(text.split()))
    result = compute_aggregate(vector, config, word_count=len(text.split()))

    assert patterns
    assert result.aggregate_score >= 0
    assert any(item.pattern_id == "negative_parallelism" for item in vector.pattern_results)


def test_evidence_gated_patterns_are_deterministic() -> None:
    patterns_dir = Path("patterns")
    registry = PatternRegistry(load_patterns(patterns_dir))
    analyzer = Analyzer(registry)
    text = (
        "Here are three useful points. The report was written by Ada in 2024! "
        "The report was written by Ada in 2024.\n\n"
        "This paragraph repeats a phrase.\n\nThis paragraph repeats a phrase."
    )
    first = analyzer.run(text, len(text.split()))
    second = analyzer.run(text, len(text.split()))

    ids = {item.pattern_id for item in first.pattern_results}
    assert {
        "list_intro_phrases",
        "passive_voice_density",
        "first_person_sparsity",
        "exclamation_rate",
        "local_repetition",
        "named_entity_sparsity",
        "vocabulary_mismatch",
        "paragraph_duplication",
    } <= ids
    assert [(item.pattern_id, item.raw_value, item.normalized_score) for item in first.pattern_results] == [
        (item.pattern_id, item.raw_value, item.normalized_score) for item in second.pattern_results
    ]


def test_default_weights_are_valid() -> None:
    WeightConfig().validate()


@pytest.mark.parametrize(
    "sentence",
    [
        "The bug was fixed yesterday.",
        "It is often used in tests.",
        "The post was written by Sam.",
        "Data are not stored.",
        "We got invited.",
        "It has been widely adopted.",
    ],
)
def test_passive_regex_matches_real_passives(sentence: str) -> None:
    from aidar.patterns.detectors.linguistic_detector import _PASSIVE_RE

    assert _PASSIVE_RE.search(sentence)


@pytest.mark.parametrize(
    "sentence",
    [
        "This is often true.",  # v1 read "often" as an -en participle
        "There are seven ways.",
        "It was a garden.",  # v1 allowed any two words before the participle
        "We need it.",
        "It is indeed hard.",
        "The kids were happy.",
    ],
)
def test_passive_regex_ignores_lookalikes(sentence: str) -> None:
    from aidar.patterns.detectors.linguistic_detector import _PASSIVE_RE

    assert not _PASSIVE_RE.search(sentence)


def test_min_words_default_skips_short_pages() -> None:
    from aidar.core.fetcher import FetchResult
    from aidar.core.ingestion import MIN_WORDS, validate_fetch

    assert MIN_WORDS == 300
    assert validate_fetch(FetchResult(text="x", word_count=120), MIN_WORDS) == "short_text"
    assert validate_fetch(FetchResult(text="x", word_count=400), MIN_WORDS) is None
