"""Shots that exist only once an earlier answer is in: clicks, corrections, later turns."""

from echo_words.answer_parser import extract_answer
from echo_words.card import ParsedText
from reverse_items import OFFER_WORDS

from one_note.fixtures import (
    follow_up_shot,
    attestation_id,
    correction_id,
    offer_article_id,
    offer_correction_id,
    offer_id,
)
from one_note.follow_up_cases import FOLLOW_UP_CASES, FollowUpCase
from one_note.languages import LANGUAGES, normalize
from one_note.metrics import complete, judgement_refused
from one_note.shots import OFFER_CORRECTION_KIND, Shot
from one_note.text_metrics import filled_combination_labels
from one_note.tier_cases import CLICK_BY_ID, ClickCase


def correction_shots(recorded: dict[str, Shot]) -> list[Shot]:
    """The second judgement, about the wording an answer put in place of a refused one.

    Derived rather than registered: that wording is the answer's own, so it cannot be
    written down before the run. Production asks it wherever a refusal would otherwise
    be overruled by the bare word `typo`, and its count therefore varies with the draw,
    which is why these calls sit outside every frozen tier total.
    """
    rows = []
    for shot in recorded.values():
        if not judgement_refused(recorded.get(attestation_id(shot.shot_id))):
            continue
        corrected = correction_wording(shot)
        if corrected:
            rows.append(Shot(correction_id(shot.shot_id), "correction", shot.lang, corrected))
    return rows


def correction_wording(shot: Shot) -> str:
    """The second wording a note would carry, read exactly as production reads it.

    The reconciled relation, not the claimed one, and empty where the answer headed
    itself with the submission: there is no second wording there to ask about.
    """
    if shot.metrics.get("word_relation") != "typo":
        return ""
    word = str(shot.payload.get("word") or "")
    return "" if normalize(word, shot.lang) == normalize(shot.source, shot.lang) else word


def find_segment(shot: Shot, case: ClickCase):
    if shot.metrics.get("actual_kind") != "text":
        return None
    parsed = extract_answer(shot.text, shot.source, LANGUAGES[shot.lang])
    if not isinstance(parsed, ParsedText):
        return None
    combination_labels = {
        normalize(label, shot.lang) for _index, label in filled_combination_labels(shot)
    }
    wanted = normalize(case.label, shot.lang)
    return next(
        (
            (segment, segment_kind)
            for segment in parsed.segments
            # The fixture names the chip by the words it spans; the chip itself is
            # named by the answer, and it is that name a tap submits.
            if wanted in {
                normalize(segment.label, shot.lang),
                normalize(segment.surface, shot.lang),
            }
            and (
                segment_kind := (
                    "combination"
                    if normalize(segment.surface or segment.label, shot.lang)
                    in combination_labels
                    else "standalone"
                )
            )
            == case.segment_kind
        ),
        None,
    )


def context_shots(recorded: dict[str, Shot]) -> list[Shot]:
    rows: list[Shot] = []
    for case in CLICK_BY_ID.values():
        source = recorded.get(case.text_id)
        selected = find_segment(source, case) if source is not None else None
        if source is None or selected is None:
            continue
        segment, segment_kind = selected
        rows.append(
            Shot(
                case.shot_id,
                "context",
                source.lang,
                segment.label,
                context=segment.context,
                expects_morphology=case.segment_kind == "combination",
                expected_kind="unit",
                selected_segment_kind=segment_kind,
            ),
        )
    return rows


def offer_correction_shots(recorded: dict[str, Shot]) -> list[Shot]:
    """The second judgement production asks where the article corrected a refused word."""
    rows = []
    for slug, _word in OFFER_WORDS:
        if not judgement_refused(recorded.get(offer_id(slug))):
            continue
        article = recorded.get(offer_article_id(slug))
        corrected = correction_wording(article) if article is not None else ""
        if corrected:
            rows.append(Shot(offer_correction_id(slug), OFFER_CORRECTION_KIND, "sr", corrected))
    return rows


def follow_up_next_turns(
    recorded: dict[str, Shot],
    cases: tuple[FollowUpCase, ...] = FOLLOW_UP_CASES,
) -> list[Shot]:
    """Each later turn, asked after the reply its earlier turn actually got."""
    rows = []
    for case in cases:
        earlier = recorded.get(case.follows) if case.follows else None
        if earlier is None or not complete(earlier):
            continue
        turns = [*earlier.exchanges, {"question": earlier.source, "answer": earlier.text}]
        rows.append(follow_up_shot(case, turns))
    return rows


# In the order each reads what the ones before it recorded.
DERIVED_GROUPS = (context_shots, correction_shots, offer_correction_shots)
