"""The source-language table (``languages.toml``): loading, validating and saving it."""

import logging
import os
import re
import tempfile
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, fields, replace
from pathlib import Path

import tomli_w

from echo_words.i18n import DEFAULT_LOCALE, message
from echo_words.language_catalog import catalog_language
from echo_words.voices import installable_piper_voices

logger = logging.getLogger(__name__)

# The target language the app translates into unless it is configured otherwise.
DEFAULT_TARGET_LANGUAGE = "Russian"

LATIN = "latin"
CYRILLIC = "cyrillic"

ALLOWED_SCRIPTS: dict[str, frozenset[str]] = {
    LATIN: frozenset({LATIN}),
    CYRILLIC: frozenset({CYRILLIC}),
    "latin+cyrillic": frozenset({LATIN, CYRILLIC}),
}

_REQUIRED_FIELDS = ("name", "deck", "script")
# What the editor itself has to supply. Neither `name` nor `script` is among them:
# both come from the language directory, because the name is what the prompt calls the
# source language and the script is the alphabet its answers are tested against.
_EDITOR_FIELDS = ("deck",)

TTS_ENGINES = ("piper", "edge")
_CODE_PATTERN = re.compile(r"^[a-z]{2,8}$")
# The two fields the editor never writes: both reach machinery it can neither show
# nor check. `prompt_hints` is interpolated into the prompt, and a bad hint degrades
# every future answer silently; `api_model` builds the broker's direct map at
# startup, so a change to it would need the broker rebuilt underneath a live app.
FILE_ONLY_FIELDS = ("api_model", "prompt_hints")


class LanguagesConfigError(RuntimeError):
    """The languages table is missing or unusable — a startup config error."""


class LanguageValidationError(ValueError):
    """A submitted language entry is unusable, with a hint for the person who sent it."""


@dataclass(frozen=True)
class Language:
    code: str
    name: str
    deck: str
    script: str
    recordings: str | None = None
    tts: str | None = None
    tts_voice: str | None = None
    edge_tts_voice: str | None = None
    api_model: str | None = None
    prompt_hints: str | None = None


def load_languages(path: Path) -> dict[str, Language]:
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise LanguagesConfigError(f"languages config is not readable: {path} ({exc})") from exc
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise LanguagesConfigError(f"languages config is not valid TOML: {path} ({exc})") from exc

    table = data.get("languages")
    if not isinstance(table, dict) or not table:
        raise LanguagesConfigError(f"languages config has no [languages.*] entries: {path}")

    return {code: _language_from_entry(code, entry, path) for code, entry in table.items()}


def _language_from_entry(code: str, entry: object, path: Path) -> Language:
    if not isinstance(entry, dict):
        raise LanguagesConfigError(f"[languages.{code}] is not a table in {path}")
    missing = [field for field in _REQUIRED_FIELDS if not entry.get(field)]
    if missing:
        raise LanguagesConfigError(
            f"[languages.{code}] in {path} is missing: {', '.join(missing)}",
        )
    script = entry["script"]
    if script not in ALLOWED_SCRIPTS:
        raise LanguagesConfigError(
            f"[languages.{code}] in {path} has unknown script {script!r}; "
            f"expected one of {', '.join(sorted(ALLOWED_SCRIPTS))}",
        )
    known = {field.name for field in Language.__dataclass_fields__.values()} - {"code"}
    values = {k: v for k, v in entry.items() if k in known}
    if not values.get("recordings") and entry.get("dict_api"):
        values["recordings"] = _recordings_prefix(code, entry.get("accent"))
    language = Language(code=code, **values)
    return _joined_to_the_directory(language, path)


def _recordings_prefix(code: str, accent: object) -> str | None:
    """The prefix a table naming a dictionary code and an accent stands for, so that a
    file already written keeps its recordings through the deploy that reads it."""
    reference = catalog_language(code)
    prefix = reference.recordings if reference is not None else None
    suffix = _optional(accent)
    if prefix is None or suffix is None:
        return prefix
    return f"{prefix.split('-')[0]}-{suffix.lower()}"


def _joined_to_the_directory(language: Language, path: Path) -> Language:
    """Take the name and the script from the directory, whatever the file says.

    Every consumer has to read the same two values or they contradict one another:
    the input validator would demand one alphabet while the answer filter tested
    the other, and the prompt would name a language by a spelling of its own.
    """
    reference = catalog_language(language.code)
    if reference is None or (language.name, language.script) == (
        reference.name,
        reference.script,
    ):
        return language
    logger.warning(
        "[languages.%s] in %s says name=%r script=%r; the language directory says "
        "%r and %r, and the directory is what the app uses",
        language.code,
        path,
        language.name,
        language.script,
        reference.name,
        reference.script,
    )
    return replace(language, name=reference.name, script=reference.script)


def _configured(existing: "Language | None", field: str) -> str | None:
    return _optional(getattr(existing, field)) if existing is not None else None


def _optional(value: object) -> str | None:
    """An empty box means the key is absent; only a real value is written."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def validated_language(
    code: str,
    submitted: Mapping[str, object],
    existing: "Language | None" = None,
    locale: str = DEFAULT_LOCALE,
) -> Language:
    """Build a `Language` from an editor submission, or refuse it with a hint.

    The name and the script come from the directory rather than the submission, and
    a submission carrying either is refused by the transport. The two file-only fields
    are carried over from `existing` untouched, so saving a voice cannot drop a prompt
    hint the editor never showed.
    """
    if not _CODE_PATTERN.match(code):
        raise LanguageValidationError(message("language.bad_code", locale, code=code))
    reference = catalog_language(code)
    # A language configured by hand under a code the directory does not carry keeps the
    # name and the script its own file gives it; a new one has to be picked from the
    # directory, and takes both from there.
    name = reference.name if reference is not None else _configured(existing, "name")
    script = reference.script if reference is not None else _configured(existing, "script")
    if name is None or script is None:
        raise LanguageValidationError(message("language.not_in_catalog", locale, code=code))
    required = {field: _optional(submitted.get(field)) for field in _EDITOR_FIELDS}
    missing = [field for field, value in required.items() if value is None]
    if missing:
        raise LanguageValidationError(
            message("language.missing", locale, fields=", ".join(missing)),
        )
    tts = _optional(submitted.get("tts"))
    if tts is not None and tts not in TTS_ENGINES:
        raise LanguageValidationError(
            message("language.bad_tts", locale, tts=tts, allowed=", ".join(TTS_ENGINES)),
        )
    voice = _optional(submitted.get("tts_voice"))
    if tts == "piper":
        _check_piper_voice(code, voice, _configured(existing, "tts_voice"), locale)
    return Language(
        code=code,
        name=name,
        deck=required["deck"] or "",
        script=script,
        recordings=_optional(submitted.get("recordings")),
        tts=tts,
        tts_voice=voice,
        edge_tts_voice=_optional(submitted.get("edge_tts_voice")),
        **{field: getattr(existing, field, None) for field in FILE_ONLY_FIELDS},
    )


def _check_piper_voice(
    code: str,
    voice: str | None,
    configured: str | None,
    locale: str,
) -> None:
    """Refuse a Piper voice this server has no way to install.

    Saving one would be accepted, install nothing and leave the language silent, so
    the editor is held to what the app can actually put on disk. A voice already in
    the file passes untouched: it may have been installed by hand.
    """
    installable = installable_piper_voices(code)
    if voice is not None and (voice in installable or voice == configured):
        return
    if not installable:
        raise LanguageValidationError(message("language.no_piper", locale, code=code))
    raise LanguageValidationError(
        message("language.bad_voice", locale, allowed=", ".join(installable)),
    )


def save_languages(path: Path, table: dict[str, Language]) -> None:
    """Replace the whole table on disk, atomically.

    Written beside the target and renamed over it: a crash halfway through would
    otherwise leave the app with no readable config at all.
    """
    if not table:
        raise LanguageValidationError(message("language.last"))
    document = tomli_w.dumps(
        {
            "languages": {
                code: {
                    field.name: getattr(language, field.name)
                    for field in fields(Language)
                    if field.name != "code" and getattr(language, field.name) is not None
                }
                for code, language in table.items()
            },
        },
    )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(  # noqa: SIM115 - replaced onto the target below
        "w",
        encoding="utf-8",
        dir=path.parent,
        prefix=".languages-",
        suffix=".toml",
        delete=False,
    )
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(document)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def unknown_language_hint(code: str, locale: str = DEFAULT_LOCALE) -> str:
    return message("language.unknown", locale, code=code)
