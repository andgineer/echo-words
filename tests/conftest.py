import json
import os
import socket
from collections.abc import Iterator
from pathlib import Path

import allure
import pytest
from fakes import FakeBroker
from fastapi.testclient import TestClient
from playwright.sync_api import Page, Playwright

from echo_words import audio
from echo_words.api import create_app
from echo_words.config import Settings
from echo_words.languages import Language, load_languages

_VOCABULARY = "Vocabulary analysis"
_PLATFORM = "Application platform"

_DEFAULT_BEHAVIOR_BY_FILE: dict[str, tuple[str, str, str | None]] = {
    "test_anki_maintenance.py": (_VOCABULARY, "Anki cards", "Offline maintenance"),
    "test_anki_notes.py": (_VOCABULARY, "Anki cards", "Note type and fields"),
    "test_anki_store.py": (_VOCABULARY, "Anki cards", "Headless collection"),
    "test_anki_sync.py": (_VOCABULARY, "Anki cards", "AnkiWeb sync"),
    "test_audio.py": (_VOCABULARY, "Pronunciation audio", None),
    "test_voices.py": (_VOCABULARY, "Pronunciation audio", "Piper voice catalogue"),
    "test_answer_parser.py": (_VOCABULARY, "Answer delivery", "Reading an answer"),
    "test_answer_reading.py": (_VOCABULARY, "Answer delivery", "Reading an answer"),
    "test_api.py": (_PLATFORM, "Configuration and lifecycle", "Startup validation"),
    "test_api_languages.py": (_VOCABULARY, "Input and languages", "Input validation"),
    "test_api_status.py": (_VOCABULARY, "Input and languages", "Input validation"),
    "test_api_words.py": (_VOCABULARY, "Input and languages", "Input validation"),
    "test_api_backend.py": (_VOCABULARY, "LLM cascade", "Paid attempt"),
    "test_backend_bench.py": (_VOCABULARY, "Answer delivery", "Production prompt benchmark"),
    "test_broker.py": (_VOCABULARY, "LLM cascade", "Broker lifecycle"),
    "test_card.py": (_VOCABULARY, "Card extraction", None),
    "test_card_parser.py": (_VOCABULARY, "Card extraction", "Card payload validation"),
    "test_example_forms.py": (_VOCABULARY, "Card extraction", "Example sentences"),
    "test_card_controls.py": (_VOCABULARY, "Answer delivery", "Card controls"),
    "test_cascade.py": (_VOCABULARY, "LLM cascade", None),
    "test_completion.py": (_VOCABULARY, "LLM cascade", None),
    "test_config.py": (_PLATFORM, "Configuration and lifecycle", "Settings"),
    "test_e2e_answers.py": (_VOCABULARY, "Answer delivery", "Browser end to end"),
    "test_e2e_card_controls.py": (_VOCABULARY, "Answer delivery", "Browser end to end"),
    "test_e2e_follow_ups.py": (_VOCABULARY, "Answer delivery", "Follow-up questions"),
    "test_e2e_input.py": (_VOCABULARY, "Input and languages", "Word submission"),
    "test_e2e_readme_screenshots.py": (_PLATFORM, "Health and deployment", "README screenshots"),
    "test_e2e_reverse.py": (_VOCABULARY, "Answer delivery", "Browser end to end"),
    "test_e2e_resilience.py": (_PLATFORM, "PWA resilience", "Browser end to end"),
    "test_echo_words.py": (_PLATFORM, "Configuration and lifecycle", "CLI startup"),
    "test_interpretations.py": (_VOCABULARY, "Answer delivery", "Tentative interpretations"),
    "test_i18n.py": (_PLATFORM, "Interface language", None),
    "test_language_catalog.py": (_VOCABULARY, "Input and languages", "Language directory"),
    "test_languages.py": (_VOCABULARY, "Input and languages", "Language configuration"),
    "test_llm_backend.py": (_VOCABULARY, "LLM cascade", "Free pool attempt"),
    "test_llmbroker_contract.py": (_VOCABULARY, "LLM cascade", "llmbroker contract"),
    "test_logs.py": (_PLATFORM, "Configuration and lifecycle", "Service log"),
    "test_one_note_derived_shots.py": (
        _VOCABULARY,
        "Answer delivery",
        "Production prompt benchmark",
    ),
    "test_one_note_fixtures.py": (_VOCABULARY, "Answer delivery", "Production prompt benchmark"),
    "test_one_note_gates.py": (_VOCABULARY, "Answer delivery", "Production prompt benchmark"),
    "test_one_note_metrics.py": (_VOCABULARY, "Answer delivery", "Production prompt benchmark"),
    "test_one_note_packets.py": (_VOCABULARY, "Answer delivery", "Production prompt benchmark"),
    "test_one_note_recordings.py": (_VOCABULARY, "Answer delivery", "Production prompt benchmark"),
    "test_one_note_reports.py": (_VOCABULARY, "Answer delivery", "Production prompt benchmark"),
    "test_one_note_reverse.py": (_VOCABULARY, "Answer delivery", "Production prompt benchmark"),
    "test_one_note_running.py": (_VOCABULARY, "Answer delivery", "Production prompt benchmark"),
    "test_entry_detail.py": (_VOCABULARY, "Answer delivery", "Deeper article"),
    "test_entry_events.py": (_PLATFORM, "Answer delivery", "Entry events"),
    "test_events.py": (_PLATFORM, "Answer delivery", "Event fan-out"),
    "test_follow_up.py": (_VOCABULARY, "Answer delivery", "Follow-up questions"),
    "test_history.py": (_PLATFORM, "Answer delivery", "History"),
    "test_paid_step.py": (_VOCABULARY, "LLM cascade", None),
    "test_pool_step.py": (_VOCABULARY, "LLM cascade", None),
    "test_pipeline.py": (_VOCABULARY, "Answer delivery", "Streaming pipeline"),
    "test_prompt.py": (_VOCABULARY, "Answer delivery", "Prompt construction"),
    "test_attestation.py": (_VOCABULARY, "Answer delivery", "Attested wording"),
    "test_dictionary.py": (_VOCABULARY, "Answer delivery", "Dictionary evidence"),
    "test_speller.py": (_VOCABULARY, "Answer delivery", "Spelling suggestions"),
    "test_lexicon.py": (_VOCABULARY, "Answer delivery", "Attested wording"),
    "test_recordings.py": (_VOCABULARY, "Pronunciation audio", "Recordings of an answer"),
    "test_release_workflows.py": (_PLATFORM, "Health and deployment", "Release pipeline"),
    "test_reverse_lookup.py": (_VOCABULARY, "Answer delivery", "Reverse lookup"),
    "test_sanitizer.py": (_PLATFORM, "Answer delivery", "Safe answer HTML"),
    "test_scripts.py": (_VOCABULARY, "Input and languages", "Input validation"),
    "test_segments.py": (_VOCABULARY, "Answer delivery", "Suggested units"),
    "test_submissions.py": (_VOCABULARY, "Input and languages", "Input validation"),
    "test_swap_prep.py": (_PLATFORM, "Health and deployment", "Production deployment"),
    "test_tasks.py": (_PLATFORM, "Health and deployment", "Production deployment"),
    "test_release.py": (_PLATFORM, "Health and deployment", "Releases"),
    "test_version.py": (_PLATFORM, "Health and deployment", "Releases"),
    "test_workflows.py": (_PLATFORM, "Health and deployment", "Releases"),
    "test_wording.py": (_VOCABULARY, "Input and languages", "Input validation"),
    "test_tier_screen.py": (_VOCABULARY, "LLM cascade", "Paid tier screen"),
}

_BEHAVIOR_BY_TEST: dict[tuple[str, str], tuple[str, str, str | None]] = {
    ("test_api_status.py", "test_health_answers_without_any_backend"): (
        _PLATFORM,
        "Health and deployment",
        "Health probe",
    ),
    ("test_api.py", "test_built_page_is_served_at_the_root"): (
        _PLATFORM,
        "PWA resilience",
        "PWA shell",
    ),
    ("test_api.py", "test_app_starts_without_a_built_page"): (
        _PLATFORM,
        "PWA resilience",
        "PWA shell",
    ),
}

_STORY_BY_FILE_AND_TEST: dict[tuple[str, str], str] = {
    ("test_api_languages.py", "test_languages_feed_the_selector"): "Language selection",
    (
        "test_api_words.py",
        "test_accepted_submission_names_the_resolved_language",
    ): "Word submission",
    ("test_api_words.py", "test_every_entry_gets_its_own_id"): "Word submission",
    ("test_api_words.py", "test_context_travels_with_the_word_sanitized"): "Word submission",
    ("test_api_words.py", "test_context_is_capped"): "Word submission",
    ("test_api_words.py", "test_question_mark_prefix_means_lookup_only"): "Lookup-only submission",
    ("test_api_words.py", "test_lookup_only_flag_is_honored"): "Lookup-only submission",
    ("test_api_words.py", "test_hints_follow_the_interface_language"): "Interface language",
    ("test_completion.py", "test_a_completed_pool_answer_never_touches_the_paid_client"): (
        "Cascade routing"
    ),
    ("test_completion.py", "test_a_pool_that_says_nothing_in_time_steps_up_invisibly"): (
        "Paid recovery"
    ),
    (
        "test_completion.py",
        "test_a_pool_answer_the_caller_can_use_never_steps_up",
    ): "Cascade routing",
    ("test_completion.py", "test_an_unusable_answer_stands_when_there_is_nothing_to_step_up_to"): (
        "Paid recovery"
    ),
    (
        "test_pool_step.py",
        "test_an_answer_replaced_over_its_payload_keeps_the_rating_that_rejected_it",
    ): "Quality feedback",
    ("test_completion.py", "test_a_fault_is_not_paid_for"): "Cascade routing",
    ("test_completion.py", "test_a_pool_configuration_fault_never_steps_up"): "Cascade routing",
    ("test_pool_step.py", "test_the_call_that_answered_is_the_call_that_is_rated"): (
        "Quality feedback"
    ),
    ("test_pool_step.py", "test_an_abandoned_stream_is_not_rated"): "Quality feedback",
    ("test_completion.py", "test_a_stepped_up_answer_does_not_rate_the_pool"): "Quality feedback",
    ("test_cascade.py", "test_the_model_that_answered_is_kept_for_the_status_view"): (
        "Call status"
    ),
    ("test_cascade.py", "test_the_last_call_is_kept_per_language"): "Call status",
    ("test_cascade.py", "test_a_step_up_is_kept_under_the_alias_that_answered"): "Call status",
    ("test_cascade.py", "test_a_failure_is_kept_too"): "Call status",
    ("test_paid_step.py", "test_the_language_names_which_paid_model_it_steps_up_to"): (
        "Paid recovery"
    ),
    ("test_cascade.py", "test_without_a_paid_alias_a_pool_miss_is_a_failure"): ("Paid recovery"),
    ("test_cascade.py", "test_without_a_paid_alias_a_deeper_analysis_is_refused"): (
        "Explicit paid requests"
    ),
    ("test_cascade.py", "test_a_step_up_spends_from_the_same_wallet_as_the_deeper_analysis"): (
        "Daily paid-call cap"
    ),
    ("test_cascade.py", "test_a_pool_miss_past_the_cap_fails_instead_of_paying"): (
        "Daily paid-call cap"
    ),
    ("test_cascade.py", "test_an_unlimited_cap_never_refuses"): "Daily paid-call cap",
    ("test_cascade.py", "test_a_language_with_its_own_model_cannot_pay_past_the_off_switch"): (
        "Paid recovery"
    ),
    ("test_cascade.py", "test_an_unresolvable_paid_alias_does_not_spend_the_wallet"): (
        "Daily paid-call cap"
    ),
    ("test_cascade.py", "test_calls_today_rolls_over_in_utc_when_read"): ("Daily paid-call cap"),
}

_NORMALIZATION_TESTS = frozenset(
    {
        "test_normalize_submission_strips_the_lookup_shortcut",
        "test_normalize_submission_composes_accents",
        "test_plain_unit_drops_the_punctuation_a_shared_selection_carries",
        "test_plain_unit_keeps_the_punctuation_that_belongs_to_the_unit",
        "test_unit_wording_composes_an_accent_before_dropping_the_edge_marks",
        "test_sanitize_context_collapses_whitespace_and_control_chars",
        "test_sanitize_context_is_capped",
    },
)

LANGUAGES_TOML = """
[languages.en]
name       = "English"
deck       = "English::Vocabulary"
recordings = "En-us"
tts        = "piper"
tts_voice  = "en_US-lessac-medium"
script     = "latin"

[languages.de]
name       = "Deutsch"
deck       = "German::Vocabulary"
recordings = "De"
tts        = "piper"
tts_voice  = "de_DE-thorsten-medium"
script     = "latin"

[languages.sr]
name      = "Српски"
deck      = "Serbian::Vocabulary"
api_model = "gpt-fast"
tts       = "edge"
edge_tts_voice = "sr-RS-SophieNeural"
script    = "latin+cyrillic"
prompt_hints = "for nouns give gender and plural"
"""


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Run the browser suite last, keeping every file's own order.

    Playwright's sync API drives its own event loop on the main thread and keeps it
    running until the session ends. While it runs, anyio cannot start a loop beside it,
    so every ``anyio`` test collected after the first browser test would fail on the
    loop rather than on anything it asserts.
    """
    items.sort(key=lambda item: item.get_closest_marker("e2e") is not None)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _allure_behavior(request: pytest.FixtureRequest) -> None:
    """Give every Python test a product behavior; an unmapped new file is an error."""
    filename = Path(request.node.path).name
    test_name = getattr(request.node, "originalname", request.node.name)
    behavior = _BEHAVIOR_BY_TEST.get((filename, test_name))
    if behavior is None:
        behavior = _DEFAULT_BEHAVIOR_BY_FILE.get(filename)
    if behavior is None:
        pytest.fail(f"Allure taxonomy is missing for {filename}::{test_name}")

    epic, feature, default_story = behavior
    story = _STORY_BY_FILE_AND_TEST.get((filename, test_name), default_story)
    if filename == "test_wording.py" and test_name in _NORMALIZATION_TESTS:
        story = "Input normalization"

    allure.dynamic.epic(epic)
    allure.dynamic.feature(feature)
    if story is not None:
        allure.dynamic.story(story)


_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost", "0.0.0.0", "::", None})


@pytest.fixture(autouse=True)
def _no_outbound_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse any connection that leaves the machine, so the rule that no test talks to
    a provider, to AnkiWeb, to a wiki or to a voice service is enforced rather than
    remembered. Loopback stays open: the browser suite runs a real server on it."""
    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex
    getaddrinfo = socket.getaddrinfo

    def host_of(address: object) -> object:
        return address[0] if isinstance(address, tuple) else address

    def local(sock: socket.socket, address: object) -> bool:
        return sock.family == socket.AF_UNIX or host_of(address) in _LOOPBACK

    def guarded_connect(sock: socket.socket, address: object):
        if not local(sock, address):
            raise AssertionError(f"a test tried to connect to {address!r}")
        return connect(sock, address)

    def guarded_connect_ex(sock: socket.socket, address: object):
        if not local(sock, address):
            raise AssertionError(f"a test tried to connect to {address!r}")
        return connect_ex(sock, address)

    def guarded_getaddrinfo(host: object, *args: object, **kwargs: object):
        if host not in _LOOPBACK:
            raise AssertionError(f"a test tried to resolve {host!r}")
        return getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)


@pytest.fixture(autouse=True)
def _no_real_broker(monkeypatch: pytest.MonkeyPatch) -> None:
    # A real AsyncBroker would refresh llmbroker's curated pool over the network.
    monkeypatch.setattr("llmbroker.AsyncBroker", FakeBroker)


@pytest.fixture(autouse=True)
def _no_real_downloads(monkeypatch: pytest.MonkeyPatch) -> None:
    async def skip_downloads(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr("echo_words.api_languages.prepare_configured_voices", skip_downloads)
    monkeypatch.setattr("echo_words.api_languages.prepare_dictionaries", skip_downloads)


@pytest.fixture(autouse=True)
def _no_voice_kept_between_tests() -> Iterator[None]:
    # A loaded voice outlives the test that faked it, and the next test's fake would
    # never be asked for one.
    audio._VOICES.clear()
    yield
    audio._VOICES.clear()


@pytest.fixture(autouse=True)
def _no_ambient_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    # The suite must not inherit the developer's or the deploy box's ECHOWORDS_*.
    for name in [name for name in os.environ if name.startswith("ECHOWORDS_")]:
        monkeypatch.delenv(name)


@pytest.fixture(params=["chromium", "webkit"])
def each_engine_page(request: pytest.FixtureRequest, playwright: Playwright) -> Iterator[Page]:
    """The app is read in Safari, so a browser test whose outcome an engine can change
    runs in WebKit as well as in Chromium."""
    if request.param == "chromium":
        yield request.getfixturevalue("page")
        return
    browser = playwright.webkit.launch()
    try:
        yield browser.new_page()
    finally:
        browser.close()


@pytest.fixture
def recorded_imperatives():
    path = Path(__file__).parent / "data" / "imperatives_recorded.json"
    return json.loads(path.read_text(encoding="utf-8"))["answers"]


@pytest.fixture
def languages_file(tmp_path: Path) -> Path:
    path = tmp_path / "languages.toml"
    path.write_text(LANGUAGES_TOML, encoding="utf-8")
    return path


@pytest.fixture
def static_dir(tmp_path: Path) -> Path:
    path = tmp_path / "_static"
    path.mkdir()
    (path / "index.html").write_text("<!doctype html><title>echo-words</title>", encoding="utf-8")
    return path


@pytest.fixture
def settings(languages_file: Path, static_dir: Path, tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        languages_config=languages_file,
        data_dir=tmp_path / "data",
        static_dir=static_dir,
        anki_sync=False,
        provider_keys_file=tmp_path / "no-keys.env",
        # The fake pool's own model stands for the main one, so a lookup it answers is kept.
        reverse_pool_models=["pool-model"],
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def languages(languages_file: Path) -> dict[str, Language]:
    return load_languages(languages_file)
