import json
from dataclasses import replace
from pathlib import Path

from one_note.derived_shots import follow_up_next_turns
from one_note.fixtures import (
    deep_translation_shots,
    follow_up_first_turns,
    typed_verdict_shots,
    whole_text_chip_shots,
)
from one_note.follow_up_cases import FOLLOW_UP_CASES, sentence_entries
from one_note.languages import LANGUAGES
from one_note.metrics import score
from one_note.recordings import _deep_translation_profile, append, read_follow_up
from one_note.reports import report
from one_note.running import click_jobs
from one_note.shots import Shot, prompt_fingerprint, prompt_for
from one_note.typed_cases import TYPED_IDS, WHOLE_TEXT_CHIP_IDS
from one_note_answers import (
    HAPPY_BIRTHDAY,
    RECORDED_INNER_COMMA,
    RECORDED_TYPED,
    article_shot,
    completed_answer,
    noun_answer,
    text_answer,
    typed_shot,
    unit_answer,
)

from echo_words.prompt import build_attestation_prompt


def _recorded_whole_text_answer() -> str:
    recorded = json.loads(
        (Path(__file__).parent / "data" / "bis_gleich_recorded.json").read_text(encoding="utf-8"),
    )
    return f"<b>bis gleich</b>\n===CARD===\n{recorded['answers'][0]['payload']}"


def _record(out: Path, *shots: Shot) -> None:
    for shot in shots:
        shot.prompt_hash = prompt_fingerprint(shot)
        shot.answered_by = "pool-model"
        append(out, score(shot))


def test_a_directory_of_whole_text_chips_is_screened_without_the_tier_screen(tmp_path, capsys):
    out = tmp_path / "bench"
    chip = next(
        shot for shot in whole_text_chip_shots() if shot.shot_id == "whole-chip-de-bis-gleich"
    )
    chip.text = _recorded_whole_text_answer()
    silent = next(
        shot for shot in whole_text_chip_shots() if shot.shot_id == "whole-chip-en-good-night"
    )
    silent.error = "TimeoutError: no provider answered"
    _record(out, chip, silent)

    report(out, "smoke")

    printed = capsys.readouterr().out
    assert "WHOLE-TEXT CHIPS" in printed
    assert "TIER" not in printed
    assert "TYPED VERDICTS" not in printed
    assert "pool-model 1" in printed
    assert "recorded fixtures             2/2" in printed
    unasked = len(WHOLE_TEXT_CHIP_IDS) - 2
    assert f"fixtures never asked here     {unasked} of {unasked + 2}" in printed
    assert "whole-chip-sr-laku-noc" not in printed
    packet = json.loads((out / "review-packet-whole-text.json").read_text(encoding="utf-8"))
    items = {item["fixture_id"]: item for item in packet["items"]}
    # A chip this directory never asked is not measured here, so it is not listed.
    assert set(items) == {"whole-chip-de-bis-gleich", "whole-chip-en-good-night"}
    assert packet["prompt_status"] == "pending_semantic_review"
    carded = items["whole-chip-de-bis-gleich"]
    assert carded["expected"]["carried_context"] == "Bis gleich!"
    assert carded["actual"]["carded"] is True
    assert carded["input"]["context"] == ""
    assert items["whole-chip-en-good-night"]["categories"] == ["provider_miss", "whole_text_chip"]


def test_a_whole_text_chip_s_judgement_is_asked_by_id_and_screened_beside_its_card(
    tmp_path,
    capsys,
):
    out = tmp_path / "bench"
    recorded = next(
        answer
        for answer in RECORDED_INNER_COMMA["carded_with_their_comma"]
        if answer["shot_id"] == "whole-chip-en-no-thanks"
    )
    (judgement,) = [
        answer
        for answer in RECORDED_INNER_COMMA["chip_judgements"]
        if answer["shot_id"] == "attestation-whole-chip-en-no-thanks"
    ]
    (chip, judge) = click_jobs(
        {},
        ["whole-chip-en-no-thanks", "attestation-whole-chip-en-no-thanks"],
    )
    assert prompt_for(judge) == build_attestation_prompt(LANGUAGES["en"], "no, thanks")
    _record(out, replace(chip, text=recorded["answer"]), replace(judge, text=judgement["answer"]))

    report(out, "smoke")

    printed = capsys.readouterr().out
    assert "TIER" not in printed
    assert "judged used                   1/1" in printed
    assert "headword 'no, thanks'" in printed
    packet = json.loads((out / "review-packet-whole-text.json").read_text(encoding="utf-8"))
    (item,) = packet["items"]
    assert item["actual"]["carded"] is True
    assert item["actual"]["judgement"]["used"] is True
    assert item["actual"]["judgement"]["answer"] == judgement["answer"]


def test_a_directory_of_typed_verdicts_is_screened_against_each_class_s_branch(tmp_path, capsys):
    out = tmp_path / "bench"
    recorded = {answer["shot_id"]: completed_answer(answer) for answer in RECORDED_TYPED["answers"]}
    as_text = replace(typed_shot("formula-de-bis-gleich"), text=recorded["formula-de-bis-gleich"])
    as_unit = replace(typed_shot("formula-de-gute-nacht"), text=recorded["formula-de-gute-nacht"])
    guard = replace(typed_shot("guard-en-keys"), text=text_answer())
    # A unit answer whose only example is the formula alone, so no card front has a word
    # beside its blank.
    unusable = replace(
        typed_shot("formula-de-glueckwunsch"),
        text=completed_answer(RECORDED_TYPED["unusable"][0]),
    )
    kept = replace(typed_shot("kept-en-happy-birthday"), text=HAPPY_BIRTHDAY["answer"])
    _record(out, as_text, as_unit, guard, unusable, kept)

    report(out, "smoke")

    printed = capsys.readouterr().out
    assert "TYPED VERDICTS" in printed
    assert "TIER" not in printed
    assert "WHOLE-TEXT CHIPS" not in printed
    assert "pool-model 5" in printed
    assert "conventional formula with its punctuation → unit" in printed
    assert "1/3  (1 unusable)" in printed
    # Only the classes and fixtures this directory asked are screened.
    assert "fixed expression with a copied comma or full stop" not in printed
    assert "Laku noć!" not in printed
    assert "formula whose closing mark is part of it → unit" in printed
    assert "WRONG Bis gleich!" in printed
    assert "UNUSABLE Herzlichen Glückwunsch!" in printed
    assert "payload kind 'unit', headword 'Herzlichen Glückwunsch'" in printed
    assert "ok    Gute Nacht!" in printed
    assert "headword 'Gute Nacht' (mark dropped), carded True" in printed
    assert "headword 'Happy birthday!' (mark kept), carded True" in printed
    assert "ok    I lost my keys again!" in printed
    assert "the chunk's own mark kept                    1/1 headwords, 1 fixtures" in printed
    assert "a copied mark dropped                        0/0 headwords, 0 fixtures" in printed
    assert "quotation marks kept in a headword           0" in printed
    packet = json.loads((out / "review-packet-typed.json").read_text(encoding="utf-8"))
    items = {item["fixture_id"]: item for item in packet["items"]}
    assert set(items) == {shot.shot_id for shot in (as_text, as_unit, guard, unusable, kept)}
    assert packet["prompt_status"] == "pending_semantic_review"
    wrong = items["formula-de-bis-gleich"]
    assert wrong["categories"] == ["typed_verdict", "wrong_branch"]
    assert wrong["expected"]["kind"] == "unit"
    assert wrong["actual"]["kind"] == "text"
    assert wrong["actual"]["chips"] == [
        {"chip": "bis gleich", "bare": True},
        {"chip": "Bis", "bare": False},
        {"chip": "gleich", "bare": False},
    ]
    assert items["formula-de-gute-nacht"]["categories"] == ["typed_verdict"]
    assert items["formula-de-gute-nacht"]["actual"]["carded"] is True
    assert items["guard-en-keys"]["expected"]["kind"] == "text"
    assert items["guard-en-keys"]["categories"] == ["typed_verdict"]
    assert items["formula-de-glueckwunsch"]["categories"] == ["typed_verdict", "unusable"]
    assert items["formula-de-glueckwunsch"]["actual"]["payload_kind"] == "unit"
    assert items["kept-en-happy-birthday"]["expected"]["headword_mark"] == "kept"
    assert items["kept-en-happy-birthday"]["actual"]["headword_mark"] == "kept"
    assert items["formula-de-gute-nacht"]["expected"]["headword_mark"] == "either"
    assert items["formula-de-gute-nacht"]["actual"]["headword_mark"] == "dropped"
    assert "headword_mark" not in items["guard-en-keys"]["expected"]


def test_a_directory_of_inner_commas_is_screened_for_the_comma_each_headword_kept(
    tmp_path,
    capsys,
):
    out = tmp_path / "bench"
    recorded = {
        answer["shot_id"]: answer["answer"]
        for answer in RECORDED_INNER_COMMA["carded_with_their_comma"]
    }
    kept = replace(typed_shot("inner-en-no-thanks"), text=recorded["inner-en-no-thanks"])
    dropped = replace(typed_shot("inner-de-danke-gleichfalls"), text=unit_answer("gleichfalls"))
    _record(out, kept, dropped)

    report(out, "smoke")

    printed = capsys.readouterr().out
    assert "formula whose own wording has a comma between its words → unit 2/2" in printed
    assert "a comma between its words kept               1/2 headwords, 2 fixtures" in printed
    packet = json.loads((out / "review-packet-typed.json").read_text(encoding="utf-8"))
    items = {item["fixture_id"]: item for item in packet["items"]}
    assert set(items) == {"inner-en-no-thanks", "inner-de-danke-gleichfalls"}
    assert items["inner-en-no-thanks"]["expected"]["headword_comma"] == "kept"
    assert items["inner-en-no-thanks"]["actual"]["headword_comma"] == "kept"
    assert items["inner-de-danke-gleichfalls"]["actual"]["headword_comma"] == "dropped"


def test_a_typed_run_that_stopped_early_counts_the_fixtures_it_never_asked(tmp_path, capsys):
    out = tmp_path / "bench"
    asked = [shot for shot in typed_verdict_shots() if shot.shot_id.startswith("inner-")][:3]
    for shot in asked:
        shot.text = unit_answer(shot.source)
    _record(out, *asked)

    report(out, "smoke")

    printed = capsys.readouterr().out
    assert "recorded fixtures             3/3" in printed
    total = len(TYPED_IDS)
    assert f"fixtures never asked here     {total - 3} of {total}" in printed


def test_the_first_typed_formulas_recorded_without_a_branch_stay_outside_the_tier_screen(
    tmp_path,
    capsys,
):
    out = tmp_path / "bench"
    first = replace(
        typed_shot("formula-de-bis-gleich"),
        expected_kind=None,
        text=RECORDED_TYPED["answers"][0]["answer"],
    )
    _record(out, first)

    report(out, "smoke")

    printed = capsys.readouterr().out
    assert "TYPED VERDICTS" in printed
    assert "TIER" not in printed
    assert "recorded fixtures             0/1" in printed


def test_the_follow_up_packet_keeps_both_turns_and_what_a_good_reply_must_do(tmp_path, capsys):
    out = tmp_path / "bench"
    first_turns = follow_up_first_turns()
    for shot in first_turns:
        shot.text = f"Ответ на «{shot.source}»."
        shot.answered_by = "pool-model"
    _record(out, *first_turns)
    (second,) = follow_up_next_turns(read_follow_up(out))
    second.text = "Није — отрицание."
    _record(out, second)

    report(out, "smoke")

    printed = capsys.readouterr().out
    assert "FOLLOW-UP QUESTIONS" in printed
    assert "TIER" not in printed
    packet = json.loads((out / "review-packet-follow-up.json").read_text(encoding="utf-8"))
    assert packet["prompt_status"] == "pending_semantic_review"
    assert len(packet["items"]) == len(FOLLOW_UP_CASES)
    item = next(item for item in packet["items"] if item["fixture_id"] == second.shot_id)
    assert item["input"]["earlier_turns"] == second.exchanges
    assert item["actual"]["reply"] == "Није — отрицание."
    assert item["expected"]["good_answer"]
    assert "Your answer 1: Ответ на" in item["material"]["prompt"]


def test_a_directory_of_citation_forms_is_screened_on_its_own(tmp_path, capsys):
    out = tmp_path / "bench"
    hund = replace(
        article_shot("article-de-hund"),
        text=noun_answer("Hund", {"citation": "der Hund"}, "Der <b>Hund</b> bellt."),
    )
    house = replace(
        article_shot("article-en-house"),
        text=noun_answer("house", {"citation": "house"}, "The <b>house</b> is big."),
    )
    silent = replace(article_shot("article-de-katze"), error="TimeoutError: no provider answered")
    _record(out, hund, house, silent)

    report(out, "smoke")

    printed = capsys.readouterr().out
    assert "CITATION FORMS" in printed
    assert "TIER" not in printed
    assert "nouns carded in the expected citation        1/2 (50%)" in printed
    assert "controls carded as typed                     1/1 (100%)" in printed
    assert "anything added to a control's headword       0" in printed
    assert "ok    article-de-hund" in printed
    packet = json.loads((out / "review-packet-articles.json").read_text(encoding="utf-8"))
    items = {item["fixture_id"]: item for item in packet["items"]}
    assert set(items) == {"article-de-hund", "article-en-house", "article-de-katze"}
    assert items["article-de-hund"]["actual"]["card_word"] == "der Hund"
    assert items["article-de-hund"]["actual"]["headword"] == "Hund"
    assert items["article-de-hund"]["actual"]["card_translations"] == ["перевод"]
    assert items["article-de-hund"]["expected"]["card_word"] == "der Hund"
    assert items["article-de-katze"]["categories"] == ["noun_article", "provider_miss"]


def test_sentence_deep_translation_report_screens_the_recorded_article(tmp_path, capsys):
    out = tmp_path / "bench"
    [shot] = [shot for shot in deep_translation_shots() if shot.lang == "de"]
    entry = sentence_entries()["de-deep"]
    shot.text = entry["detail"]
    profile = _deep_translation_profile(out, [], create=True)
    shot.prompt_hash = prompt_fingerprint(shot)
    shot.answered_by = profile["alias"]
    append(out, score(shot))

    report(out, "smoke")

    assert "DEEP TRANSLATION" in capsys.readouterr().out
    packet = json.loads((out / "review-packet-deep-translation.json").read_text(encoding="utf-8"))
    assert packet["semantic_review_required"] is True
    assert packet["prompt_status"] == "unmeasured"
    assert packet["profile"] == profile
    item = next(item for item in packet["items"] if item["fixture_id"] == shot.shot_id)
    assert item["input"]["submitted"] == entry["word"]
    assert f"\n{entry['word']}\n" in item["material"]["prompt"]
    assert item["actual"]["rendered"] == entry["detail"]
    assert item["actual"]["screen"] == {
        "answered": True,
        "rendered_article": True,
        "within_bound": True,
        "no_card_block": True,
    }
