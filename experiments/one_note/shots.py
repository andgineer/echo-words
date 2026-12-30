"""One question to a model and the production prompt it is asked with."""

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from echo_words.follow_up import follow_up_material, follow_up_prompt
from echo_words.interpretations import Inquiry
from echo_words.prompt import (
    Chip,
    Exchange,
    build_attestation_prompt,
    build_deep_translation_prompt,
    build_prompt,
    build_reverse_prompt,
)
from echo_words.wording import split_words
from language_items import LANGUAGE_CASES, LanguageCase

from one_note.follow_up_cases import (
    FOLLOW_UP_BY_ID,
    SENTENCE_FOLLOW_UP_BY_ID,
    FollowUpCase,
    follow_up_entries,
    sentence_entries,
)
from one_note.languages import LANGUAGES, TARGET_NAME

_OBSOLETE_PROMPTS = (
    Path(__file__).parent.parent / "prompts" / "one-note-text.txt",
    Path(__file__).parent.parent / "prompts" / "one-note-vocab.txt",
)
READINGS_KIND = "readings"
REVERSE_KIND = "reverse"
# Typed input whose answer names the language it is written in.
LANGUAGE_KIND = "language"
# The Serbian tab's own answer to a Russian word letters leave open: the judgement, the
# article beside it, and the second judgement of a correction the article puts in.
OFFER_KIND = "offer"
OFFER_ARTICLE_KIND = "offer-article"
OFFER_CORRECTION_KIND = "offer-correction"
REVERSE_BENCH_KINDS = frozenset({REVERSE_KIND, OFFER_KIND, OFFER_ARTICLE_KIND, OFFER_CORRECTION_KIND})
# The judgement production asks in parallel with a whole-text chip's article.
WHOLE_CHIP_JUDGEMENT_KIND = "whole-chip-judgement"
FOLLOW_UP_KIND = "follow-up"
SENTENCE_FOLLOW_UP_KIND = "sentence-follow-up"
DEEP_TRANSLATION_KIND = "deep-translation"
FOLLOW_UP_KINDS = {FOLLOW_UP_KIND, SENTENCE_FOLLOW_UP_KIND}
JUDGEMENT_KINDS = frozenset(
    {"attestation", "correction", OFFER_KIND, OFFER_CORRECTION_KIND, WHOLE_CHIP_JUDGEMENT_KIND},
)

# A tap on the chip that is a formula's whole wording, and typed submissions whose branch
# the answer decides. Asked on demand and screened on their own: no tier counts them and
# no gate reads them.
WHOLE_CHIP_KIND = "whole-chip"
# Every typed verdict is recorded under the kind the first typed formulas were, so the
# directories holding those still screen them apart from any tier.
TYPED_KIND = "formula"

# A noun carded in the form a learners' dictionary cites, article and all. Asked on demand and
# screened on its own: no tier counts these, and the controls beside them must come back as typed.
ARTICLE_KIND = "noun-article"


@dataclass
class Shot:
    shot_id: str
    kind: str
    lang: str
    source: str
    context: str = ""
    expected_groups: list[list[str]] = field(default_factory=list)
    expects_morphology: bool = False
    expression: bool = False
    expected_kind: str | None = None
    accepted: list[str] = field(default_factory=list)
    selected_segment_kind: str = ""
    expected_suggestion: str = ""
    prompt_hash: str = ""
    answered_by: str | None = None
    # The lane whose provisional deltas lost the race, when another finished first.
    replaced_from: str | None = None
    t_first: float | None = None
    t_total: float | None = None
    error: str | None = None
    text: str = ""
    payload: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)
    # The completed turns a follow-up question is asked after, each with the reply the
    # pool actually gave it.
    exchanges: list[dict] = field(default_factory=list)


def asks_for_unit(shot: Shot) -> bool:
    # What the submit box sends: a one-word submission is forced to the unit branch
    # there, so an attested shot — every one of them a single word — has to carry the
    # same instruction. Measuring it on the open-branch prompt would measure a prompt
    # the app never sends for that input, and the selected-unit prompt has no text
    # branch at all, which is the very thing the split has to be scored on.
    if shot.kind == ARTICLE_KIND and shot.context:
        return True
    return shot.kind in {"context", "typo", WHOLE_CHIP_KIND} or len(split_words(shot.source)) == 1


def inquiry(shot: Shot) -> Inquiry:
    return Inquiry(LANGUAGES[shot.lang], shot.source, TARGET_NAME, shot.context)


def prompt_for(shot: Shot) -> str:
    if shot.kind == READINGS_KIND:
        return inquiry(shot).prompt()
    if shot.kind == FOLLOW_UP_KIND:
        return follow_up_prompt_for(shot)
    if shot.kind == SENTENCE_FOLLOW_UP_KIND:
        return follow_up_prompt_for(shot, SENTENCE_FOLLOW_UP_BY_ID, sentence_entries())
    if shot.kind == DEEP_TRANSLATION_KIND:
        return build_deep_translation_prompt(LANGUAGES[shot.lang], shot.source, TARGET_NAME)
    if shot.kind in JUDGEMENT_KINDS:
        return build_attestation_prompt(LANGUAGES[shot.lang], shot.source)
    if shot.kind == REVERSE_KIND:
        return build_reverse_prompt(LANGUAGES[shot.lang], shot.source, TARGET_NAME)
    if shot.kind == LANGUAGE_KIND:
        return build_prompt(
            LANGUAGES[shot.lang],
            shot.source,
            LANGUAGE_BY_ID[shot.shot_id].target,
            unit_intent=asks_for_unit(shot),
            typed=True,
        )
    return build_prompt(
        LANGUAGES[shot.lang],
        shot.source,
        TARGET_NAME,
        context=shot.context,
        unit_intent=asks_for_unit(shot),
        # A chip comes from the app's own answer; everything else the reader typed.
        typed=shot.kind not in {"context", WHOLE_CHIP_KIND}
        and not (shot.kind == ARTICLE_KIND and shot.context),
    )


def prompt_fingerprint(shot: Shot) -> str:
    return hashlib.sha256(prompt_for(shot).encode()).hexdigest()[:12]


def assert_no_prompt_drift() -> None:
    existing = [str(path) for path in _OBSOLETE_PROMPTS if path.exists()]
    if existing:
        raise RuntimeError(
            "obsolete branch prompt fixtures must be removed; production has one prompt: "
            + ", ".join(existing),
        )


def language_id(case: LanguageCase) -> str:
    return f"language-{case.lang}-{case.case_id}"


LANGUAGE_BY_ID = {language_id(case): case for case in LANGUAGE_CASES}


def follow_up_prompt_for(
    shot: Shot,
    cases: dict[str, FollowUpCase] = FOLLOW_UP_BY_ID,
    entries: dict[str, dict] | None = None,
) -> str:
    """The prompt production builds for this question, from the entry's own markup."""
    entry = (entries if entries is not None else follow_up_entries())[cases[shot.shot_id].entry]
    material = follow_up_material(
        submitted=entry["word"],
        question=shot.source,
        analysis_html=entry["analysis"],
        analysed_as=entry["analysed_as"],
        context=entry["context"],
        chips=[Chip(chip["label"], chip["note"]) for chip in entry["chips"]],
        detail_html=entry["detail"],
        shape=entry.get("shape", "unit"),
        exchanges=[Exchange(turn["question"], turn["answer"]) for turn in shot.exchanges],
    )
    # The fixtures ask in Russian, so the page that sends them is the Russian one.
    return follow_up_prompt(LANGUAGES[shot.lang], TARGET_NAME, material, locale="ru")
