import pytest

from echo_words.languages import Language
from echo_words.scripts import fold_for_match, script_route, sentence_is_source_language


def test_serbian_folding_maps_both_scripts_onto_one_spelling(languages):
    assert fold_for_match("Њихово", languages["sr"]) == fold_for_match("njihovo", languages["sr"])
    assert fold_for_match("ЉУБАВ", languages["sr"]) == fold_for_match("ljubav", languages["sr"])


def test_folding_a_single_script_language_only_folds_case(languages):
    assert fold_for_match("Straße", languages["de"]) == fold_for_match("STRASSE", languages["de"])
    assert fold_for_match("Он", languages["en"]) == "он"


def _cyrillic(code: str) -> Language:
    return Language(code=code, name=code, deck="d", script="cyrillic")


@pytest.mark.parametrize(
    ("code", "sentence", "expected"),
    [
        ("uk", "Вона читає книгу.", True),
        ("uk", "Она читает книгу каждый вечер.", False),
        ("bg", "Той чете книга.", True),
        ("bg", "Он читает книгу каждый вечер.", False),
        ("be", "Яна чытае кнігу.", True),
        ("be", "Она читает книгу.", False),
        # Kazakh spells every Russian letter, so no letter separates the two and the
        # test does not run rather than rejecting Kazakh's own sentences.
        ("kk", "Ол кітап оқып отыр.", True),
        ("kk", "Он читает книгу каждый вечер.", True),
    ],
)
def test_a_cyrillic_language_is_told_from_the_target_by_the_letters_it_lacks(
    code: str,
    sentence: str,
    expected: bool,
):
    assert sentence_is_source_language(sentence, _cyrillic(code)) is expected


@pytest.mark.parametrize(
    ("code", "script", "target", "sentence", "expected"),
    [
        # The target's own alphabet, not its script: Ukrainian has four letters Russian
        # does not write, and a Ukrainian sentence under a Russian source is caught by
        # them where the whole Cyrillic script would have said nothing.
        ("ru", "cyrillic", "Українська", "Вона читає книгу.", False),
        ("ru", "cyrillic", "Українська", "Она читает книгу.", True),
        # Two Latin languages are told apart by the letters they do not share.
        ("en", "latin", "Polski", "Ona czyta książkę wieczorem.", False),
        ("en", "latin", "Polski", "She reads a book in the evening.", True),
        # And the source language answers with its own alphabet too, or a Swedish
        # sentence would be refused for the ä that German also writes.
        ("sv", "latin", "Deutsch", "Hon läser en bok på kvällen.", True),
        ("sv", "latin", "Deutsch", "Sie liest ein Buch über die Stadt.", False),
    ],
)
def test_the_letters_are_the_two_languages_own_alphabets(
    code: str,
    script: str,
    target: str,
    sentence: str,
    expected: bool,
):
    language = Language(code=code, name=code, deck="d", script=script)

    assert sentence_is_source_language(sentence, language, target) is expected


def test_a_language_the_directory_does_not_know_answers_for_its_whole_script():
    """Nothing records what it spells, so no letter of its script is foreign to it."""
    invented = Language(code="xx", name="Toki Pona", deck="d", script="latin")

    assert sentence_is_source_language("jan li moku e kili.", invented, "Polski") is True
    assert sentence_is_source_language("Она читает книгу.", invented, "Русский") is False


def test_a_latin_language_has_no_cyrillic_at_all():
    latin = Language(code="de", name="Deutsch", deck="d", script="latin")

    assert sentence_is_source_language("Er liest ein Buch.", latin) is True
    assert sentence_is_source_language("Он liest книгу.", latin) is False


def test_the_letters_tested_for_are_the_configured_target_language_s():
    """The target language is configuration, so the test follows it: with an English
    target it is English that may not be wedged into a Russian card front."""
    russian = _cyrillic("ru")
    german = Language(code="de", name="Deutsch", deck="d", script="latin")

    assert sentence_is_source_language("Он читает книгу.", russian, "English") is True
    assert sentence_is_source_language("Он reads книгу.", russian, "English") is False
    # Nothing in the letters tells two Latin languages apart, and the test says so by
    # passing rather than by rejecting German sentences.
    assert sentence_is_source_language("Er liest ein Buch.", german, "English") is True
    assert sentence_is_source_language("He reads a book.", german, "English") is True


@pytest.mark.parametrize(
    ("code", "script", "sentence"),
    [
        ("bg", "cyrillic", "Кошка сидит на окне."),
        ("bg", "cyrillic", "В комнате стоит один стол и один стул."),
        ("uk", "cyrillic", "Мама читает книгу дома."),
        ("sr", "latin+cyrillic", "Он живет в великом граду на берегу реки."),
    ],
)
def test_a_target_sentence_avoiding_the_few_separating_letters_is_not_caught(
    code: str,
    script: str,
    sentence: str,
):
    """The measured limit of the letter test, pinned so it cannot be mistaken for a
    proof: these are target-language sentences, and a source language sharing the
    script has too few letters of its own to refuse them. Only the answer writing the
    sentence in the right language keeps them off a card front."""
    language = Language(code=code, name=code, deck="d", script=script)

    assert sentence_is_source_language(sentence, language, "Russian") is True


def test_a_target_language_outside_the_directory_leaves_the_sentence_untested():
    german = Language(code="de", name="Deutsch", deck="d", script="latin")

    assert sentence_is_source_language("Он liest книгу.", german, "Klingon") is True


@pytest.mark.parametrize(
    ("text", "tab", "target", "expected"),
    [
        # An alphabet only the target writes: the tab's own validation refuses it.
        ("стол", "en", "Russian", "target"),
        ("я иду домой", "de", "Russian", "target"),
        ("стол", "en", "Serbian", "target"),
        # An alphabet only the tab writes: nobody types Russian in Latin letters.
        ("sto", "sr", "Russian", "source"),
        ("table", "en", "Russian", "source"),
        # An alphabet both write, where only the answer can say.
        ("сто", "sr", "Russian", "shared"),
        ("город", "sr", "Russian", "shared"),
        ("sto", "en", "Serbian", "shared"),
        ("Tisch", "de", "English", "shared"),
    ],
)
def test_an_alphabet_decides_only_where_it_cannot_be_confused(
    languages: dict[str, Language],
    text: str,
    tab: str,
    target: str,
    expected: str,
):
    assert script_route(text, languages[tab], target) == expected


def test_a_letter_proves_nothing_about_the_language(languages: dict[str, Language]):
    """A Russian keyboard types Serbian with Russian letters, so the й of йош is no
    proof of Russian: the alphabet is shared, and the answer decides."""
    assert script_route("йош", languages["sr"], "Russian") == "shared"
    assert script_route("ноч", languages["sr"], "Russian") == "shared"


def test_a_target_outside_the_directory_shares_every_alphabet(languages: dict[str, Language]):
    assert script_route("table", languages["en"], "Klingon") == "shared"
    assert script_route("стол", languages["en"], "Klingon") == "shared"


def test_one_letter_the_tab_does_not_write_leaves_only_the_target_reading(
    languages: dict[str, Language],
):
    """Text mixing the two alphabets is refused by the tab's own validation whatever
    else it holds, so nothing is lost by reading it as the target's."""
    assert script_route("я люблю Python", languages["en"], "Russian") == "target"
    assert script_route("стoл", languages["en"], "Russian") == "target"
    # On a tab that writes both, the Latin name inside it settles nothing.
    assert script_route("я люблю Python", languages["sr"], "Russian") == "shared"


def test_input_with_no_letters_is_left_to_the_tab(languages: dict[str, Language]):
    assert script_route("123", languages["en"], "Russian") == "source"
    assert script_route("ねこ", languages["en"], "Russian") == "source"
