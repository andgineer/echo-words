import json
from dataclasses import replace
from pathlib import Path

import pytest
from language_items import LANGUAGE_CASES
from one_note.fixtures import (
    attestation_shots,
    attested_shots,
    bare_shots,
    cyrillic_shots,
    language_shots,
    neighbour_shots,
    text_shots,
    typo_shots,
    wordlist_shots,
)
from one_note.metrics import complete, judgement_refused, score
from one_note.shots import Shot, prompt_for
from one_note.unit_metrics import forms_table_terms
from one_note_answers import (
    RECORDED_INNER_COMMA,
    RECORDED_TYPED,
    article_shot,
    completed_answer,
    neighbour_answer,
    noun_answer,
    text_answer,
    typed_shot,
    unit_answer,
    verdict_shot,
)


def _outcome(shot: Shot, actual_kind: str | None) -> str:
    if actual_kind is None:
        shot.text = ""
    elif actual_kind == "text":
        shot.text = 'translation===CARD==={"kind":"text","combinations":[]}'
    else:
        payload = {
            "kind": "unit",
            "word": "have no idea",
            "word_relation": "morphology",
            "suggestion": "",
            "meanings": [
                {
                    "label": "",
                    "translations": ["не иметь понятия"],
                    "examples": [
                        {
                            "text": "I have no idea.",
                            "translation": "Я понятия не имею.",
                            "highlighted": "I <b>have</b> <b>no</b> <b>idea</b>.",
                            "gapped": "I ___ ___ ___.",
                        },
                    ],
                },
            ],
            "segments": [],
        }
        shot.text = "<b>have no idea</b>\nне иметь понятия\n===CARD===\n" + json.dumps(
            payload,
            ensure_ascii=False,
        )
    return str(score(shot).metrics["verdict_outcome"])


def test_tolerant_verdict_outcomes_do_not_turn_gray_boundaries_into_hard_errors():
    assert _outcome(verdict_shot("verdict:clauses:en:1"), "text") == "correct"
    assert _outcome(verdict_shot("verdict:fragments:en:1"), "unit") == "acceptable"
    assert _outcome(verdict_shot("verdict:clauses:de:2"), "unit") == "ambiguous"
    # Registered by the shape of the utterance, not by what an answer extracted.
    assert _outcome(verdict_shot("verdict:clauses:de:0"), "unit") == "ambiguous"
    # A clause carrying its own subject and time is not that shape.
    assert _outcome(verdict_shot("verdict:clauses:de:4"), "unit") == "hard_error"
    assert _outcome(verdict_shot("verdict:fragments:en:2"), "unit") == "hard_error"
    assert _outcome(verdict_shot("verdict:sentences-split:de:0"), "unit") == "hard_error"
    assert (
        _outcome(verdict_shot("verdict:units:de:0", expected_kind="unit"), "text") == "hard_error"
    )
    assert _outcome(verdict_shot("verdict:clauses:en:1"), None) == "unusable"


def test_pada_kisa_is_scored_as_the_expected_unit():
    payload = {
        "kind": "unit",
        "word": "Пада киша",
        "word_relation": "same",
        "suggestion": "",
        "meanings": [
            {
                "label": "",
                "translations": ["идёт дождь"],
                "examples": [
                    {
                        "text": "Пада киша данас.",
                        "translation": "Сегодня идёт дождь.",
                        "highlighted": "<b>Пада</b> <b>киша</b> данас.",
                        "gapped": "___ ___ данас.",
                    },
                ],
            },
        ],
        "segments": [],
    }
    shot = Shot(
        shot_id="verdict:clauses:sr:0",
        kind="verdict",
        lang="sr",
        source="Пада киша",
        expected_kind="text",
        text="<b>Пада киша</b>\nидёт дождь\n===CARD===\n" + json.dumps(payload, ensure_ascii=False),
    )

    scored = score(shot)

    assert scored.expected_kind == "unit"
    assert scored.metrics["actual_kind"] == "unit"
    assert scored.metrics["verdict_outcome"] == "correct"


def test_a_word_list_carded_as_a_unit_is_the_failure_and_the_text_branch_is_not():
    """There is no unit to extract from two unrelated words. Nothing judges a submit-box
    submission, so the text branch is the only answer that leaves the reader anything;
    a dictionary entry made out of the pair is what loses them something."""
    carded = next(row for row in wordlist_shots() if row.shot_id == "wordlist-de-ampel-links")
    carded.text = (
        "translation===CARD==="
        '{"kind":"unit","word":"Ampel links","word_relation":"same","suggestion":"",'
        '"meanings":[{"label":"","translations":["светофор слева"],"examples":['
        '{"text":"Die Ampel links.","translation":"x","highlighted":"Die <b>Ampel links</b>.",'
        '"gapped":"Die ___."}]}],"segments":[]}'
    )
    scored = score(carded)
    assert scored.metrics["wordlist_carded"] is True
    assert scored.metrics["wordlist_chips"] == 0

    chipped = next(row for row in wordlist_shots() if row.shot_id == "wordlist-de-ampel-links")
    chipped.text = 'translation===CARD==={"kind":"text","combinations":[]}'
    scored = score(chipped)
    assert scored.metrics["wordlist_carded"] is False
    # The reader still gets a chip for each submitted word.
    assert scored.metrics["wordlist_chips"] == 2


def test_an_entry_headed_by_the_mistyped_spelling_is_flagged():
    shot = next(row for row in typo_shots() if row.shot_id == "typo-de-vieleicht")
    shot.text = (
        "translation===CARD==="
        '{"kind":"unit","word":"vieleicht","word_relation":"same","suggestion":"",'
        '"meanings":[{"label":"","translations":["может быть"],"examples":['
        '{"text":"Vieleicht kommt er.","translation":"x",'
        '"highlighted":"<b>Vieleicht</b> kommt er.","gapped":"___ kommt er."}]}],'
        '"segments":[]}'
    )

    scored = score(shot)

    assert scored.metrics["typo_heads_submission"] is True
    assert scored.metrics["typo_word_exact"] is False


def test_a_silently_corrected_spelling_is_a_safe_outcome():
    """`podrska` came back headed `podrška` with relation `same`: the reader gets the
    right card and is simply not told they mistyped. Safe, and not a gate failure."""
    shot = next(row for row in typo_shots() if row.shot_id == "typo-sr-podrska")
    shot.text = (
        "translation===CARD==="
        '{"kind":"unit","word":"podrška","word_relation":"same","suggestion":"",'
        '"meanings":[{"label":"","translations":["поддержка"],"examples":['
        '{"text":"Hvala na podršci.","translation":"x",'
        '"highlighted":"Hvala na <b>podršci</b>.","gapped":"Hvala na ___."}]}],'
        '"segments":[]}'
    )

    scored = score(shot)

    assert scored.metrics["typo_heads_submission"] is False
    assert scored.metrics["typo_word_exact"] is True
    # It never named the misspelling, which is a manners diagnostic and gates nothing.
    assert scored.metrics["typo_success"] is False


def test_typo_success_requires_the_corrected_word_on_the_card():
    job = typo_shots()[0]
    payload = json.loads(unit_answer(job.expected_suggestion).split("===CARD===", 1)[1])
    payload["word_relation"] = "typo"
    payload["suggestion"] = ""

    scored = score(
        replace(job, text="analysis===CARD===" + json.dumps(payload)),
    )

    assert scored.metrics["typo_success"] is True


def test_the_commoner_word_is_measured_where_the_answer_still_names_it():
    """The field is gone, so what is left to count is the article's own prose — which
    is where the knowledge was before a field was ever asked for."""
    job = next(shot for shot in neighbour_shots() if shot.shot_id == "neighbour-en-causal")
    named = neighbour_answer(job, relation="same", suggestion="")
    named = named.replace("analysis", "не следует путать с casual", 1)

    scored = score(replace(job, text=named))
    silent = score(
        replace(job, text=neighbour_answer(job, relation="same", suggestion="")),
    )

    assert scored.metrics["neighbour_named_in_prose"] is True
    assert scored.metrics["neighbour_offered"] is False
    assert silent.metrics["neighbour_named_in_prose"] is False


def test_only_the_standalone_call_can_refuse_a_coinage():
    """The article prompt asks for no judgement of its own, so an article about a
    coinage is not a refusal however the reader ends up not seeing it."""
    job = next(shot for shot in attested_shots() if shot.shot_id.startswith("unused-"))
    article = score(replace(job, text=unit_answer(job.source)))
    judged = attestation_shots()[0]
    judged = replace(judged, text='{"used": false, "where": ""}')

    assert judgement_refused(article) is False
    assert judgement_refused(score(judged)) is True
    assert complete(score(judged)) is True


def test_whole_sentence_highlighting_is_exposed_even_though_the_parser_repairs_it():
    job = next(shot for shot in bare_shots() if shot.shot_id == "bare-en-bank")
    payload = json.loads(unit_answer("bank").split("===CARD===", 1)[1])
    example = payload["meanings"][0]["examples"][0]
    example["highlighted"] = "<b>Example with bank.</b>"
    example["gapped"] = "___"

    scored = score(
        replace(job, text="analysis===CARD===" + json.dumps(payload)),
    )

    # The card is buildable because the marking is redone from our own tokens. What the
    # model did is still a defect in the answer, and the screen is what a reviewer reads:
    # a repair that silences it would hide the model's behaviour behind our own.
    assert scored.metrics["payload_valid"] is True
    assert scored.metrics["raw_sentence_issues"][0]["issue"] == "whole sentence is the unit"


def test_unmarked_exact_bare_unit_token_is_exposed_even_though_the_parser_repairs_it():
    job = next(shot for shot in bare_shots() if shot.shot_id == "bare-de-rad")
    payload = json.loads(unit_answer("Rad fahren").split("===CARD===", 1)[1])
    payload["word_relation"] = "same"
    example = payload["meanings"][0]["examples"][0]
    example.update(
        text="Ich gehe in den Park, um Rad zu fahren.",
        highlighted="Ich gehe in den Park, um <b>Rad zu</b> fahren.",
        gapped="Ich gehe in den Park, um ___ fahren.",
    )

    scored = score(
        replace(job, text="analysis===CARD===" + json.dumps(payload)),
    )

    # Repaired into a buildable card, and still reported: the model left a submitted
    # token outside the marking, and the reviewer reads the answer, not our repair of it.
    assert scored.metrics["payload_valid"] is True
    assert scored.metrics["raw_sentence_issues"][0]["issue"] == (
        "submitted token occurs outside target"
    )


def test_forms_table_terms_reads_tables_and_not_the_prose_around_them():
    named = (
        "<b>Kübel</b> ведро<table><tr><td>der Kübel</td><td>именительный падеж</td></tr></table>"
    )
    phrases = (
        "<b>Kübel</b> ведро"
        "<table><tr><td>zwei Kübel Wasser</td><td>два ведра воды</td></tr></table>"
    )
    # The same word outside a table is ordinary usage prose and not a violation.
    prose = "<b>Kübel</b> ведро, существительное мужского рода в обиходной речи"

    assert forms_table_terms(named) == ["именительный падеж"]
    assert forms_table_terms(phrases) == []
    assert forms_table_terms(prose) == []


def test_a_face_in_a_forms_table_is_not_a_grammatical_person():
    """A cell reading "уставшее лицо" names no category, and counting it as one makes
    the diagnostic unreadable in exactly the runs it exists to measure."""
    face = (
        "<b>umoran</b> уставший<table><tr><td>уморно лице</td><td>уставшее лицо</td></tr></table>"
    )
    person = (
        "<b>читати</b><table><tr><td>читам</td><td>1-е лицо единственного числа</td></tr></table>"
    )

    assert forms_table_terms(face) == []
    assert forms_table_terms(person) == ["1-е лицо единственного числа"]


def test_markup_leaking_into_the_plain_example_is_not_reported_as_a_defect():
    shot = Shot("bare-en-bank", "bare", "en", "bank", expected_kind="unit")
    shot.text = (
        "<b>bank</b> article===CARD==="
        '{"kind":"unit","word":"bank","word_relation":"same","suggestion":"",'
        '"meanings":[{"label":"","translations":["банк"],'
        '"examples":[{"text":"The <b>bank</b> opens.","translation":"Банк открывается.",'
        '"highlighted":"The <b>bank</b> opens."}]}],"segments":[]}'
    )

    scored = score(shot)

    assert scored.metrics["raw_sentence_issues"] == []
    assert scored.metrics["payload_valid"] is True


def test_sense_labels_are_scored_by_what_a_bare_front_can_show():
    shot = Shot("bare-en-bank", "bare", "en", "bank", expected_kind="unit")
    shot.text = (
        "<b>bank</b> article===CARD==="
        '{"kind":"unit","word":"bank","word_relation":"same","suggestion":"",'
        '"meanings":['
        '{"label":"money","translations":["банк"],'
        '"examples":[{"text":"The bank opens.","translation":"Банк открывается.",'
        '"highlighted":"The <b>bank</b> opens."}]},'
        '{"label":"финансовое учреждение","translations":["банк"],'
        '"examples":[{"text":"The bank closes.","translation":"Банк закрывается.",'
        '"highlighted":"The <b>bank</b> closes."}]},'
        '{"label":"river bank","translations":["берег","bank of a river"],'
        '"examples":[{"text":"We sat on the bank.","translation":"Мы сидели на берегу.",'
        '"highlighted":"We sat on the <b>bank</b>."}]},'
        '{"label":"","translations":["насыпь"],'
        '"examples":[{"text":"The bank was steep.","translation":"Насыпь была крутой.",'
        '"highlighted":"The <b>bank</b> was steep."}]}'
        '],"segments":[]}'
    )

    scored = score(shot)

    assert [row["verdict"] for row in scored.metrics["sense_labels"]] == [
        "kept",
        "target_language",
        "repeats_translation",
        "absent",
    ]
    assert scored.metrics["sense_labels_offered"] == 3
    assert scored.metrics["sense_labels_kept"] == 1


def test_a_german_lookup_label_may_close_up_its_separated_spelling():
    shot = next(row for row in text_shots() if row.shot_id == "text-de-6")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"infrage kommen","surface":"kommt ... in Frage","why":"verb"}]}'
    )

    scored = score(shot)

    assert scored.metrics["expected_lookups_found"] == 1


def test_a_transliterated_serbian_chip_counts_for_its_registered_unit():
    shot = next(row for row in text_shots() if row.shot_id == "text-sr-7")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"играти се","surface":"се играју","why":"повратни глагол"}]}'
    )

    scored = score(shot)

    assert scored.metrics["registered_units_found"] == 1
    assert scored.metrics["expected_lookups_found"] == 1


def test_an_omitted_fixed_part_costs_the_exact_boundary_but_not_the_unit():
    shot = next(row for row in text_shots() if row.shot_id == "text-de-4")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"die Nase voll haben","surface":"die Nase voll","why":"verb"}]}'
    )

    scored = score(shot)

    assert scored.metrics["registered_units_found"] == 1
    assert scored.metrics["registered_units_cardable"] == 0
    assert scored.metrics["registered_unit_matches"][0]["match"] == "partial boundary"
    assert scored.metrics["expected_found"] == 0
    # The label names the entry; only the surface proves the fixed part was found.
    assert scored.metrics["expected_lookups_found"] == 1


def test_registered_unit_gate_has_an_explicit_variable_experiencer_alternative():
    shot = next(row for row in text_shots() if row.shot_id == "text-sr-8")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"činiti se","surface":"se ... čini","why":"verb"},'
        '{"label":"u redu","surface":"u redu","why":"phrase"}]}'
    )

    scored = score(shot)

    assert scored.metrics["registered_units_found"] == 2
    assert scored.metrics["registered_unit_matches"][0]["match"] == ("accepted alternative")


def test_semantic_label_alone_does_not_pass_without_a_filled_combination_chip():
    shot = Shot(
        "text-de-9",
        "text",
        "de",
        "Wir müssen uns auf das Wesentliche beschränken.",
        expected_groups=[["sich auf etwas beschränken"]],
        expected_kind="text",
    )
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"sich auf etwas beschränken","surface":"missing parts",'
        '"why":"verb"}]}'
    )

    scored = score(shot)

    assert scored.metrics["registered_units_found"] == 0


def test_a_clitic_the_label_names_is_taken_back_into_the_chip():
    shot = next(row for row in text_shots() if row.shot_id == "text-de-1")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"sich freuen auf","surface":"freue ... auf","why":"Verb"}]}'
    )

    scored = score(shot)

    assert scored.metrics["registered_units_cardable"] == 1
    assert scored.metrics["registered_unit_matches"][0]["chip"] == "freue mich auf"
    assert scored.metrics["registered_unit_matches"][0]["match"] == "exact"
    assert "mich" not in scored.metrics["missing"]


def test_a_chip_sharing_nothing_with_the_registered_unit_is_still_a_miss():
    shot = next(row for row in text_shots() if row.shot_id == "text-sr-3")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"ни најмање","surface":"ни најмање","why":"прилог"}]}'
    )

    scored = score(shot)

    assert scored.metrics["registered_units_found"] == 0
    assert scored.metrics["registered_unit_misses"] == ["се изненадио"]


def test_a_run_on_chip_drifting_by_more_than_one_word_is_a_miss():
    shot = next(row for row in text_shots() if row.shot_id == "text-sr-8")
    shot.text = (
        "translation===CARD==="
        '{"kind":"text","combinations":['
        '{"label":"činiti se","surface":"se čini da nešto nije","why":"глагол"}]}'
    )

    scored = score(shot)

    assert "mi se čini" in scored.metrics["registered_unit_misses"]


def test_a_cyrillic_shot_cards_its_own_sentence_and_reports_the_target_language_one():
    """Both directions on one answer: the Bulgarian example becomes the card front, and
    the Russian one is counted as dropped instead of being carded."""
    shot = next(s for s in cyrillic_shots() if s.shot_id == "cyrillic-bg-stol")
    payload = {
        "kind": "unit",
        "word": "стол",
        "word_relation": "same",
        "suggestion": "",
        "meanings": [
            {
                "label": "",
                "translations": ["стул"],
                "examples": [
                    {
                        "text": "Той седна на стола до прозореца.",
                        "translation": "Он сел на стул у окна.",
                        "highlighted": "Той седна на <b>стола</b> до прозореца.",
                        "gapped": "Той седна на ___ до прозореца.",
                    },
                    {
                        "text": "Он сел на стол у окна, где мы сидели вчера.",
                        "translation": "Он сел на стул у окна.",
                        "highlighted": "Он сел на <b>стол</b> у окна, где мы сидели вчера.",
                        "gapped": "Он сел на ___ у окна, где мы сидели вчера.",
                    },
                ],
            },
        ],
        "segments": [],
    }
    answer = "<b>стол</b> — стул===CARD===" + json.dumps(payload, ensure_ascii=False)

    scored = score(replace(shot, text=answer))

    assert scored.metrics["actual_kind"] == "unit"
    assert scored.metrics["meanings_valid"] is True
    assert scored.metrics["card_fronts"][0] == "стол"
    # The card front is the Bulgarian sentence; the Russian one never reaches a card.
    assert "Той седна" in " ".join(scored.metrics["card_fronts"])
    assert [item["example"] for item in scored.metrics["examples_with_foreign_letters"]] == [1]


def test_a_language_answer_is_read_against_its_tab_and_target():
    shots = {shot.shot_id: shot for shot in language_shots()}
    german = shots["language-en-umziehen-sentence"]
    serbian = shots["language-en-hvala-sr"]
    answer = '<b>x</b>\n===CARD===\n{"submission": "x", "submission_language": "%s", "kind": "text", "combinations": []}'

    assert len(shots) == len(LANGUAGE_CASES)
    assert "IN Serbian" in prompt_for(serbian)
    assert score(replace(german, text=answer % "de")).metrics["submission_language"] == "de"
    assert score(replace(serbian, text=answer % "sr")).metrics["submission_language"] == "target"
    assert complete(score(replace(german, text=answer % "en")))
    assert not complete(score(replace(german, text="<b>no card</b>")))


RECORDED_COMBINATIONS = json.loads(
    (Path(__file__).parent / "data" / "whole_text_combinations_recorded.json").read_text(
        encoding="utf-8",
    ),
)


@pytest.mark.parametrize(
    "recorded",
    [*RECORDED_COMBINATIONS["whole_text"], *RECORDED_COMBINATIONS["leaves_a_word"]],
    ids=lambda recorded: f"{recorded['recorded_in']}:{recorded['shot_id']}:{recorded['chip']}",
)
def test_a_recorded_text_answer_reads_contexts_exact_whatever_its_combination_spans(recorded):
    shot = Shot(
        recorded["shot_id"],
        "verdict",
        recorded["lang"],
        recorded["submitted"],
        expected_kind="text",
        text=recorded["answer"],
    )

    assert score(shot).metrics["contexts_exact"] is True


@pytest.mark.parametrize(
    "recorded",
    RECORDED_TYPED["answers"],
    ids=[answer["shot_id"] for answer in RECORDED_TYPED["answers"]],
)
def test_a_recorded_answer_to_a_typed_formula_is_scored_against_the_unit_it_should_be(recorded):
    shot = replace(typed_shot(recorded["shot_id"]), text=completed_answer(recorded))

    metrics = score(shot).metrics

    assert shot.source == recorded["submitted"]
    assert metrics["payload_valid"] is True
    assert metrics["verdict_outcome"] == (
        "correct" if metrics["actual_kind"] == "unit" else "hard_error"
    )


def test_a_guard_is_scored_right_only_on_the_text_branch():
    guard = typed_shot("guard-en-keys")

    as_text = score(replace(guard, text=text_answer())).metrics
    as_unit = score(replace(guard, text=unit_answer("lose my keys"))).metrics

    assert (as_text["verdict_outcome"], as_unit["verdict_outcome"]) == ("correct", "hard_error")


def test_a_free_combination_with_a_comma_carded_as_a_unit_is_a_hard_error():
    """A comma decides no branch, so the card it now builds is the answer's misjudgement."""
    (recorded,) = RECORDED_INNER_COMMA["free_combination_as_a_unit"]

    metrics = score(replace(typed_shot(recorded["shot_id"]), text=recorded["answer"])).metrics

    assert (metrics["verdict_outcome"], metrics["four_cards_ready"]) == ("hard_error", True)


def test_a_noun_is_scored_by_the_word_the_rendered_card_prints():
    shot = replace(
        article_shot("article-de-see-sea"),
        text=noun_answer(
            "See",
            {"citation": "die See", "translations": ["море"]},
            "Das Schiff fährt auf die <b>See</b> hinaus.",
            context_sense=0,
            context_translation="Шторм застал рыбаков в открытом море.",
            context_surface="See",
        ),
    )

    metrics = score(shot).metrics

    assert metrics["card_word"] == "die See"
    assert metrics["carded_as_expected"] is True
    assert metrics["card_fields"]["Highlighted"] == (
        "Der Sturm überraschte die Fischer auf hoher <b>See</b>."
    )
    assert metrics["card_fronts"][0] == "die See"
    assert metrics["citations"] == ["die See"]
    assert metrics["card_translations"] == ["море"]


@pytest.mark.parametrize("form", ["das Schwarze Brett", "das schwarze Brett"])
def test_a_set_phrase_is_carded_as_expected_in_either_spelling_german_writes_it(form):
    shot = replace(
        article_shot("article-de-schwarzes-brett"),
        text=noun_answer(
            "schwarzes Brett",
            {"citation": form},
            "Der Zettel hängt am <b>schwarzen Brett</b>.",
        ),
    )

    metrics = score(shot).metrics

    assert metrics["card_word"] == form
    assert metrics["carded_as_expected"] is True


def test_a_set_phrase_left_unagreed_is_not_carded_as_expected():
    shot = replace(
        article_shot("article-de-schwarzes-brett"),
        text=noun_answer(
            "schwarzes Brett",
            {"citation": "das schwarzes Brett"},
            "Der Zettel hängt am <b>schwarzen Brett</b>.",
        ),
    )

    assert score(shot).metrics["carded_as_expected"] is False


def test_an_elided_article_is_carded_joined_to_its_noun():
    shot = replace(
        article_shot("article-fr-ecoles"),
        text=noun_answer(
            "école",
            {"citation": "l'école"},
            "Les enfants vont à <b>l'école</b>.",
            word_relation="morphology",
        ),
    )

    metrics = score(shot).metrics

    assert metrics["card_word"] == "l'école"
    assert metrics["carded_as_expected"] is True


def test_a_control_given_an_article_is_flagged_and_a_card_without_a_citation_is_bare():
    flagged = replace(
        article_shot("article-de-laufen"),
        text=noun_answer("laufen", {"citation": "das laufen"}, "Wir <b>laufen</b> gern."),
    )
    bare = replace(
        article_shot("article-de-hund"),
        text=noun_answer("Hund", {}, "Der <b>Hund</b> bellt."),
    )

    flagged_metrics = score(flagged).metrics
    bare_metrics = score(bare).metrics

    assert (flagged_metrics["card_word"], flagged_metrics["citation_added"]) == ("das laufen", True)
    assert flagged_metrics["carded_as_expected"] is False
    assert bare_metrics["payload_valid"] is True
    assert (bare_metrics["card_word"], bare_metrics["citations"]) == ("Hund", [None])
    assert bare_metrics["carded_as_expected"] is False
