# Pattern Catalog and Tuning Log

This is the canonical inventory of all scoring patterns in `aidar`.
Use it to tune thresholds/weights and track why changes were made.

The sections between the GENERATED markers are refreshed by
`aidar patterns catalog --write` — edit the pattern YAMLs, not that block.

## Tuning Workflow

1. Pick one pattern to adjust.
2. Run it against at least one known-human and one known-AI sample.
3. Update `threshold_low` / `threshold_high` (and `version` if detection logic or thresholds changed).
4. Record the change in the tuning log below.
5. Re-run batch scans and compare score drift before/after.

<!-- BEGIN GENERATED: pattern catalog — regenerate with: aidar patterns catalog --write -->

## Category Weights

| Category | Weight |
|---|---:|
| emoji | 0.05 |
| phrases | 0.2 |
| punctuation | 0.15 |
| structure | 0.1 |
| tropes | 0.4 |
| vocabulary | 0.1 |

Source: [`patterns/_weights.yaml`](../patterns/_weights.yaml)

## Aggregation

| Setting | Value | Notes |
|---|---|---|
| `aggregation` | `mean` | Category score combiner (`mean`, `noisy_or`, `mean_plus_cluster`) |
| `cluster.firing_threshold` | `0.3` | Used only when `aggregation` is `mean_plus_cluster` |
| `cluster.scale` | `0.15` | Used only when `aggregation` is `mean_plus_cluster` |
| `cluster.k` | `3` | Used only when `aggregation` is `mean_plus_cluster` |

## Aggregate Labels

| Label | Aggregate score |
|---|---|
| LIKELY HUMAN | 0 – 15 |
| UNCERTAIN | 16 – 29 |
| LIKELY AI | 30 – 100 |

## Pattern Inventory

| Category | Pattern ID | Type | Match Mode | Weight | Version | Severity | `threshold_low` | `threshold_high` | Sources | References | File |
|---|---|---|---|---:|---:|---|---:|---:|---|---|---|
| emoji | `emoji_density` | structural | — | 0.7 | 1 | medium | 0.001 | 0.015 | — | — | [`patterns/emoji/emoji_density.yaml`](../patterns/emoji/emoji_density.yaml) |
| phrases | `ai_idioms` | frequency | word_boundary | 0.85 | 2 | high | 2 | 15 | arxiv-delve-lexical-overrepresentation, declauding, humanizer, wikipedia-signs-of-ai-writing | <https://arxiv.org/abs/2412.11385>, <https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing>, <https://github.com/blader/humanizer>, <https://github.com/oaustegard/claude-skills/tree/main/declauding> | [`patterns/phrases/ai_idioms.yaml`](../patterns/phrases/ai_idioms.yaml) |
| phrases | `challenges_future_template` | frequency | word_boundary | 0.68 | 2 | medium | 0.8 | 7 | wikipedia-signs-of-ai-writing | <https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing> | [`patterns/phrases/challenges_future_template.yaml`](../patterns/phrases/challenges_future_template.yaml) |
| phrases | `filler_openers` | frequency | word_boundary | 0.75 | 3 | high | 1 | 8 | — | — | [`patterns/phrases/filler_openers.yaml`](../patterns/phrases/filler_openers.yaml) |
| phrases | `hedging_phrases` | frequency | word_boundary | 0.9 | 3 | high | 1.5 | 12 | declauding, humanizer | <https://github.com/blader/humanizer>, <https://github.com/oaustegard/claude-skills/tree/main/declauding> | [`patterns/phrases/hedging.yaml`](../patterns/phrases/hedging.yaml) |
| phrases | `llm_markup_artifacts` | regex | — | 0.92 | 1 | high | 0.01 | 0.2 | wikipedia-signs-of-ai-writing | <https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing> | [`patterns/phrases/llm_markup_artifacts.yaml`](../patterns/phrases/llm_markup_artifacts.yaml) |
| phrases | `llm_placeholder_tokens` | regex | — | 0.88 | 1 | high | 0.01 | 0.25 | wikipedia-signs-of-ai-writing | <https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing> | [`patterns/phrases/llm_placeholder_tokens.yaml`](../patterns/phrases/llm_placeholder_tokens.yaml) |
| phrases | `llm_reference_artifacts` | regex | — | 0.95 | 1 | high | 0.01 | 0.2 | wikipedia-signs-of-ai-writing | <https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing> | [`patterns/phrases/llm_reference_artifacts.yaml`](../patterns/phrases/llm_reference_artifacts.yaml) |
| phrases | `llm_tracking_parameters` | regex | — | 0.9 | 1 | high | 0.01 | 0.15 | wikipedia-signs-of-ai-writing | <https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing> | [`patterns/phrases/llm_tracking_parameters.yaml`](../patterns/phrases/llm_tracking_parameters.yaml) |
| phrases | `notability_media_overattribution` | frequency | word_boundary | 0.76 | 2 | medium | 1.5 | 11 | wikipedia-signs-of-ai-writing | <https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing> | [`patterns/phrases/notability_media_overattribution.yaml`](../patterns/phrases/notability_media_overattribution.yaml) |
| phrases | `second_person_address` | frequency | word_boundary | 0.7 | 3 | medium | 1 | 8 | — | — | [`patterns/phrases/second_person_address.yaml`](../patterns/phrases/second_person_address.yaml) |
| phrases | `transition_overload` | frequency | word_boundary | 0.35 | 2 | low | 1 | 6 | humanizer, wikipedia-signs-of-ai-writing | <https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing>, <https://github.com/blader/humanizer> | [`patterns/phrases/transition_overload.yaml`](../patterns/phrases/transition_overload.yaml) |
| punctuation | `ellipsis_overuse` | regex | — | 0.4 | 1 | low | 1 | 6 | — | — | [`patterns/punctuation/ellipsis.yaml`](../patterns/punctuation/ellipsis.yaml) |
| punctuation | `em_dash_overuse` | regex | — | 0.85 | 1 | high | 2 | 10 | marginalia-hn-em-dash | <https://www.marginalia.nu/weird-ai-crap/hn/> | [`patterns/punctuation/em_dash.yaml`](../patterns/punctuation/em_dash.yaml) |
| punctuation | `exclamation_rate` | regex | — | 0.2 | 1 | low | 0.5 | 8 | wikipedia-signs-of-ai-writing | <https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing> | [`patterns/punctuation/exclamation_rate.yaml`](../patterns/punctuation/exclamation_rate.yaml) |
| punctuation | `semicolon_overuse` | regex | — | 0.3 | 1 | low | 2 | 8 | — | — | [`patterns/punctuation/semicolons.yaml`](../patterns/punctuation/semicolons.yaml) |
| structure | `bullet_point_density` | structural | — | 0.75 | 1 | medium | 0.1 | 0.45 | — | — | [`patterns/structure/bullet_density.yaml`](../patterns/structure/bullet_density.yaml) |
| structure | `header_frequency` | structural | — | 0.6 | 1 | medium | 0.003 | 0.015 | — | — | [`patterns/structure/header_frequency.yaml`](../patterns/structure/header_frequency.yaml) |
| structure | `local_repetition` | linguistic | — | 0.25 | 1 | low | 2 | 25 | wikipedia-signs-of-ai-writing | <https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing> | [`patterns/structure/local_repetition.yaml`](../patterns/structure/local_repetition.yaml) |
| structure | `paragraph_duplication` | linguistic | — | 0.3 | 1 | medium | 2 | 20 | wikipedia-signs-of-ai-writing | <https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing> | [`patterns/structure/paragraph_duplication.yaml`](../patterns/structure/paragraph_duplication.yaml) |
| structure | `paragraph_uniformity` | structural | — | 0.5 | 1 | low | 0.2 | 0.8 | — | — | [`patterns/structure/paragraph_uniformity.yaml`](../patterns/structure/paragraph_uniformity.yaml) |
| structure | `question_avoidance` | linguistic | — | 0 | 3 | low | 0 | 0.03 | — | — | [`patterns/structure/question_avoidance.yaml`](../patterns/structure/question_avoidance.yaml) |
| structure | `sentence_burstiness` | linguistic | — | 0.65 | 2 | medium | 0.2 | 0.7 | gptzero-burstiness | <https://gptzero.me/faq> | [`patterns/structure/sentence_burstiness.yaml`](../patterns/structure/sentence_burstiness.yaml) |
| tropes | `adverb_signposts` | regex | — | 0.35 | 1 | low | 0.3 | 1.5 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/adverb_signposts.yaml`](../patterns/tropes/adverb_signposts.yaml) |
| tropes | `ai_section_headers` | html_regex | — | 0.85 | 1 | high | 0.5 | 4 | tropes-fyi, wikipedia-signs-of-ai-writing | <https://tropes.fyi/directory>, <https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing> | [`patterns/tropes/ai_section_headers.yaml`](../patterns/tropes/ai_section_headers.yaml) |
| tropes | `ai_writing_tropes` | frequency | word_boundary | 0.95 | 5 | high | 1 | 12 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/ai_writing_tropes.yaml`](../patterns/tropes/ai_writing_tropes.yaml) |
| tropes | `aphoristic_closer` | regex | — | 0.2 | 1 | low | 0.3 | 1.5 | declauding | <https://github.com/oaustegard/claude-skills/tree/main/declauding> | [`patterns/tropes/aphoristic_closer.yaml`](../patterns/tropes/aphoristic_closer.yaml) |
| tropes | `bold_first_bullets` | html_regex | — | 0.85 | 2 | high | 1 | 8 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/bold_first_bullets.yaml`](../patterns/tropes/bold_first_bullets.yaml) |
| tropes | `compulsive_counting` | regex | — | 0.4 | 1 | medium | 0.3 | 2 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/compulsive_counting.yaml`](../patterns/tropes/compulsive_counting.yaml) |
| tropes | `confessional_openers` | regex | — | 0.2 | 1 | low | 0.3 | 1.5 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/confessional_openers.yaml`](../patterns/tropes/confessional_openers.yaml) |
| tropes | `em_dash_continuations` | regex | — | 0.4 | 1 | medium | 0.3 | 1.5 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/em_dash_continuations.yaml`](../patterns/tropes/em_dash_continuations.yaml) |
| tropes | `first_person_sparsity` | linguistic | — | 0.2 | 2 | low | 8.5 | 9.8 | pnas-llm-writing-style | <https://arxiv.org/abs/2410.16107> | [`patterns/tropes/first_person_sparsity.yaml`](../patterns/tropes/first_person_sparsity.yaml) |
| tropes | `formulaic_clause_openers` | regex | — | 0.2 | 1 | low | 0.3 | 1.5 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/formulaic_clause_openers.yaml`](../patterns/tropes/formulaic_clause_openers.yaml) |
| tropes | `historical_tech_triad` | regex | — | 0.2 | 1 | low | 0.3 | 1.5 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/historical_tech_triad.yaml`](../patterns/tropes/historical_tech_triad.yaml) |
| tropes | `juridical_register` | regex | — | 0.2 | 1 | low | 0.3 | 1.5 | declauding | <https://github.com/oaustegard/claude-skills/tree/main/declauding> | [`patterns/tropes/juridical_register.yaml`](../patterns/tropes/juridical_register.yaml) |
| tropes | `list_intro_phrases` | frequency | contains | 0.35 | 1 | low | 0.5 | 4 | wikipedia-signs-of-ai-writing | <https://en.wikipedia.org/wiki/Wikipedia:Signs_of_AI_writing> | [`patterns/tropes/list_intro_phrases.yaml`](../patterns/tropes/list_intro_phrases.yaml) |
| tropes | `listicle_trenchcoat` | regex | — | 0.4 | 1 | medium | 0.3 | 2 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/listicle_trenchcoat.yaml`](../patterns/tropes/listicle_trenchcoat.yaml) |
| tropes | `negative_parallelism` | regex | — | 0.9 | 2 | high | 0.5 | 5 | declauding, humanizer, tropes-fyi | <https://tropes.fyi>, <https://github.com/blader/humanizer>, <https://github.com/oaustegard/claude-skills/tree/main/declauding> | [`patterns/tropes/negative_parallelism.yaml`](../patterns/tropes/negative_parallelism.yaml) |
| tropes | `negative_parallelism_plain` | regex | — | 0.3 | 1 | low | 2 | 8 | humanizer, tropes-fyi | <https://tropes.fyi>, <https://github.com/blader/humanizer> | [`patterns/tropes/negative_parallelism_plain.yaml`](../patterns/tropes/negative_parallelism_plain.yaml) |
| tropes | `passive_voice_density` | linguistic | — | 0 | 2 | low | 2 | 15 | pnas-llm-writing-style | <https://arxiv.org/abs/2410.16107> | [`patterns/tropes/passive_voice_density.yaml`](../patterns/tropes/passive_voice_density.yaml) |
| tropes | `retroactive_significance` | regex | — | 0.2 | 1 | low | 0.3 | 1.5 | declauding | <https://github.com/oaustegard/claude-skills/tree/main/declauding> | [`patterns/tropes/retroactive_significance.yaml`](../patterns/tropes/retroactive_significance.yaml) |
| tropes | `rhetorical_qa` | regex | — | 0.4 | 1 | medium | 0.3 | 1.5 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/rhetorical_qa.yaml`](../patterns/tropes/rhetorical_qa.yaml) |
| tropes | `self_grading` | regex | — | 0.2 | 1 | low | 0.3 | 1.5 | declauding | <https://github.com/oaustegard/claude-skills/tree/main/declauding> | [`patterns/tropes/self_grading.yaml`](../patterns/tropes/self_grading.yaml) |
| tropes | `short_punchy_fragments` | regex | — | 0.8 | 2 | medium | 1.5 | 8 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/short_punchy_fragments.yaml`](../patterns/tropes/short_punchy_fragments.yaml) |
| tropes | `signposted_conclusion` | regex | — | 0.35 | 1 | low | 0.3 | 1.5 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/signposted_conclusion.yaml`](../patterns/tropes/signposted_conclusion.yaml) |
| tropes | `spec_ese` | regex | — | 0.2 | 1 | low | 0.3 | 1.5 | declauding | <https://github.com/oaustegard/claude-skills/tree/main/declauding> | [`patterns/tropes/spec_ese.yaml`](../patterns/tropes/spec_ese.yaml) |
| tropes | `tricolon_abuse` | regex | — | 0.8 | 1 | medium | 0.5 | 4 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/tricolon_abuse.yaml`](../patterns/tropes/tricolon_abuse.yaml) |
| tropes | `unicode_arrows` | regex | — | 0.6 | 1 | medium | 0.2 | 1.5 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/tropes/unicode_arrows.yaml`](../patterns/tropes/unicode_arrows.yaml) |
| tropes | `verification_provenance` | regex | — | 0.2 | 1 | low | 0.3 | 1.5 | declauding | <https://github.com/oaustegard/claude-skills/tree/main/declauding> | [`patterns/tropes/verification_provenance.yaml`](../patterns/tropes/verification_provenance.yaml) |
| vocabulary | `ai_word_choice_tropes` | frequency | word_boundary | 0.8 | 3 | high | 1 | 10 | tropes-fyi | <https://tropes.fyi/directory> | [`patterns/vocabulary/ai_word_choice_tropes.yaml`](../patterns/vocabulary/ai_word_choice_tropes.yaml) |
| vocabulary | `formal_register` | frequency | word_boundary | 0.65 | 2 | medium | 2 | 10 | — | — | [`patterns/vocabulary/formal_register.yaml`](../patterns/vocabulary/formal_register.yaml) |
| vocabulary | `named_entity_sparsity` | linguistic | — | 0.2 | 1 | low | 0.2 | 0.8 | pnas-llm-writing-style | <https://arxiv.org/abs/2410.16107> | [`patterns/vocabulary/named_entity_sparsity.yaml`](../patterns/vocabulary/named_entity_sparsity.yaml) |
| vocabulary | `rare_word_density` | frequency | word_boundary | 0.55 | 2 | medium | 1.5 | 8 | — | — | [`patterns/vocabulary/rare_word_density.yaml`](../patterns/vocabulary/rare_word_density.yaml) |
| vocabulary | `type_token_ratio` | linguistic | — | 0.7 | 1 | medium | 0.15 | 0.55 | mattr-lexical-diversity | <https://doi.org/10.1016/j.rmal.2024.100168> | [`patterns/vocabulary/type_token_ratio.yaml`](../patterns/vocabulary/type_token_ratio.yaml) |
| vocabulary | `vocabulary_mismatch` | linguistic | — | 0.2 | 1 | low | 0.05 | 0.35 | pnas-llm-writing-style | <https://arxiv.org/abs/2410.16107> | [`patterns/vocabulary/vocabulary_mismatch.yaml`](../patterns/vocabulary/vocabulary_mismatch.yaml) |
| vocabulary | `word_freq_variance` | linguistic | — | 0.8 | 1 | medium | 0.7 | 1.25 | arxiv-detectgpt, wordfreq | <https://arxiv.org/abs/2301.11305>, <https://github.com/rspeer/wordfreq> | [`patterns/vocabulary/word_freq_variance.yaml`](../patterns/vocabulary/word_freq_variance.yaml) |

Thresholds are per-1000-words rates for `frequency`/`regex` patterns and raw metric values for `structural`/`linguistic` patterns. `match_mode` applies to `frequency` patterns only (`contains` unless the YAML says otherwise).

<!-- END GENERATED: pattern catalog -->

## Explicitly unsupported signals

Dead-metaphor reuse and one-point dilution are semantic research ideas, not
active patterns. Aidar does not currently ship an embedding model or claim to
recognize either signal. Perplexity scoring and per-model fingerprinting are
also unavailable until a licensed, benchmarked dependency and provenance are
added. Keeping these ideas out of the active registry prevents silent scoring
and makes the limitation visible to users.

## Tuning Log

Add one row per pattern change.

| Date | Pattern ID | Change | Why | Evidence Sample(s) | Expected Impact | Done By |
|---|---|---|---|---|---|---|
| 2026-03-08 | `llm_reference_artifacts` | Added pattern (v1) | Capture high-precision LLM artifact tokens | Wikipedia AI-sign indicators | Increase precision on copy/paste AI output | codex |
| 2026-11-10 | `unicode_arrows` | Added pattern (v1) | Arrow glyphs in prose; supersedes Unicode Decoration terms (`tropes.fyi` notes Claude's `->` arrow habit; weight 0.60) (`0d6823d`) | 54-doc labelled corpus: 0% human fire rate, 0.04 vs 0.48 per 1k words, AUC 0.60 (`0d6823d`) | not recorded (sanity check only; tropes AUC 0.78 -> 0.81 overall) (`0d6823d`) | `0d6823d` |
| 2026-11-10 | `compulsive_counting` | Added pattern (v1) | Announced list counts (`for two reasons`) from `tropes.fyi` candidates (`0d6823d`) | 54-doc labelled corpus: 0% human fire rate, AUC 0.53 (`0d6823d`) | not recorded (`0d6823d`) | `0d6823d` |
| 2026-11-10 | `listicle_trenchcoat` | Added pattern (v1) | Paragraph-initial ordinals (`The first ...`); supersedes fixed noun-pair terms (`0d6823d`) | 54-doc labelled corpus: 0% human fire rate, AUC 0.57, superset on AI docs (`0d6823d`) | Higher precision (AI doc firing only mid-sentence no longer fires) (`0d6823d`) | `0d6823d` |
| 2026-11-10 | `rhetorical_qa` | Added pattern (v1) | `The X? A Y.` self-answered question; supersedes bare `the result?` terms (`0d6823d`) | 54-doc labelled corpus: 0% human fire rate, AUC 0.55 (`0d6823d`) | Higher precision (human doc with bare `the result?` no longer fires) (`0d6823d`) | `0d6823d` |
| 2026-11-10 | `signposted_conclusion` | Added pattern (v1) | Conclusion signposts moved out of `ai_writing_tropes` and `filler_openers` (`0d6823d`) | 54-doc labelled corpus: 0% human fire rate, AUC 0.55 (`0d6823d`) | not recorded (`0d6823d`) | `0d6823d` |
| 2026-11-10 | `juridical_register` | Added pattern (v1) | Port of `declauding` linter category; weight 0.20 to avoid diluting tropes mean (`0d6823d`) | 54-doc labelled corpus: 0% human fire rate; 0.35 weight cost -0.02 AUC vs ~0.00 at 0.20 (`0d6823d`) | not recorded (`0d6823d`) | `0d6823d` |
| 2026-11-10 | `verification_provenance` | Added pattern (v1) | Port of `declauding` linter category; weight 0.20 to avoid diluting tropes mean (`0d6823d`) | 54-doc labelled corpus: 0% human fire rate; declauding batch weight tuning 0.35 -> 0.20 (`0d6823d`) | not recorded (`0d6823d`) | `0d6823d` |
| 2026-11-10 | `self_grading` | Added pattern (v1) | Port of `declauding` linter category (supersedes `it's worth noting` term); weight 0.20 (`0d6823d`) | 54-doc labelled corpus: 0% human fire rate, AUC 0.53 (`0d6823d`) | not recorded (`0d6823d`) | `0d6823d` |
| 2026-11-10 | `spec_ese` | Added pattern (v1) | Port of `declauding` linter category; weight 0.20 to avoid diluting tropes mean (`0d6823d`) | 54-doc labelled corpus: 0% human fire rate; declauding batch weight tuning 0.35 -> 0.20 (`0d6823d`) | not recorded (`0d6823d`) | `0d6823d` |
| 2026-11-10 | `aphoristic_closer` | Added pattern (v1) | Port of `declauding` linter category; weight 0.20 to avoid diluting tropes mean (`0d6823d`) | 54-doc labelled corpus: 0% human fire rate; declauding batch weight tuning 0.35 -> 0.20 (`0d6823d`) | not recorded (`0d6823d`) | `0d6823d` |
| 2026-11-10 | `retroactive_significance` | Added pattern (v1) | Port of `declauding` linter category; weight 0.20 to avoid diluting tropes mean (`0d6823d`) | 54-doc labelled corpus: 0% human fire rate; declauding batch weight tuning 0.35 -> 0.20 (`0d6823d`) | not recorded (`0d6823d`) | `0d6823d` |
| 2026-11-10 | `ai_writing_tropes` | Version bump `v3 -> v4` | Removed terms moved to dedicated T5 patterns (`unicode_arrows`, `listicle_trenchcoat`, `rhetorical_qa`, `signposted_conclusion`, `self_grading`) (`0d6823d`) | 54-doc labelled corpus: tropes AUC 0.78 -> 0.81, `LIKELY HUMAN` 30/34 -> 33/34 (`0d6823d`) | Avoid duplicated scoring with dedicated T5 patterns (`0d6823d`) | `0d6823d` |
| 2026-11-10 | `negative_parallelism_plain` | Added pattern (v1) | Split plain within-sentence `not X, but Y` contrast from staged `negative_parallelism` per `humanizer` v4.0.0; weight 0.30, thresholds 2.0/8.0 (`f3a4774`) | Corpus sanity: fires on 1/34 human docs, 0 AI docs (`f3a4774`) | Ordinary legitimate contrasts score zero; only saturation scores (`f3a4774`) | `f3a4774` |
| 2026-11-10 | `negative_parallelism` | Version bump `v1 -> v2` | Kept staged contrast forms and added cross-sentence subject-reprise regex using `declauding` v0.14.0 negation-first nouns (`f3a4774`) | Corpus sanity: `negative_parallelism` AUC 0.5243 -> 0.5412 (`f3a4774`) | Focus high weight (0.90) on staged reframe (`f3a4774`) | `f3a4774` |
| 2026-11-10 | `sentence_burstiness` | Version bump `v1 -> v2` | Switched `_split_sentences` to prose-only (exclude markdown headings, bullets, ordered items, table rows) (`0ec2453`) | Author corpus: `setup-obsidian-sync` 13/23 units swallowed, `vault-76` 19/50, `remoting-into-wsl2` 16/28; AUC 0.3978 -> 0.5941 (`0ec2453`) | Measures prose rhythm instead of scaffolding; fixes inverted AUC (`0ec2453`) | `0ec2453` |
| 2026-11-10 | `question_avoidance` | Version bump `v1 -> v2` | Shares prose-only `_split_sentences`; excludes questions inside bullets/headings/tables (`0ec2453`) | Corpus sanity: AUC 0.6441 -> 0.5963 (`0ec2453`) | Measures prose questions only (`0ec2453`) | `0ec2453` |
| 2026-11-10 | `hedging_phrases` | Version bump `v2 -> v3` | Removed 15 plain emphatic markers per `humanizer` v4.0.0 & `declauding` v0.14.0; kept 18 RLHF service-frame phrases; set `match_mode: word_boundary` (`3a2ebdd`) | 5 removed terms fired on human posts (`absolutely` 3, `genuinely` 5, `honestly` 2); AUC 0.436 -> 0.525 (`3a2ebdd`) | Fixes inverted AUC; stops penalizing ordinary human hedges (`3a2ebdd`) | `3a2ebdd` |
| 2026-11-10 | `transition_overload` | Version bump `v1 -> v2` | Cut terms to `Additionally`, `Consequently`, `Notably` per Wikipedia rev 1384930421; weight 0.70 -> 0.35; set `match_mode: word_boundary` (`3a2ebdd`) | 20 removed connectives fired on 17.6% of human docs, 0 AI docs; AUC 0.375 -> 0.525 (`3a2ebdd`) | Fixes inverted AUC (`3a2ebdd`) | `3a2ebdd` |
| 2026-11-10 | `ai_idioms` | Version bump `v1 -> v2` | Kept only terms corroborated by Wikipedia, `humanizer` s12, or `declauding`; folded `realm`/`foster`; set `match_mode: word_boundary` (`3a2ebdd`; citation repaired `4e34aaa`) | Corpus sanity: AUC 0.4272 -> 0.4941 (`3a2ebdd`) | Reduces false positives on uncorroborated idioms (`3a2ebdd`) | `3a2ebdd` |
| 2026-11-10 | `filler_openers` | Version bump `v1 -> v2 -> v3` | Removed conclusion signposts moved to `signposted_conclusion` (`0d6823d`); set `match_mode: word_boundary` (`3a2ebdd`) | not recorded per-pattern (post-change aggregate AUC 0.7507 -> 0.7941) (`3a2ebdd`) | Avoids duplicate scoring and substring false positives while matching punctuation-adjacent openers (`0d6823d`, `3a2ebdd`) | `0d6823d`, `3a2ebdd` |
| 2026-11-10 | `second_person_address` | Version bump `v2 -> v3` | Set `match_mode: word_boundary` (`3a2ebdd`; bad HN citation removed `4e34aaa`) | not recorded (`3a2ebdd`) | Whole-word matching for frequency terms (`3a2ebdd`) | `3a2ebdd` |
| 2026-11-10 | `notability_media_overattribution` | Version bump `v1 -> v2` | Set `match_mode: word_boundary` (`3a2ebdd`) | not recorded (`3a2ebdd`) | Whole-word matching for frequency terms (`3a2ebdd`) | `3a2ebdd` |
| 2026-11-10 | `challenges_future_template` | Version bump `v1 -> v2` | Set `match_mode: word_boundary` (`3a2ebdd`) | not recorded (`3a2ebdd`) | Whole-word matching for frequency terms (`3a2ebdd`) | `3a2ebdd` |
| 2026-11-10 | `ai_word_choice_tropes` | Version bump `v2 -> v3` | Dropped `certainly,`/`certainly.` fragment terms (plain hedge); set `match_mode: word_boundary` (`3a2ebdd`) | not recorded (`3a2ebdd`) | Allows whole-word matching without punctuation-fragment mismatches (`3a2ebdd`) | `3a2ebdd` |
| 2026-11-10 | `rare_word_density` | Version bump `v1 -> v2` | Changed `match_mode: exact` -> `word_boundary` alias (`3a2ebdd`) | not recorded (`3a2ebdd`) | Consistent explicit `word_boundary` config (`3a2ebdd`) | `3a2ebdd` |
| 2026-11-10 | `formal_register` | Version bump `v1 -> v2` | Changed `match_mode: exact` -> `word_boundary` alias (`3a2ebdd`) | not recorded (`3a2ebdd`) | Consistent explicit `word_boundary` config (`3a2ebdd`) | `3a2ebdd` |

