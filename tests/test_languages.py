import logging
from pathlib import Path

import pytest

from echo_words.languages import (
    Language,
    LanguagesConfigError,
    LanguageValidationError,
    load_languages,
    save_languages,
    unknown_language_hint,
    validated_language,
)
from echo_words.scripts import sentence_is_source_language
from echo_words.wording import validate_word


def test_load_languages_indexes_by_code(languages_file: Path):
    languages = load_languages(languages_file)
    assert set(languages) == {"en", "de", "sr"}
    assert languages["en"].code == "en"
    assert languages["en"].name == "English"
    assert languages["en"].deck == "English::Vocabulary"
    assert languages["sr"].name == "Српски"


def test_load_languages_keeps_optional_fields(languages_file: Path):
    languages = load_languages(languages_file)
    assert languages["en"].recordings == "En-us"
    assert languages["sr"].recordings is None
    assert languages["sr"].api_model == "gpt-fast"
    assert languages["sr"].edge_tts_voice == "sr-RS-SophieNeural"
    assert languages["sr"].prompt_hints == "for nouns give gender and plural"
    assert languages["de"].prompt_hints is None


def test_load_languages_ignores_unknown_keys(tmp_path: Path):
    path = tmp_path / "languages.toml"
    path.write_text(
        '[languages.en]\nname="English"\ndeck="D"\nscript="latin"\nfuture_key="x"\n',
        encoding="utf-8",
    )
    assert load_languages(path)["en"].name == "English"


def test_a_table_naming_the_old_dictionary_key_keeps_its_recordings(tmp_path: Path):
    """A deployed table is read by the build that renames the key, not only after it."""
    path = tmp_path / "languages.toml"
    path.write_text(
        '[languages.en]\nname="English"\ndeck="D"\nscript="latin"\n'
        'dict_api="en"\naccent="us"\n\n'
        '[languages.de]\nname="Deutsch"\ndeck="D"\nscript="latin"\ndict_api="de"\n\n'
        '[languages.fr]\nname="Français"\ndeck="D"\nscript="latin"\n',
        encoding="utf-8",
    )

    table = load_languages(path)

    assert table["en"].recordings == "En-us"
    assert table["de"].recordings == "De"
    assert table["fr"].recordings is None


def test_an_old_table_with_no_accent_derives_the_prefix_that_serves_each_language(
    tmp_path: Path,
):
    """The accent was optional and clearable, so a deployed table can name the old
    dictionary key alone. Commons files half of these languages under something other
    than the capitalised code, and a language it carries too little of gets no prefix
    rather than a round trip per word that finds nothing."""
    rows = (
        ("en", "English", "latin"),
        ("de", "Deutsch", "latin"),
        ("fr", "Français", "latin"),
        ("it", "Italiano", "latin"),
        ("ru", "Русский", "cyrillic"),
        ("es", "Español", "latin"),
        ("pt", "Português", "latin"),
        ("tr", "Türkçe", "latin"),
    )
    path = tmp_path / "languages.toml"
    path.write_text(
        "".join(
            f'[languages.{code}]\nname="{name}"\ndeck="D"\nscript="{script}"\ndict_api="{code}"\n\n'
            for code, name, script in rows
        ),
        encoding="utf-8",
    )

    table = load_languages(path)

    assert {code: table[code].recordings for code, _, _ in rows} == {
        "en": "En-us",
        "de": "De",
        "fr": "Fr",
        "it": "It",
        "ru": "Ru",
        "es": "Es-am-lat",
        "pt": "Pt-br",
        "tr": None,
    }


def test_an_old_english_table_keeps_the_accent_it_named(tmp_path: Path):
    path = tmp_path / "languages.toml"
    path.write_text(
        '[languages.en]\nname="English"\ndeck="D"\nscript="latin"\ndict_api="en"\naccent="uk"\n',
        encoding="utf-8",
    )

    assert load_languages(path)["en"].recordings == "En-uk"


def test_a_recordings_prefix_of_its_own_outranks_the_old_dictionary_key(tmp_path: Path):
    path = tmp_path / "languages.toml"
    path.write_text(
        '[languages.en]\nname="English"\ndeck="D"\nscript="latin"\n'
        'recordings="En-uk"\ndict_api="en"\naccent="us"\n',
        encoding="utf-8",
    )

    assert load_languages(path)["en"].recordings == "En-uk"


def test_missing_file_is_a_config_error(tmp_path: Path):
    with pytest.raises(LanguagesConfigError, match="not readable"):
        load_languages(tmp_path / "absent.toml")


def test_broken_toml_is_a_config_error(tmp_path: Path):
    path = tmp_path / "languages.toml"
    path.write_text("[languages.en\nname =", encoding="utf-8")
    with pytest.raises(LanguagesConfigError, match="not valid TOML"):
        load_languages(path)


def test_table_without_languages_is_a_config_error(tmp_path: Path):
    path = tmp_path / "languages.toml"
    path.write_text('title = "nothing here"', encoding="utf-8")
    with pytest.raises(LanguagesConfigError, match="no \\[languages"):
        load_languages(path)


def test_missing_required_field_is_a_config_error(tmp_path: Path):
    path = tmp_path / "languages.toml"
    path.write_text('[languages.en]\nname = "English"\n', encoding="utf-8")
    with pytest.raises(LanguagesConfigError, match="missing: deck, script"):
        load_languages(path)


def test_unknown_script_is_a_config_error(tmp_path: Path):
    path = tmp_path / "languages.toml"
    path.write_text(
        '[languages.el]\nname="Greek"\ndeck="D"\nscript="greek"\n',
        encoding="utf-8",
    )
    with pytest.raises(LanguagesConfigError, match="unknown script"):
        load_languages(path)


def test_unknown_language_hint_names_the_code():
    assert "“fr”" in unknown_language_hint("fr")
    assert "«fr»" in unknown_language_hint("fr", "ru")


MINIMAL = Language(code="fr", name="Français", deck="EchoWords: French", script="latin")
COMPLETE = Language(
    code="sr",
    name="Српски",
    deck="EchoWords: Serbian",
    script="latin+cyrillic",
    recordings="Sr",
    tts="edge",
    tts_voice="sr_RS-unusable-medium",
    edge_tts_voice="sr-RS-SophieNeural",
    api_model="gpt-fast",
    prompt_hints="for nouns give gender and plural",
)


def test_a_saved_table_reads_back_exactly_as_it_was_written(tmp_path):
    path = tmp_path / "languages.toml"

    save_languages(path, {"fr": MINIMAL, "sr": COMPLETE})

    assert load_languages(path) == {"fr": MINIMAL, "sr": COMPLETE}


def test_an_absent_optional_field_is_left_out_rather_than_written_empty(tmp_path):
    path = tmp_path / "languages.toml"

    save_languages(path, {"fr": MINIMAL})

    # `recordings = ""` would claim the language has a recording prefix that is blank.
    assert "recordings" not in path.read_text(encoding="utf-8")
    assert load_languages(path)["fr"].recordings is None


def test_a_failed_write_leaves_the_previous_table_intact(tmp_path, monkeypatch):
    path = tmp_path / "languages.toml"
    save_languages(path, {"fr": MINIMAL})
    before = path.read_text(encoding="utf-8")

    def refuse(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("echo_words.languages.os.replace", refuse)
    with pytest.raises(OSError, match="disk full"):
        save_languages(path, {"sr": COMPLETE})

    assert path.read_text(encoding="utf-8") == before
    # And nothing half-written is left beside it.
    assert [child.name for child in tmp_path.iterdir()] == ["languages.toml"]


def test_saving_an_empty_table_is_refused(tmp_path):
    path = tmp_path / "languages.toml"

    with pytest.raises(LanguageValidationError, match="cannot run without one"):
        save_languages(path, {})

    assert not path.exists()


def test_a_submitted_language_is_built_from_the_fields_the_editor_shows():
    language = validated_language(
        "fr",
        {
            "deck": "EchoWords: French",
            "recordings": "  ",
            "tts": "edge",
            "edge_tts_voice": "fr-FR-DeniseNeural",
        },
    )

    assert language == Language(
        code="fr",
        name="Français",
        deck="EchoWords: French",
        script="latin",
        tts="edge",
        edge_tts_voice="fr-FR-DeniseNeural",
    )


def test_a_recordings_prefix_round_trips_through_the_editor(tmp_path):
    """The prefix is the accent too, so the editor writing it back is what keeps an
    English language on its American recordings rather than its British ones."""
    path = tmp_path / "languages.toml"
    language = validated_language("en", {"deck": "EchoWords: English", "recordings": "En-uk"})

    save_languages(path, {"en": language})

    assert language.recordings == "En-uk"
    assert load_languages(path)["en"].recordings == "En-uk"


def test_the_two_file_only_fields_survive_a_save_of_the_fields_the_editor_shows():
    """The editor cannot show a prompt hint or a paid model, so it must round-trip
    them: saving a voice would otherwise silently drop the hint."""
    language = validated_language("sr", {"deck": "EchoWords: Serbian"}, COMPLETE)

    assert language.api_model == "gpt-fast"
    assert language.prompt_hints == "for nouns give gender and plural"


@pytest.mark.parametrize(
    ("code", "fields", "expected"),
    [
        ("Fr", {"deck": "d"}, "is not a language code"),
        ("f", {"deck": "d"}, "is not a language code"),
        ("xx", {"deck": "d"}, "is not in the language directory"),
        ("fr", {"deck": " "}, "Fill in: deck"),
        ("fr", {"deck": "d", "tts": "festival"}, "Unknown voice engine"),
        (
            "fr",
            {"deck": "d", "tts": "piper", "tts_voice": "fr_FR-siwis-medium"},
            "no Piper voice for",
        ),
        (
            "en",
            {"deck": "d", "tts": "piper", "tts_voice": "en_US-amy-low"},
            "pick one of en_US-lessac-medium",
        ),
        ("en", {"deck": "d", "tts": "piper"}, "pick one of en_US-lessac-medium"),
    ],
)
def test_an_unusable_submission_is_refused_with_a_hint(code, fields, expected):
    with pytest.raises(LanguageValidationError, match=expected):
        validated_language(code, fields)


def test_the_refusals_have_a_russian_wording():
    with pytest.raises(LanguageValidationError, match="не код языка"):
        validated_language("Fr", {"deck": "d"}, None, "ru")


def test_the_name_comes_from_the_directory_and_not_from_the_submission():
    """It is what the prompt calls the source language, so it is not a text box."""
    language = validated_language("de", {"deck": "d", "name": "whatever"})

    assert language.name == "Deutsch"


def test_the_script_comes_from_the_directory_and_not_from_the_submission():
    """It is the alphabet the answers are tested against, and Serbian writes both:
    a submission cannot narrow it to one."""
    language = validated_language("sr", {"deck": "d", "script": "cyrillic"})

    assert language.script == "latin+cyrillic"


def test_a_piper_voice_already_in_the_file_survives_a_save_of_another_field():
    """The editor may not introduce a voice the server cannot install; one that is
    already configured may have been installed by hand, and is left alone."""
    existing = Language(
        code="en",
        name="English",
        deck="d",
        script="latin",
        tts="piper",
        tts_voice="en_US-by-hand",
    )

    language = validated_language(
        "en",
        {"deck": "d2", "tts": "piper", "tts_voice": "en_US-by-hand"},
        existing,
    )

    assert language.tts_voice == "en_US-by-hand"


def test_a_hand_configured_language_outside_the_directory_keeps_its_own_name():
    existing = Language(code="xx", name="Toki Pona", deck="d", script="latin")

    language = validated_language("xx", {"deck": "d2"}, existing)

    assert language.name == "Toki Pona"
    assert language.deck == "d2"
    assert language.script == "latin"


def test_the_directory_supplies_the_name_and_the_script_a_file_disagrees_about(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
):
    """A file calling Bulgarian Latin does not leave the app half-Latin: the input
    field, the filter, the editor and the prompt all read the directory's answer."""
    path = tmp_path / "languages.toml"
    path.write_text(
        '[languages.bg]\nname = "Bulgarian"\ndeck = "d"\nscript = "latin"\n',
        encoding="utf-8",
    )

    with caplog.at_level(logging.WARNING):
        bulgarian = load_languages(path)["bg"]

    assert (bulgarian.name, bulgarian.script) == ("Български", "cyrillic")
    assert validate_word("дума", bulgarian) is None
    assert sentence_is_source_language("Той чете книга.", bulgarian) is True
    assert sentence_is_source_language("Он читает книгу каждый вечер.", bulgarian) is False
    assert "language directory" in caplog.text


def test_a_file_agreeing_with_the_directory_is_left_alone(tmp_path: Path):
    path = tmp_path / "languages.toml"
    path.write_text(
        '[languages.de]\nname = "Deutsch"\ndeck = "d"\nscript = "latin"\n',
        encoding="utf-8",
    )

    assert load_languages(path)["de"].name == "Deutsch"


def test_a_language_outside_the_directory_keeps_what_its_file_says(tmp_path: Path):
    path = tmp_path / "languages.toml"
    path.write_text(
        '[languages.xx]\nname = "Toki Pona"\ndeck = "d"\nscript = "latin"\n',
        encoding="utf-8",
    )

    language = load_languages(path)["xx"]

    assert (language.name, language.script) == ("Toki Pona", "latin")
