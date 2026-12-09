from __future__ import annotations

import re
import statistics

from aidar.models.result import PatternResult
from aidar.patterns.detectors.base import BaseDetector

try:
    from wordfreq import zipf_frequency

    _WORDFREQ_AVAILABLE = True
except ImportError:
    _WORDFREQ_AVAILABLE = False

_CONTENT_WORD_RE = re.compile(r"\b[a-z]{4,}\b")

# Simple sentence splitter — handles ., !, ? followed by whitespace + capital
_SENTENCE_RE = re.compile(r'(?<=[.!?])\s+(?=[A-Z"])')
# Question detection
_QUESTION_RE = re.compile(r"\?")
# Sentence-ending question
_QUESTION_SENTENCE_RE = re.compile(r"[^.!?]*\?")
# Lines that are not prose sentences: markdown headings, list items, ordered
# list items, table rows. Extraction (T1) passes these through as lines; the
# old splitter had no sentence-ending punctuation to cut on, so a whole bullet
# list or table was swallowed into the neighbouring sentence as one giant
# "sentence" (e.g. a 268-word unit holding a navigation table).
_NON_PROSE_LINE_RE = re.compile(r"^\s*(?:#{1,6}\s|[-*+]\s|\d+[.)]\s|\|)")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")
_FIRST_PERSON_RE = re.compile(r"\b(?:i|me|my|mine|myself|we|us|our|ours|ourselves)\b", re.IGNORECASE)
# A form of "be"/"get", at most two adverbs, then a past participle. The old
# version allowed any two words in between and any word ending in -en or -ed,
# so "is often", "are seven" and "was a garden" all counted as passive and the
# most personal blogs scored highest. Participles are now a regular -ed form
# (minus common -ed words that aren't participles) or a listed irregular one.
_NOT_PARTICIPLE_ED = (
    "need|needed|indeed|feed|speed|seed|bleed|breed|proceed|exceed|succeed|"
    "hundred|sacred|naked|wicked|rugged|kindred|bed|red|shed|wed"
)
_IRREGULAR_PARTICIPLES = (
    "written|known|seen|made|given|taken|done|built|found|held|kept|left|lost|"
    "paid|sent|shown|sold|spent|told|thought|bought|brought|caught|taught|"
    "chosen|driven|eaten|broken|spoken|stolen|forgotten|hidden|beaten|drawn|"
    "grown|thrown|worn|torn|born|bound|led|meant|understood|won|sung|begun|"
    "become|forbidden|frozen|woken|ridden|shaken|mistaken|overtaken"
)
_PASSIVE_RE = re.compile(
    r"\b(?:am|is|are|was|were|be|been|being|get|gets|got|gotten)\s+"
    r"(?:(?:\w+ly|not|also|often|always|never|already|still|just|being|been)\s+){0,2}"
    r"(?:(?!(?:" + _NOT_PARTICIPLE_ED + r")\b)[a-z]{2,}ed|" + _IRREGULAR_PARTICIPLES + r")\b",
    re.IGNORECASE,
)


def _split_sentences(text: str) -> list[str]:
    """Naive sentence splitter sufficient for pattern analysis.

    Non-prose lines (headings, bullets, table rows) are dropped first so that
    burstiness and question-rate measure prose rhythm, not document scaffolding.
    """
    prose = "\n".join(
        line for line in text.splitlines()
        if line.strip() and not _NON_PROSE_LINE_RE.match(line)
    )
    sentences = _SENTENCE_RE.split(prose.strip())
    return [s.strip() for s in sentences if s.strip() and len(s.split()) >= 2]


class LinguisticDetector(BaseDetector):
    """Analyzes linguistic properties: sentence burstiness, TTR, question rate, etc."""

    def detect(self, text: str, word_count: int, raw_html: str | None = None) -> PatternResult:
        metric = self.pattern.params["metric"]

        if metric == "sentence_burstiness":
            return self._sentence_burstiness(text)
        elif metric == "type_token_ratio":
            return self._type_token_ratio(text, word_count)
        elif metric == "question_rate":
            return self._question_rate(text)
        elif metric == "avg_sentence_length":
            return self._avg_sentence_length(text)
        elif metric == "word_freq_variance":
            return self._word_freq_variance(text)
        elif metric == "passive_voice_rate":
            return self._passive_voice_rate(text)
        elif metric == "first_person_rate":
            return self._first_person_rate(text, word_count)
        elif metric == "named_entity_sparsity":
            return self._named_entity_sparsity(text, word_count)
        elif metric == "vocabulary_mismatch":
            return self._vocabulary_mismatch(text)
        elif metric == "local_repetition":
            return self._local_repetition(text)
        elif metric == "paragraph_duplication":
            return self._paragraph_duplication(text)
        else:
            raise ValueError(f"Unknown linguistic metric: {metric}")

    def _sentence_burstiness(self, text: str) -> PatternResult:
        """
        Coefficient of variation of sentence word counts.
        Low CV = uniform sentence lengths = AI-like.
        Score is INVERTED: low burstiness → high score.
        """
        sentences = _split_sentences(text)
        if len(sentences) < 4:
            return self._make_result(0.0, "too few sentences")

        lengths = [len(s.split()) for s in sentences]
        mean = statistics.mean(lengths)
        if mean == 0:
            return self._make_result(0.0, "empty sentences")

        stdev = statistics.stdev(lengths)
        cv = stdev / mean  # coefficient of variation

        # Invert: low CV (uniform) → high AI score
        inverted = max(0.0, 1.0 - cv)
        return self._make_result(inverted, f"CV={cv:.2f} (burstiness={1 - inverted:.2f})")

    def _type_token_ratio(self, text: str, word_count: int) -> PatternResult:
        """
        Unique words / total words. Low TTR = repetitive = AI-like.
        Uses a sliding window (STTR) to control for text length.
        Score is INVERTED: low TTR → high score.
        """
        words = [w.lower().strip(".,!?;:\"'()[]") for w in text.split() if w.strip()]
        if len(words) < 50:
            return self._make_result(0.0, "too few words for TTR")

        # Standardized TTR: average TTR over 50-word windows
        window = 50
        ttrs = []
        for i in range(0, len(words) - window + 1, window // 2):
            chunk = words[i : i + window]
            ttrs.append(len(set(chunk)) / len(chunk))

        avg_ttr = statistics.mean(ttrs) if ttrs else len(set(words)) / len(words)

        # Invert: low TTR (repetitive) → high score
        inverted = max(0.0, 1.0 - avg_ttr)
        return self._make_result(inverted, f"STTR={avg_ttr:.3f}")

    def _question_rate(self, text: str) -> PatternResult:
        """
        Fraction of sentences ending with '?'. Near-zero in AI text.
        Score is INVERTED: low question rate → high AI score.

        Capped at `score_cap` (default 0.70) because 0% questions is common in
        human technical/tutorial writing — reserve the full 1.0 for when other
        signals also fire. Weight is intentionally low (0.20).
        """
        sentences = _split_sentences(text)
        if not sentences:
            return self._make_result(0.0, "no sentences")

        questions = sum(1 for s in sentences if s.rstrip().endswith("?"))
        rate = questions / len(sentences)

        # Invert: low question rate → high score
        inverted = max(
            0.0, 1.0 - (rate / max(self.pattern.params.get("threshold_high", 0.08), 0.001))
        )
        inverted = min(1.0, inverted)

        # Apply score cap — 0% questions is ambiguous for technical content
        cap = float(self.pattern.params.get("score_cap", 0.70))
        inverted = min(inverted, cap)

        return self._make_result(
            inverted, f"{questions}/{len(sentences)} sentences are questions ({rate:.1%})"
        )

    def _avg_sentence_length(self, text: str) -> PatternResult:
        """
        Average sentence length in words. AI tends toward 18-25 word sentences.
        Very short or very long averages suggest human writing.
        """
        sentences = _split_sentences(text)
        if not sentences:
            return self._make_result(0.0, "no sentences")
        avg = statistics.mean(len(s.split()) for s in sentences)
        return self._make_result(avg, f"{avg:.1f} words/sentence avg")

    def _word_freq_variance(self, text: str) -> PatternResult:
        """
        Vocabulary predictability via word frequency standard deviation.
        Uses Zipf frequency scores (wordfreq library) for each content word.

        AI models produce text with a NARROW frequency distribution — they cluster
        in the mid-Zipf range (3–5), avoiding both very common stopwords and truly
        rare domain-specific terms. Human technical writing has higher variance: it
        mixes highly specialized rare words with everyday language.

        Score is INVERTED: low std_dev (narrow, predictable) → high AI score.
        Falls back gracefully if wordfreq is not installed.
        """
        if not _WORDFREQ_AVAILABLE:
            return PatternResult(
                pattern_id=self.pattern.id,
                category=self.pattern.category,
                raw_value=0.0,
                normalized_score=0.0,
                weight=self.pattern.weight,
                label="wordfreq not installed",
                pattern_version=self.pattern.version,
                pattern_hash=self.pattern_hash,
            )

        words = _CONTENT_WORD_RE.findall(text.lower())
        if len(words) < 30:
            return PatternResult(
                pattern_id=self.pattern.id,
                category=self.pattern.category,
                raw_value=0.0,
                normalized_score=0.0,
                weight=self.pattern.weight,
                label="too few content words",
                pattern_version=self.pattern.version,
                pattern_hash=self.pattern_hash,
            )

        freqs = [zipf_frequency(w, "en") for w in words]
        # Only include words known to the frequency list (zipf > 0)
        freqs = [f for f in freqs if f > 0]
        if len(freqs) < 20:
            return PatternResult(
                pattern_id=self.pattern.id,
                category=self.pattern.category,
                raw_value=0.0,
                normalized_score=0.0,
                weight=self.pattern.weight,
                label="too few known words",
                pattern_version=self.pattern.version,
                pattern_hash=self.pattern_hash,
            )

        std = statistics.stdev(freqs)

        # Invert: low std (narrow vocabulary) → high score (AI-like)
        # threshold_low = std below which score saturates at 1.0 (very predictable)
        # threshold_high = std above which score drops to 0.0 (very diverse = human)
        t_low = float(self.pattern.params.get("threshold_low", 0.70))
        t_high = float(self.pattern.params.get("threshold_high", 1.25))
        normalized = max(0.0, min(1.0, (t_high - std) / (t_high - t_low)))

        return PatternResult(
            pattern_id=self.pattern.id,
            category=self.pattern.category,
            raw_value=round(std, 4),
            normalized_score=normalized,
            weight=self.pattern.weight,
            label=f"Zipf std={std:.3f} over {len(freqs)} content words",
            pattern_version=self.pattern.version,
            pattern_hash=self.pattern_hash,
        )

    def _passive_voice_rate(self, text: str) -> PatternResult:
        """Estimate passive constructions per 100 sentences.

        This deliberately uses a bounded POS-free heuristic.  It is useful as
        a review signal, not as a grammatical parser or authorship verdict.
        """
        sentences = _split_sentences(text)
        if not sentences:
            return self._make_result(0.0, "no sentences")
        matches = len(_PASSIVE_RE.findall(text))
        raw = matches / len(sentences) * float(self.pattern.params.get("per_n_sentences", 100))
        return self._make_result(raw, f"{matches}/{len(sentences)} sentences ({raw:.1f} per 100)")

    def _first_person_rate(self, text: str, word_count: int) -> PatternResult:
        """Estimate first-person sparsity per N words (low usage scores higher)."""
        per_n = float(self.pattern.params.get("per_n_words", 100))
        count = len(_FIRST_PERSON_RE.findall(text))
        rate = count / max(word_count, 1) * per_n
        max_rate = float(self.pattern.params.get("max_rate", 10.0))
        raw = max(0.0, max_rate - rate)
        return self._make_result(raw, f"{rate:.2f} first-person per {int(per_n)} words ({count} matches)")

    def _named_entity_sparsity(self, text: str, word_count: int) -> PatternResult:
        """Estimate missing named entities from capitalized tokens and dates.

        Sentence-initial capitals are excluded where possible; this remains a
        lightweight English-oriented proxy and is intentionally labeled as such.
        """
        tokens = _WORD_RE.findall(text)
        if len(tokens) < 20:
            return self._make_result(0.0, "too few words for entity estimate")
        candidates = 0
        # Count capitalized words that are not sentence starts, plus dates and
        # four-digit years.  Stopwords avoid inflating normal title case.
        stop = {"The", "This", "That", "These", "Those", "A", "An", "And", "But", "For", "From"}
        for token in tokens:
            if token in stop:
                continue
            if token[:1].isupper() or re.fullmatch(r"\d{4}", token):
                candidates += 1
        density = candidates / max(len(tokens), 1)
        # Low entity density is the AI-like signal; raw is sparsity.
        sparsity = max(0.0, min(1.0, 1.0 - density / float(self.pattern.params.get("density_scale", 0.12))))
        return self._make_result(sparsity, f"{candidates} entity-like tokens / {len(tokens)} words")

    def _vocabulary_mismatch(self, text: str) -> PatternResult:
        """Measure lexical register shifts between document chunks.

        Mean content-token length is a dependency-free proxy for abrupt register
        changes.  It intentionally returns zero for short or single-register text.
        """
        tokens = [token.lower() for token in _WORD_RE.findall(text) if len(token) >= 4]
        if len(tokens) < 60:
            return self._make_result(0.0, "too few words for register comparison")
        chunks = [tokens[i : i + max(len(tokens) // 3, 1)] for i in range(0, len(tokens), max(len(tokens) // 3, 1))]
        chunks = [chunk for chunk in chunks if len(chunk) >= 10]
        means = [statistics.fmean(len(token) for token in chunk) for chunk in chunks]
        if len(means) < 2:
            return self._make_result(0.0, "too few chunks")
        mismatch = (max(means) - min(means)) / max(statistics.fmean(means), 1.0)
        return self._make_result(mismatch, f"chunk mean-length range={mismatch:.2f}")

    def _local_repetition(self, text: str) -> PatternResult:
        """Find near-duplicate sentences within a small local window."""
        sentences = _split_sentences(text)
        if len(sentences) < 4:
            return self._make_result(0.0, "too few sentences")
        normalized = [tuple(token.lower() for token in _WORD_RE.findall(sentence)) for sentence in sentences]
        repeated = 0
        window = int(self.pattern.params.get("window", 3))
        threshold = float(self.pattern.params.get("similarity", 0.8))
        for index, current in enumerate(normalized):
            if len(current) < 4:
                continue
            current_set = set(current)
            for prior in normalized[max(0, index - window) : index]:
                if len(prior) < 4:
                    continue
                prior_set = set(prior)
                similarity = len(current_set & prior_set) / max(len(current_set | prior_set), 1)
                if similarity >= threshold:
                    repeated += 1
                    break
        raw = repeated / len(sentences) * 100.0
        return self._make_result(raw, f"{repeated}/{len(sentences)} locally repeated sentences")

    def _paragraph_duplication(self, text: str) -> PatternResult:
        """Detect verbatim duplicate paragraphs using normalized fingerprints."""
        paragraphs = [p for p in re.split(r"\n\s*\n", text) if len(_WORD_RE.findall(p)) >= 5]
        if len(paragraphs) < 3:
            return self._make_result(0.0, "too few paragraphs")
        fingerprints = [" ".join(_WORD_RE.findall(p.lower())) for p in paragraphs]
        duplicate_count = len(fingerprints) - len(set(fingerprints))
        raw = duplicate_count / len(fingerprints) * 100.0
        return self._make_result(raw, f"{duplicate_count}/{len(fingerprints)} duplicate paragraphs")
