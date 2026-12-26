import pytest

from echo_words.prompt import (
    MAX_DETAIL_CHARS,
    build_extended_prompt,
    build_prompt,
    build_reverse_prompt,
)


def test_the_submit_box_prompt_carries_both_neutral_branches(languages):
    prompt = build_prompt(languages["sr"], "Он се вратио.", "Russian")

    assert '"kind": "unit"' in prompt
    assert '"kind": "text"' in prompt
    assert "Српски" in prompt
    assert "WRITE YOUR ENTIRE ANSWER IN Russian" in prompt
    assert "for nouns give gender and plural" in prompt
    assert "do not impose a numerical limit" in prompt
    assert "at most five" not in prompt


def test_a_selected_unit_is_asked_with_the_unit_contract_alone(languages):
    """The branch is settled by the tap, so nothing about text can apply to the
    answer. Carrying it anyway asks a fast model to hold a contract it cannot use."""
    prompt = build_prompt(
        languages["de"],
        "Rad fahren",
        "Russian",
        context="Er fährt jeden Tag Rad.",
        unit_intent=True,
    )

    assert '"kind": "unit"' in prompt
    assert '"kind": "text"' not in prompt
    assert "combinations" not in prompt
    assert "First decide whether the submission" not in prompt
    assert "context_sense" in prompt


def test_the_open_branch_decision_stays_where_the_branch_is_unknown(languages):
    open_prompt = build_prompt(languages["de"], "Rad fahren", "Russian")

    assert "First decide whether the submission" in open_prompt
    assert "context_sense" not in open_prompt


def test_the_selected_unit_prompt_is_the_shorter_one(languages):
    """Half of what the merged prompt spends on a chip tap cannot apply to it."""
    # English, whose prompts carry no rule of the language's own beside the branches.
    open_prompt = build_prompt(languages["en"], "give up", "Russian")
    unit_prompt = build_prompt(languages["en"], "give up", "Russian", unit_intent=True)

    assert len(unit_prompt) < len(open_prompt) * 0.75


def test_open_verdict_defaults_contextual_finite_clauses_to_text(languages):
    prompt = build_prompt(
        languages["en"],
        "A colleague finally made up her mind after lunch.",
        "Russian",
    )

    assert "Anything\nthat reports a particular situation is text" in prompt
    assert "even when a fixed expression fills\nmost of it" in prompt
    assert "return that expression separately in combinations" in prompt
    assert "If uncertain, choose text" in prompt
    assert "whose whole wording is the reusable lookup target" in prompt


def test_open_verdict_reads_the_words_and_not_the_punctuation_copied_with_them(languages):
    """A formula pasted with its `!` was read as a sentence and carded nothing."""
    prompt = build_prompt(languages["de"], "Bis gleich!", "Russian", typed=True)

    assert 'Analyse this submitted text: "Bis gleich!"' in prompt
    assert (
        "text too. Punctuation around the words — a closing !, ? or full stop, quotation\n"
        "marks, a trailing comma — never makes a submission text: judge the words alone.\n"
        "If uncertain, choose text."
    ) in prompt


def test_open_verdict_names_no_kind_of_formula_as_a_unit(languages):
    prompt = build_prompt(languages["de"], "Bis gleich!", "Russian", typed=True)

    for removed in ("greeting", "farewell", "congratulation", "set reply", "several words"):
        assert removed not in prompt


@pytest.mark.parametrize(
    ("word", "unit_intent"),
    [("Happy birthday!", False), ("bis gleich", True)],
)
def test_a_heading_keeps_only_the_punctuation_that_is_part_of_its_unit(
    languages,
    word,
    unit_intent,
):
    prompt = build_prompt(languages["en"], word, "Russian", unit_intent=unit_intent)

    assert (
        "with the submitted spelling. Keep punctuation in the heading only where it is\n"
        "   part of the unit itself, as the ! of Happy New Year! is; a full stop, comma or\n"
        "   other mark that merely came with the copied words is not."
    ) in prompt
    assert prompt.index("Keep punctuation in the heading") < prompt.index("2. Give the")


def test_a_selected_unit_is_not_told_how_to_read_punctuation(languages):
    prompt = build_prompt(languages["de"], "bis gleich", "Russian", unit_intent=True)

    assert "judge the words alone" not in prompt


def test_text_combinations_preserve_separate_exact_source_units(languages):
    prompt = build_prompt(
        languages["sr"],
        "Sve mi se čini da nešto nije u redu.",
        "Russian",
    )

    assert "put every clear multi-word lookup target in\ncombinations" in prompt
    assert "Keep distinct non-overlapping units\nseparate" in prompt
    assert "label and surface are the same unit twice" in prompt
    assert "copied token for token out of the submitted\ntext" in prompt
    assert "in the same spelling, script and capitalization" in prompt
    assert "So label may read `aufstehen`\nwhile surface reads `steht ... auf`" in prompt
    assert "Include every fixed piece —\nreflexive particle" in prompt
    assert "in\nthe form it takes in this sentence" in prompt
    assert "leave out negation and the current\nsubject, object or complement" in prompt
    assert "the backend\ngives every source word its own chip anyway" in prompt
    assert "never\ntranslate, transliterate, correct or lemmatise it" in prompt


def test_unit_article_still_requires_forms_usage_origin_and_examples(languages):
    prompt = build_prompt(languages["de"], "Bank", "Russian", unit_intent=True)
    for section in ("Forms only when useful", "Usage:", "Origin only where", "examples"):
        assert section in prompt


def test_origin_is_asked_for_only_where_it_is_known(languages):
    """Required of every word, it is supplied for every word — including the ones that
    have none, where what arrives is a confident story assembled from the parts."""
    prompt = build_prompt(languages["de"], "Lupe", "Russian", unit_intent=True)

    assert "Origin only where you know it" in prompt
    assert "Origin: always include it" not in prompt
    assert "leave it out" in prompt


def test_unit_examples_target_only_the_lexical_surface(languages):
    prompt = build_prompt(
        languages["de"],
        "steht auf",
        "Russian",
        context="Er steht jeden Morgen um sechs auf.",
        unit_intent=True,
    )

    assert "<b> tags around all and\nonly the unit" in prompt
    assert "Never mark a subject, object,\nauxiliary or argument" in prompt
    assert "at least one unmarked source-language word" in prompt
    # The context sentence is not among the examples any more, so nothing is said about
    # marking it: the backend marks its own sentence and asks the answer for the two
    # things only it can give.
    assert '"context_sense"' in prompt
    assert '"context_translation"' in prompt
    assert "Do not copy the context sentence into the examples" in prompt


def test_the_deeper_article_is_asked_to_stay_readable(languages):
    """Asked for "every sense, in depth" and given no bound, it came back as a
    dissertation on a phone screen. The reader opened it for one word."""
    prompt = build_extended_prompt(languages["de"], "Tafel", "Russian")

    assert "not a monograph" in prompt
    assert str(MAX_DETAIL_CHARS) in prompt
    assert "One example per sense" in prompt
    assert "Cover every sense" not in prompt
    assert "origin and its\nroute in depth" not in prompt


def test_the_prompt_asks_for_the_spelling_relation_in_one_rule(languages):
    prompt = build_prompt(languages["en"], "recieve", "Russian", unit_intent=True)

    assert '"word_relation": "<same, morphology or typo>"' in prompt
    assert "word_relation is typo when the submission is misspelled" in prompt
    assert "suggestion is empty otherwise: it is only ever a correction" in prompt
    # The near-spelling search cost a paragraph in the most expensive position in the
    # prompt and reached the reader once in 201 answers.
    assert "also_common" not in prompt
    assert "markedly commoner" not in prompt
    # The heading and the card carry the same wording; the correction is named in
    # suggestion, and the interface tells the reader what became of their spelling.
    assert "Head a suspected misspelling with the correction" in prompt


def test_contiguous_unit_uses_one_bold_span(languages):
    prompt = build_prompt(languages["en"], "give up", "Russian", unit_intent=True)

    assert "Mark a contiguous unit with one span" in prompt
    assert "separated or reflexive pieces with\none span each" in prompt


def test_the_deeper_article_writes_the_words_it_discusses_in_their_own_language(languages):
    """A learner cannot use a near-synonym that is named only by its Russian meaning."""
    prompt = build_extended_prompt(languages["de"], "bekommen", "Russian")

    assert "WRITE THE ARTICLE IN Russian, and its prose in no other language." in prompt
    assert "Every\nDeutsch word it discusses" in prompt
    assert "is written out in Deutsch" in prompt
    assert "may be followed by a Russian gloss" in prompt
    assert "Example sentences stay in\nDeutsch, each followed by its Russian translation." in prompt


def test_extended_prompt_has_no_compact_contract(languages):
    prompt = build_extended_prompt(languages["en"], "bank", "Russian", context="the bank")
    assert "lexicographer" in prompt
    assert "the bank" in prompt
    assert "===CARD===" not in prompt


def test_the_reverse_prompt_names_both_languages_and_asks_for_the_form(languages):
    prompt = build_reverse_prompt(languages["de"], "стул", "Russian")

    assert '"стул"' in prompt
    assert "from Russian into Deutsch" in prompt
    assert '"form"' in prompt
    assert "commonest" in prompt
    assert '"not_a_word"' in prompt
    assert '"sentence"' in prompt


def test_the_reverse_prompt_asks_a_two_script_language_for_latin_only(languages):
    serbian = build_reverse_prompt(languages["sr"], "стол", "Russian")
    german = build_reverse_prompt(languages["de"], "стол", "Russian")

    assert "latinica, and never in Cyrillic" in serbian
    assert "Cyrillic" not in german


def test_only_typed_input_is_asked_which_language_it_is_in(languages):
    english = languages["en"]
    typed_text = build_prompt(english, "Du ziehst um", "Russian", typed=True)
    typed_word = build_prompt(english, "umziehen", "Russian", unit_intent=True, typed=True)
    chip = build_prompt(english, "umziehen", "Russian", unit_intent=True, context="Du ziehst um")

    field = '"submission": "<the submission exactly as typed>", "submission_language": "<two-letter ISO 639-1 code>", '
    rule = " ".join(typed_text.split())
    assert field + '"kind": "unit"' in typed_text
    assert field + '"kind": "text"' in typed_text
    assert 'It is "en" whenever the submission is English' in rule
    assert 'a submission in Russian, in any of its alphabets or national standards, is "ru"' in rule
    assert "submission_language" in typed_word
    assert "submission_language" not in chip
    assert "submission_language" not in build_prompt(english, "Du ziehst um", "Russian")


def test_a_target_outside_the_directory_is_asked_for_by_its_own_code(languages):
    prompt = " ".join(build_prompt(languages["en"], "umziehen", "Klingon", typed=True).split())

    assert (
        "a submission in Klingon, in any of its alphabets or national standards, is its own code"
        in prompt
    )


@pytest.mark.parametrize("unit_intent", [True, False])
def test_every_language_is_asked_the_same_citation_of_each_meaning(languages, unit_intent):
    prompts = {
        code: build_prompt(languages[code], word, "Russian", unit_intent=unit_intent)
        for code, word in (("de", "See"), ("en", "lake"), ("sr", "jezero"))
    }

    for code, prompt in prompts.items():
        flat = " ".join(prompt.split())
        name = languages[code].name
        assert (
            '"citation": "<word as a learner memorises it in this sense: with its article '
            f'where {name} puts one in front of nouns>"'
        ) in flat
        assert '"word": "<dictionary form of the unit, never with an article>"' in prompt
        assert f"Where {name} shows a noun's gender with an article word in front of it" in flat
        assert "even where printed dictionaries mark gender with an abbreviation" in flat
        assert "A noun phrase is a noun, fixed or not" in flat
        assert "The translations translate that citation" in flat
        assert "Begin with the unit's citation in <b> tags" in flat
        assert "word is that heading without the article in front of a noun" in flat
        assert "Give translations of the heading, not of the submitted form" in flat
        assert "noun_form" not in prompt
        assert '"articles"' not in prompt
    rule = {
        code: prompts[code].replace(languages[code].name, "LANG").split("without the article")[1]
        for code in ("de", "sr")
    }
    assert rule["de"] == rule["sr"]
