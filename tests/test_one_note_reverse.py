import json
from dataclasses import replace

from one_note.derived_shots import offer_correction_shots
from one_note.family_packets import reverse_review_packet
from one_note.fixtures import (
    offer_article_id,
    offer_correction_id,
    offer_id,
    offer_shots,
    reverse_shots,
)
from one_note.gates import OFFER_FIXTURES, REVERSE_FIXTURES, offer_outcome
from one_note.metrics import complete, score
from one_note.recordings import append
from one_note.reports import report
from one_note.shots import (
    OFFER_ARTICLE_KIND,
    OFFER_CORRECTION_KIND,
    OFFER_KIND,
    Shot,
    prompt_fingerprint,
    prompt_for,
)


def _reverse_answer(read_as: str, *equivalents: tuple[str, str, str], verdict: str = "word") -> str:
    return json.dumps(
        {
            "verdict": verdict,
            "read_as": read_as,
            "equivalents": [
                {"word": word, "example": example, "form": form}
                for word, example, form in equivalents
            ],
        },
        ensure_ascii=False,
    )


def _reverse_shot(shot_id: str, text: str) -> Shot:
    shot = next(shot for shot in reverse_shots() if shot.shot_id == shot_id)
    return score(replace(shot, text=text, answered_by="provider", t_total=1.0))


def test_the_reverse_manifest_is_frozen_and_asks_the_production_prompts():
    reverse = reverse_shots()
    offers = offer_shots()

    assert len(reverse) == REVERSE_FIXTURES
    assert len(offers) == 2 * OFFER_FIXTURES
    assert len({shot.shot_id for shot in (*reverse, *offers)}) == len(reverse) + len(offers)
    stol = next(shot for shot in reverse if shot.shot_id == "reverse-de-stol")
    assert prompt_for(stol).startswith("You are a bilingual dictionary from Russian into Deutsch")
    judgement, article = offers[:2]
    assert '"used": true or false' in prompt_for(judgement)
    # What the submit box sends for one typed word: the selected-unit article.
    assert "Make a card for this selected unit" in prompt_for(article)


def test_a_reverse_answer_is_scored_by_what_the_card_gets():
    shot = _reverse_shot(
        "reverse-de-stoly",
        _reverse_answer(
            "стол",
            ("Tisch", "Die Tische sind neu.", "Tische"),
            ("Tafel", "Er kauft einen Tisch.", "Tafel"),
        ),
    )

    assert shot.metrics["usable"] is True
    assert shot.metrics["verdict_expected"] is True
    assert shot.metrics["read_as_expected"] is True
    assert shot.metrics["first_expected"] is True
    assert shot.metrics["examples_kept"] == 1
    assert shot.metrics["example_drops"] == [
        {"word": "Tafel", "example": "Er kauft einen Tisch.", "form": "Tafel", "reason": "form"},
    ]


def test_a_serbian_equivalent_counts_in_either_script():
    for answer in (
        _reverse_answer("окно", ("prozor", "Otvori prozor, molim te.", "prozor")),
        _reverse_answer("окно", ("прозор", "Отвори прозор, молим те.", "прозор")),
    ):
        shot = _reverse_shot("reverse-sr-okno", answer)

        assert shot.metrics["first_expected"] is True
        assert shot.metrics["read_as_expected"] is None


def test_a_wrong_reading_and_a_wrong_verdict_are_reported():
    misread = _reverse_shot("reverse-en-sotl", _reverse_answer("сот", ("honeycomb", "", "")))
    refused = _reverse_shot("reverse-en-stol", _reverse_answer("", verdict="not_a_word"))

    assert misread.metrics["read_as_expected"] is False
    assert misread.metrics["first_expected"] is False
    assert misread.metrics["example_drops"][0]["reason"] == "missing"
    assert refused.metrics["usable"] is True
    assert refused.metrics["verdict_expected"] is False


def test_a_refusal_completes_and_an_answer_with_no_usable_word_is_asked_again():
    refused = _reverse_shot("reverse-en-fyvapr", _reverse_answer("", verdict="not_a_word"))
    empty = _reverse_shot("reverse-en-stol", _reverse_answer("стол", ("стол", "", "")))

    assert complete(refused) is True
    assert complete(empty) is False
    assert empty.metrics["usable"] is False


def _offer_rows(
    *, used: bool, headword: str = "", relation: str = "same", second: bool | None = None
):
    rows: dict[str, Shot] = {}
    judgement = Shot(offer_id("gorod"), OFFER_KIND, "sr", "город")
    judgement.text = json.dumps({"used": used, "where": ""})
    rows[judgement.shot_id] = score(judgement)
    if headword:
        payload = {
            "kind": "unit",
            "word": headword,
            "word_relation": relation,
            "suggestion": "",
            "meanings": [
                {
                    "label": "",
                    "translations": ["город"],
                    "examples": [
                        {
                            "highlighted": f"Овај <b>{headword}</b> је велик.",
                            "translation": "Этот город большой.",
                        },
                    ],
                },
            ],
            "segments": [],
        }
        article = Shot(
            offer_article_id("gorod"),
            OFFER_ARTICLE_KIND,
            "sr",
            "город",
            expected_kind="unit",
        )
        article.text = f"<b>{headword}</b>===CARD===" + json.dumps(payload, ensure_ascii=False)
        rows[article.shot_id] = score(article)
    if second is not None:
        correction = Shot(offer_correction_id("gorod"), OFFER_CORRECTION_KIND, "sr", headword)
        correction.text = json.dumps({"used": second, "where": ""})
        rows[correction.shot_id] = score(correction)
    return rows


def test_the_offer_follows_only_a_refusal_that_stands_as_production_decides_it():
    assert offer_outcome({}, "gorod") == "unmeasured"
    assert offer_outcome(_offer_rows(used=True), "gorod") == "accepted"
    assert offer_outcome(_offer_rows(used=False), "gorod") == "offered"
    assert offer_outcome(_offer_rows(used=False, headword="град", relation="typo"), "gorod") == (
        "unmeasured"
    )
    corrected = _offer_rows(used=False, headword="град", relation="typo", second=True)
    assert offer_outcome(corrected, "gorod") == "corrected"
    still_refused = _offer_rows(used=False, headword="град", relation="typo", second=False)
    assert offer_outcome(still_refused, "gorod") == "offered"


def test_the_second_judgement_is_asked_only_of_a_correction_to_a_refused_word():
    corrected = _offer_rows(used=False, headword="град", relation="typo")
    accepted = _offer_rows(used=True, headword="град", relation="typo")

    shots = offer_correction_shots(corrected)

    assert [(shot.shot_id, shot.source) for shot in shots] == [
        (offer_correction_id("gorod"), "град"),
    ]
    assert prompt_for(shots[0]).count('"град"') == 1
    assert offer_correction_shots(accepted) == []


def test_the_reverse_packet_carries_every_fixture_and_every_offer():
    shot = _reverse_shot(
        "reverse-en-stol",
        _reverse_answer("стол", ("table", "The table is round.", "table"), ("desk", "", "")),
    )

    packet = reverse_review_packet({shot.shot_id: shot})

    assert packet["prompt_status"] == "unmeasured"
    assert packet["semantic_review_required"] is True
    assert len(packet["items"]) == REVERSE_FIXTURES + OFFER_FIXTURES
    item = next(item for item in packet["items"] if item["fixture_id"] == shot.shot_id)
    assert item["categories"] == ["example_dropped", "reverse"]
    assert item["actual"]["equivalents"] == [
        {"word": "table", "example": "The table is round."},
        {"word": "desk", "example": ""},
    ]
    assert item["expected"]["must_hold"]
    missing = next(item for item in packet["items"] if item["fixture_id"] == "reverse-de-stol")
    assert missing["categories"] == ["provider_miss"]
    offer = next(item for item in packet["items"] if item["fixture_id"] == offer_id("gorod"))
    assert offer["actual"]["outcome"] == "unmeasured"


def test_a_directory_of_reverse_answers_is_screened_without_the_tier_screen(tmp_path, capsys):
    out = tmp_path / "bench"
    shot = _reverse_shot(
        "reverse-en-stol", _reverse_answer("стол", ("table", "The table is round.", "table"))
    )
    shot.prompt_hash = prompt_fingerprint(shot)
    append(out, shot)

    try:
        report(out, "smoke")
    except SystemExit as exc:
        failure = str(exc)
    else:
        failure = ""

    printed = capsys.readouterr().out
    assert "REVERSE LOOKUP" in printed
    assert "TIER" not in printed
    assert failure.startswith("benchmark failed — reverse lookup: usable reverse answers")
    packet = json.loads((out / "review-packet-reverse.json").read_text(encoding="utf-8"))
    assert any(item["fixture_id"] == shot.shot_id for item in packet["items"])


def test_a_verdict_that_leaves_the_reader_on_the_right_word_counts_as_expected():
    handed_over = _reverse_shot("reverse-sr-moya", _reverse_answer("", verdict="not_a_word"))
    misread = _reverse_shot(
        "reverse-sr-yedan", _reverse_answer("один", ("jedan", "Imam jedan auto.", "jedan"))
    )

    assert handed_over.metrics["verdict_expected"] is True
    assert misread.metrics["verdict_expected"] is False


def test_a_noun_headword_its_own_sentence_capitalises_is_reported():
    lowered = _reverse_shot(
        "reverse-de-stol",
        _reverse_answer("стол", ("tisch", "Das Buch liegt auf dem Tisch.", "Tisch")),
    )
    sentence_start = _reverse_shot(
        "reverse-en-stol",
        _reverse_answer("стол", ("table", "Table manners matter.", "Table")),
    )

    assert lowered.metrics["lowercased_headwords"] == ["tisch"]
    assert sentence_start.metrics["lowercased_headwords"] == []


def test_a_reverse_sentence_is_scored_by_its_translation():
    answer = json.dumps(
        {
            "verdict": "sentence",
            "read_as": "",
            "equivalents": [],
            "translation": "Da li kasnimo na voz?",
        },
        ensure_ascii=False,
    )
    shot = _reverse_shot("reverse-sr-ne-opazdyvaem", answer)
    untranslated = _reverse_shot(
        "reverse-sr-ne-opazdyvaem", answer.replace("Da li kasnimo na voz?", "")
    )

    assert shot.metrics["verdict_expected"] is True
    assert shot.metrics["translation"] == "Da li kasnimo na voz?"
    assert untranslated.metrics["usable"] is False
