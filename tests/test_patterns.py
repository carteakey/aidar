"""New T5 patterns: each regex pattern fires on its positive example and stays
silent on a negative one, and the term moves out of ai_writing_tropes /
filler_openers are complete."""

from __future__ import annotations

from pathlib import Path

import pytest

from aidar.core.fetcher import count_words
from aidar.patterns.loader import load_patterns
from aidar.patterns.registry import PatternRegistry

PATTERNS_DIR = Path(__file__).resolve().parents[1] / "patterns"

NEW_PATTERN_IDS = [
    "unicode_arrows",
    "compulsive_counting",
    "listicle_trenchcoat",
    "rhetorical_qa",
    "signposted_conclusion",
    "juridical_register",
    "verification_provenance",
    "self_grading",
    "spec_ese",
    "aphoristic_closer",
    "retroactive_significance",
    "em_dash_continuations",
    "adverb_signposts",
    "confessional_openers",
    "formulaic_clause_openers",
    "historical_tech_triad",
]

# (pattern_id, positive text, negative text). Positives must normalize above 0
# (raw > threshold_low per 1000 words); negatives must return raw == 0.
CASES = [
    (
        "unicode_arrows",
        (
            "Use the CLI first then the API next and the results arrive. "
            "The arrow points onward → through the pipe → out the other end. "
            "More filler prose follows so this fixture looks like a real page."
        ),
        (
            "Use the CLI first then the API next and the results arrive. "
            "The arrow points onward and through the pipe and out the other end. "
            "More filler prose follows so this fixture looks like a real page."
        ),
    ),
    (
        "compulsive_counting",
        (
            "We shipped the flag for two reasons that became clear later. "
            "More filler prose follows so this fixture looks like a real page "
            "with enough words to be representative of actual content."
        ),
        (
            "We shipped the flag for reasons that became clear much later. "
            "More filler prose follows so this fixture looks like a real page "
            "with enough words to be representative of actual content."
        ),
    ),
    (
        "listicle_trenchcoat",
        (
            "The first reason is obvious to anyone who has run it.\n\n"
            "More filler prose follows so this fixture looks like a real page "
            "with enough words to be representative of actual content."
        ),
        (
            "I want to explain the first reason in its own section later.\n\n"
            "More filler prose follows so this fixture looks like a real page "
            "with enough words to be representative of actual content."
        ),
    ),
    (
        "rhetorical_qa",
        (
            "The catch? Nobody knows yet. More filler prose follows here so this "
            "fixture looks like a real page with enough words in it to be "
            "representative of actual content for the detector run."
        ),
        (
            "What is the catch? The answer requires careful analysis of many "
            "interlocking factors across the whole system before any conclusion "
            "can be drawn from the evidence gathered during the investigation."
        ),
    ),
    (
        "signposted_conclusion",
        (
            "In conclusion, the approach holds up under load. More filler prose "
            "follows this sentence so the fixture has enough words to look like "
            "a real document for the detector run and its threshold checks."
        ),
        (
            "The approach holds up under load, which is the conclusion. More "
            "filler prose follows this sentence so the fixture has enough words "
            "to look like a real document for the detector run and its checks."
        ),
    ),
    (
        "juridical_register",
        (
            "The scheduler refuses the request and logs the reason. More filler "
            "prose follows this sentence so the fixture has enough words to look "
            "like a real document for the detector run and its threshold checks."
        ),
        (
            "The scheduler rejects the request and logs the reason. More filler "
            "prose follows this sentence so the fixture has enough words to look "
            "like a real document for the detector run and its threshold checks."
        ),
    ),
    (
        "verification_provenance",
        (
            "The artifact is byte-identical across every rebuild we ran. More "
            "filler prose follows this sentence so the fixture has enough words "
            "to look like a real document for the detector run and its checks."
        ),
        (
            "The artifact is identical across every rebuild we verified. More "
            "filler prose follows this sentence so the fixture has enough words "
            "to look like a real document for the detector run and its checks."
        ),
    ),
    (
        "self_grading",
        (
            "It's worth noting the cache never lies about this. More filler "
            "prose follows this sentence so the fixture has enough words to look "
            "like a real document for the detector run and its threshold checks."
        ),
        (
            "The cache never lies about this, and that is notable. More filler "
            "prose follows this sentence so the fixture has enough words to look "
            "like a real document for the detector run and its threshold checks."
        ),
    ),
    (
        "spec_ese",
        (
            "That worker idles awaiting input from the queue above. More filler "
            "prose follows this sentence so the fixture has enough words to look "
            "like a real document for the detector run and its threshold checks."
        ),
        (
            "The worker waits for input from the queue above it. More filler "
            "prose follows this sentence so the fixture has enough words to look "
            "like a real document for the detector run and its threshold checks."
        ),
    ),
    (
        "aphoristic_closer",
        (
            "It misses by a wide margin in production, and that is the result. "
            "More filler prose follows this sentence so the fixture has enough "
            "words to look like a real document for the detector run and checks."
        ),
        (
            "It misses by a large margin in production this quarter. More filler "
            "prose follows this sentence so the fixture has enough words to look "
            "like a real document for the detector run and its checks."
        ),
    ),
    (
        "retroactive_significance",
        (
            "That is why the ordering matters in practice. More filler prose "
            "follows this sentence so the fixture has enough words to look like "
            "a real document for the detector run and its threshold checks."
        ),
        (
            "That is why the ordering was chosen in practice. More filler prose "
            "follows this sentence so the fixture has enough words to look like "
            "a real document for the detector run and its threshold checks."
        ),
    ),
    (
        "em_dash_continuations",
        (
            "The cache looks simple—it's actually stateful under load. "
            "More filler prose follows this sentence so the fixture has enough "
            "words to look like a real document for the detector run."
        ),
        (
            "The cache—its eviction queue—runs slowly—butter melts on disk. "
            "More filler prose follows this sentence so the fixture has enough "
            "words to look like a real document for the detector run."
        ),
    ),
    (
        "adverb_signposts",
        (
            "Notably, the parser ignores comments here. Crucially, it keeps line "
            "numbers intact while scanning the remaining tokens across every "
            "fixture file we feed into the detector during tests."
        ),
        (
            "And most importantly, the parser ignores comments unnotably, while "
            "results changed significantly, and unimportantly, nothing broke in "
            "the remaining tokens across every fixture file."
        ),
    ),
    (
        "confessional_openers",
        (
            "Full disclosure: I built the benchmark harness myself, and I'll admit, "
            "it took three tries. More filler prose follows this sentence so the "
            "fixture looks like a real document."
        ),
        (
            "Full disclosures: someone else will admit, it took three tries, "
            "and grand yes, i'm openlyness never helps. More filler prose follows "
            "so the fixture looks like a real document."
        ),
    ),
    (
        "formulaic_clause_openers",
        (
            "Despite everything, the cluster stayed online through the night. "
            "More filler prose follows this sentence so the fixture has enough "
            "words to look like a real document for the detector run."
        ),
        (
            "We live within that world, where indespite all this, nothing "
            "collapses and despite everythingness, the cluster stays online "
            "with enough words to look like a real document."
        ),
    ),
    (
        "historical_tech_triad",
        (
            "Every platform shift from the web, mobile, social followed this "
            "adoption curve. More filler prose follows this sentence so the "
            "fixture looks like a real document for the detector run."
        ),
        (
            "News from lathe web, mobile, socialite circles followed a different "
            "curve entirely. More filler prose follows this sentence so the "
            "fixture looks like a real document for the detector run."
        ),
    ),
]


@pytest.fixture(scope="module")
def registry() -> PatternRegistry:
    return PatternRegistry(load_patterns(PATTERNS_DIR))


def test_all_new_patterns_load(registry: PatternRegistry) -> None:
    ids = {p.id for p in registry.all_patterns()}
    for pid in NEW_PATTERN_IDS:
        assert pid in ids, f"{pid} missing from loaded patterns"


def test_moved_terms_are_gone(registry: PatternRegistry) -> None:
    tropes = {p.id: p for p in registry.all_patterns()}["ai_writing_tropes"]
    assert tropes.version == 5
    assert tropes.params["match_mode"] == "word_boundary"
    for gone in (
        "—it's", "—but", "—",
        "notably,", "importantly,", "interestingly,", "crucially,", "significantly,",
        "in that world,",
        "and yes, i'm openly", "i'll admit,", "full disclosure:",
        "despite all this,", "despite everything,",
        "the web, mobile, social",
        "→", "⟹", "the result?", "the catch?", "in conclusion,",
        "to sum up,", "the first reason", "the second wall",
        "it's worth noting",
    ):
        assert gone not in tropes.params["terms"], f"'{gone}' still in ai_writing_tropes"
    fillers = {p.id: p for p in registry.all_patterns()}["filler_openers"]
    assert fillers.version == 3  # T4b: v2 (T5 term move) + word_boundary switch combined per supervisor
    for gone in ("in conclusion", "to sum up", "in summary", "to wrap up",
                 "wrapping up", "in closing", "to conclude"):
        assert gone not in fillers.params["terms"], f"'{gone}' still in filler_openers"
    # the distinctive fillers stay
    for kept in ("in essence", "overall", "ultimately", "final thoughts"):
        assert kept in fillers.params["terms"]


@pytest.mark.parametrize(
    "pid,positive_variants,negative_variants",
    [
        (
            "em_dash_continuations",
            [
                "It works—it's fast.",
                "It works — it's fast.",
                "It works—it’s fast.",
                "It works—but slowly.",
                "It works — but slowly.",
            ],
            [
                "The tool—its API is stable.",
                "It melts—butter everywhere.",
                "Plain prose — nothing matches here.",
            ],
        ),
        (
            "adverb_signposts",
            [
                "Notably, the latency dropped.",
                "Done. Importantly, the cache held.",
                "Ready? Interestingly, both passed.",
                "Wait! Crucially, no data was lost.",
                "Line one.\nSignificantly, memory fell.",
            ],
            [
                "Unnotably, the latency dropped.",
                "And most importantly, it works.",
                "Disinterestingly, nothing changed.",
                "Uncrucially, it passed.",
                "Insignificantly, memory changed significantly, and stayed flat.",
            ],
        ),
        (
            "confessional_openers",
            [
                "And yes, I'm openly skeptical.",
                "And yes, I’m openly skeptical.",
                "I'll admit, this took effort.",
                "I’ll admit, this took effort.",
                "Full disclosure: I wrote this.",
            ],
            [
                "Grand yes, I'm openlyness fails.",
                "They will admit, this took effort.",
                "I'll admits, nothing changed.",
                "Full disclosures: none needed.",
                "Unfull disclosure: none needed.",
            ],
        ),
        (
            "formulaic_clause_openers",
            [
                "In that world, latency vanishes.",
                "Despite all this, the service ran.",
                "Despite everything, tests passed.",
            ],
            [
                "Within that world, latency stays.",
                "In that worlds, nothing works.",
                "Indespite all this, it ran.",
                "Despite everythingness, it ran.",
            ],
        ),
        (
            "historical_tech_triad",
            [
                "From the web, mobile, social eras onward.",
            ],
            [
                "From lathe web, mobile, socialite circles.",
            ],
        ),
    ],
)
def test_moved_fragment_terms_match_and_avoid_intraword_hits(
    registry: PatternRegistry,
    pid: str,
    positive_variants: list[str],
    negative_variants: list[str],
) -> None:
    detector = registry.get_detector(pid)
    for text in positive_variants:
        res = detector.detect(text, count_words(text))
        assert res.raw_value > 0, f"{pid} missed intended match: {text!r}"
    for text in negative_variants:
        res = detector.detect(text, count_words(text))
        assert res.raw_value == 0.0, f"{pid} false-matched: {text!r}"


@pytest.mark.parametrize("pid,positive,negative", CASES, ids=[c[0] for c in CASES])
def test_positive_fires_and_negative_does_not(
    registry: PatternRegistry, pid: str, positive: str, negative: str
) -> None:
    detector = registry.get_detector(pid)
    pos = detector.detect(positive, count_words(positive))
    neg = detector.detect(negative, count_words(negative))
    assert pos.raw_value > 0, f"{pid} did not fire on positive example (label: {pos.label})"
    assert pos.normalized_score > 0, f"{pid} fired but scored below threshold_low"
    assert neg.raw_value == 0, f"{pid} fired on negative example (label: {neg.label})"
