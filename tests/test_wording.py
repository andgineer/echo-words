import pytest

from echo_words.wording import (
    MAX_CONTEXT_LENGTH,
    MAX_TEXT_LENGTH,
    MAX_WORD_LENGTH,
    normalize_submission,
    plain_text,
    plain_unit,
    same_wording,
    sanitize_context,
    unit_context,
    unit_wording,
    validate_text,
    validate_word,
    without_word_commas,
)


@pytest.mark.parametrize(
    ("text", "flag", "expected"),
    [
        ("word", False, ("word", False, False)),
        ("  word  ", False, ("word", False, False)),
        ("?word", False, ("word", True, False)),
        ("? word", False, ("word", True, False)),
        ("  ?  word ", False, ("word", True, False)),
        ("word", True, ("word", True, False)),
        ("?word", True, ("word", True, False)),
        ("!стол", False, ("стол", False, True)),
        ("! стол", False, ("стол", False, True)),
        ("?!стол", False, ("стол", True, True)),
        ("!?стол", False, ("стол", True, True)),
        (" ! ? стол ", False, ("стол", True, True)),
        ("!стол", True, ("стол", True, True)),
        ("!", False, ("", False, True)),
        ("стол!", False, ("стол!", False, False)),
    ],
)
def test_normalize_submission_strips_the_lookup_shortcut(text, flag, expected):
    assert normalize_submission(text, flag) == expected


def test_normalize_submission_composes_accents():
    assert normalize_submission("café")[0] == "café"


def test_plain_unit_drops_the_punctuation_a_shared_selection_carries():
    assert plain_unit("Straße.") == "Straße"
    assert plain_unit("Како?") == "Како"
    assert plain_unit("«Rad fahren»") == "Rad fahren"
    assert plain_unit("'(go-over)'") == "go-over"
    assert plain_unit("...") == ""


def test_plain_unit_keeps_the_punctuation_that_belongs_to_the_unit():
    assert plain_unit("don’t") == "don’t"
    assert plain_unit("ein- und aussteigen") == "ein- und aussteigen"
    assert plain_unit("word42") == "word42"


def test_unit_wording_composes_an_accent_before_dropping_the_edge_marks():
    composed = "caf\N{LATIN SMALL LETTER E WITH ACUTE}"
    assert unit_wording("„cafe\N{COMBINING ACUTE ACCENT}!“") == composed


def test_sanitize_context_collapses_whitespace_and_control_chars():
    assert sanitize_context("  a\tphrase\nwith\x00junk  ") == "a phrase with junk"


def test_sanitize_context_is_capped():
    assert len(sanitize_context("x" * (MAX_CONTEXT_LENGTH + 100))) == MAX_CONTEXT_LENGTH


@pytest.mark.parametrize(
    ("code", "word"),
    [
        ("en", "receive"),
        ("en", "café"),
        ("en", "naïve"),
        ("en", "kick the bucket"),
        ("en", "mother-in-law"),
        ("en", "don't"),
        ("de", "Straße"),
        ("de", "Fußgängerübergang"),
        ("sr", "Beograd"),
        ("sr", "Београд"),
        ("sr", "чаша воде"),
    ],
)
def test_valid_words_pass(languages, code, word):
    assert validate_word(word, languages[code]) is None


def test_cyrillic_is_rejected_for_english(languages):
    hint = validate_word("слово", languages["en"])
    assert hint == "“English” needs the Latin script."


def test_serbian_accepts_both_scripts_but_not_mixed(languages):
    assert validate_word("Beograd", languages["sr"]) is None
    assert validate_word("Београд", languages["sr"]) is None
    assert validate_word("Beoград", languages["sr"]) == "Do not mix Latin and Cyrillic in one word."


def test_digits_and_punctuation_are_rejected(languages):
    hint = "Letters, spaces, hyphens and apostrophes only."
    assert validate_word("word42", languages["en"]) == hint
    assert validate_word("word!", languages["en"]) == hint


FORMULAS_WITH_A_COMMA = [
    ("en", "no, thanks"),
    ("en", "Well, well, well"),
    ("de", "Auf die Plätze, fertig, los"),
    ("sr", "Хвала, такође"),
    ("sr", "ne, hvala"),
]


@pytest.mark.parametrize(("code", "unit"), FORMULAS_WITH_A_COMMA)
def test_a_comma_between_two_words_passes_where_it_is_admitted(languages, code, unit):
    assert validate_word(unit, languages[code], comma_between_words=True) is None


@pytest.mark.parametrize(("code", "unit"), FORMULAS_WITH_A_COMMA)
def test_a_comma_between_two_words_is_refused_where_it_is_not_admitted(languages, code, unit):
    assert validate_word(unit, languages[code]) == "Letters, spaces, hyphens and apostrophes only."


@pytest.mark.parametrize(
    "unit",
    ["bank; banks", "give up / give in", "der Hund, -e", "Gute.Nacht", "Gute,Nacht", "no,  thanks"],
)
def test_any_other_mark_between_words_is_refused(languages, unit):
    hint = validate_word(unit, languages["de"], comma_between_words=True)

    assert hint == "Letters, spaces, hyphens and apostrophes only."


def test_a_comma_is_read_as_the_space_after_it_only_between_two_words():
    assert without_word_commas("Well, well, well") == "Well well well"
    assert without_word_commas("Hund, -e") == "Hund, -e"
    assert without_word_commas("Gute,Nacht") == "Gute,Nacht"


def test_a_letter_of_another_script_names_the_script(languages):
    assert validate_word("λόγος", languages["en"]) == "“English” needs the Latin script."


def test_empty_input_is_rejected(languages):
    assert validate_word("", languages["en"]) == "Enter a word."
    assert validate_word("- -", languages["en"]) == "Enter a word."


def test_too_long_input_is_rejected(languages):
    hint = validate_word("a" * (MAX_WORD_LENGTH + 1), languages["en"])
    assert hint == f"Too long: no more than {MAX_WORD_LENGTH} characters."
    assert validate_word("a" * MAX_WORD_LENGTH, languages["en"]) is None


def test_every_hint_has_a_russian_wording(languages):
    assert validate_word("", languages["en"], "ru") == "Введите слово."
    assert validate_word("word!", languages["en"], "ru") == (
        "Только буквы, пробел, дефис и апостроф."
    )
    assert validate_word("λόγος", languages["en"], "ru") == "Для «English» нужна латиница."
    assert validate_word("сloud", languages["en"], "ru") == "Для «English» нужна латиница."
    assert validate_word("Beogradу", languages["sr"], "ru") == (
        "Не смешивайте латиницу и кириллицу в одном слове."
    )
    assert validate_word("a" * (MAX_WORD_LENGTH + 1), languages["en"], "ru") == (
        f"Слишком длинно: не больше {MAX_WORD_LENGTH} символов."
    )


@pytest.mark.parametrize(
    ("code", "text"),
    [
        ("de", "Er steht jeden Morgen um sechs auf."),
        ("de", "Der Zug kommt um 7:15 an, sagt sie — hoffentlich!"),
        ("sr", "Он се синоћ вратио кући веома касно."),
        ("sr", "Sve mi se čini da nešto nije u redu."),
        ("en", "“Don’t,” he said, and left."),
    ],
)
def test_running_text_keeps_its_punctuation_and_digits(languages, code, text):
    assert validate_text(text, languages[code]) is None


def test_a_word_of_another_script_is_refused_inside_a_text(languages):
    hint = validate_text("Der Zug ist сегодня spät.", languages["de"])
    assert hint == "“Deutsch” needs the Latin script."


def test_a_hybrid_word_is_refused_inside_a_text(languages):
    # Serbian writes either script, so the rule stays per word: возiti is the real
    # hybrid the benchmark produced.
    assert validate_text("Он воли возiti bicikl.", languages["sr"]) == (
        "Do not mix Latin and Cyrillic in one word."
    )
    assert validate_text("Voli da vozi bicikl. Он воли бицикл.", languages["sr"]) is None


def test_an_over_long_text_is_refused(languages):
    hint = validate_text("wort " * (MAX_TEXT_LENGTH // 5 + 1), languages["de"])
    assert hint == f"This text is too long: no more than {MAX_TEXT_LENGTH} characters."
    assert validate_text("a" * MAX_TEXT_LENGTH, languages["de"]) is None


def test_plain_text_cleans_a_paste_without_hiding_an_over_long_one(languages):
    assert plain_text("Der Zug\u202e kommt\n\n heute  an.") == "Der Zug kommt heute an."
    too_long = plain_text("wort " * (MAX_TEXT_LENGTH // 5 + 1))
    assert validate_text(too_long, languages["de"]) == (
        f"This text is too long: no more than {MAX_TEXT_LENGTH} characters."
    )


def test_an_empty_text_is_refused(languages):
    assert validate_text("", languages["en"]) == "Enter a word."
    assert validate_text("— …", languages["en"]) == "Enter a word."


def test_the_text_hints_have_a_russian_wording(languages):
    assert validate_text("", languages["en"], "ru") == "Введите слово."
    assert validate_text("Der Zug ist сегодня spät.", languages["de"], "ru") == (
        "Для «Deutsch» нужна латиница."
    )
    assert validate_text("a" * (MAX_TEXT_LENGTH + 1), languages["de"], "ru") == (
        f"Текст слишком длинный: не больше {MAX_TEXT_LENGTH} символов."
    )


@pytest.mark.parametrize(
    ("lang", "context", "unit"),
    [
        ("de", "Bis gleich!", "bis gleich"),
        ("de", "Bis  gleich", "bis gleich"),
        ("de", "„Bis gleich!“", "Bis gleich"),
        ("en", "Good night!", "good night"),
        ("sr", "Laku noć!", "laku noć"),
        # A Serbian answer may name its chip in the other alphabet from the text's.
        ("sr", "Лаку ноћ!", "laku noć"),
        ("sr", "Laku noć!", "Лаку ноћ"),
        # A repeat is the unit's own word again, and would stand beside its own blank.
        ("de", "Bis gleich, bis gleich!", "bis gleich"),
        ("de", "Danke, danke!", "danke"),
        ("de", "Gleich bis.", "bis gleich"),
        ("de", "", "bis gleich"),
    ],
)
def test_a_context_of_nothing_but_the_units_own_words_is_no_context(languages, lang, context, unit):
    assert unit_context(context, unit, languages[lang]) == ""


@pytest.mark.parametrize(
    ("lang", "context", "unit"),
    [
        ("de", "Bis gleich, Anna!", "bis gleich"),
        ("sr", "Лаку ноћ, мама!", "laku noć"),
        # Whole words: the unit's letters inside a longer word are another word.
        ("de", "Gleichgültig!", "gleich"),
        ("de", "Er steht auf.", "aufstehen"),
    ],
)
def test_a_context_with_a_word_beyond_the_unit_is_kept_as_it_stands(languages, lang, context, unit):
    assert unit_context(context, unit, languages[lang]) == context


def test_a_decomposed_accent_is_part_of_the_wording_not_an_edge_mark(languages):
    decomposed = "cafe\N{COMBINING ACUTE ACCENT}"
    composed = "caf\N{LATIN SMALL LETTER E WITH ACUTE}"

    assert same_wording(decomposed, composed, languages["en"])
    assert same_wording(f"{decomposed}!", composed, languages["en"])
    assert not same_wording(decomposed, "cafe", languages["en"])


def test_a_comma_between_two_words_is_no_part_of_a_spelling(languages):
    assert same_wording("No thanks", "no, thanks.", languages["en"])
    assert same_wording("Hvala, takođe", "хвала такође", languages["sr"])
    assert not same_wording("No thanks", "Not hanks", languages["en"])
    assert not same_wording("Gute Nacht", "Gute.Nacht", languages["de"])
