import pytest

from echo_words.history import Answer, Entry, History


def test_history_evicts_its_oldest_entry_at_its_bound():
    history = History(limit=2)
    for number in range(3):
        history.add(Entry(str(number), "en", f"word-{number}"))

    assert [item["entry_id"] for item in history.recent()] == ["2", "1"]


def test_history_bounds_each_language_on_its_own():
    history = History(limit=2)
    for entry_id, lang in [("sr-0", "sr"), ("en-0", "en"), ("en-1", "en"), ("en-2", "en")]:
        history.add(Entry(entry_id, lang, entry_id))

    assert [item["entry_id"] for item in history.recent()] == ["en-2", "en-1", "sr-0"]


def test_history_keeps_an_entry_until_the_last_of_its_work_has_ended():
    history = History(limit=1)
    finished = Entry("first", "en", "first")
    finished.answer.action = "added"
    history.add(finished)
    history.begin_work("first")
    history.begin_work("first")
    history.add(Entry("second", "en", "second"))
    history.begin_work("second")

    assert [item["entry_id"] for item in history.recent()] == ["second", "first"]

    history.end_work("first")
    assert [item["entry_id"] for item in history.recent()] == ["second", "first"]
    history.end_work("first")
    assert [item["entry_id"] for item in history.recent()] == ["second"]


def test_an_entry_outlives_its_own_arrival_in_a_history_that_is_all_at_work():
    history = History(limit=1)
    history.add(Entry("first", "en", "first"))
    history.begin_work("first")
    history.add(Entry("second", "en", "second"))

    assert history.get("second") is not None


def test_history_updates_an_entry_in_place_instead_of_appending():
    history = History(limit=2)
    entry = Entry("one", "en", "word")
    history.add(entry)
    entry.answer.text = "partial"
    history.add(entry)

    assert history.recent() == [entry.public()]
    assert history.recent()[0]["status"] == "pending"
    assert history.recent()[0]["text"] == "partial"


def test_public_history_carries_answer_and_segment_kinds_with_each_chip_context():
    entry = Entry("one", "en", "The bank opens.")
    entry.answer.shape = "text"
    entry.answer.segment_kind = "text"
    entry.answer.segments = [
        {
            "label": "bank",
            "surface": "",
            "reason": "",
            "context": "The bank opens.",
        },
    ]

    public = entry.public()

    assert public["shape"] == "text"
    assert public["segment_kind"] == "text"
    assert public["segments"][0]["context"] == "The bank opens."
    assert "context_dropped" not in public
    assert "segments_are_senses" not in public


def test_public_history_carries_what_a_reverse_lookup_changed():
    entry = Entry("one", "en", "table", typed_word="сотл", read_as="стол")
    entry.answer.reverse_offered = True
    entry.answer.foreign_language = "fr"
    entry.answer.segment_kind = "equivalents"
    entry.answer.segments = [{"label": "desk", "surface": "", "reason": "", "context": "A desk."}]

    public = entry.public()

    assert (public["word"], public["typed_word"], public["read_as"]) == ("table", "сотл", "стол")
    assert (public["reverse_offered"], public["foreign_language"]) == (True, "fr")
    assert public["segment_kind"] == "equivalents"


def test_an_ordinary_entry_carries_none_of_it():
    public = Entry("one", "en", "table").public()

    assert (public["typed_word"], public["read_as"]) == (None, None)
    assert (public["reverse_offered"], public["foreign_language"]) == (False, None)


@pytest.mark.parametrize("fresh", [lambda _answer: Answer(), Answer.rebuilding])
def test_a_new_run_withdraws_the_offers_and_keeps_what_the_entry_is_about(fresh):
    entry = Entry("one", "sr", "grad", typed_word="город", read_as="город")
    entry.answer.reverse_offered = True
    entry.answer.foreign_language = "fr"

    entry.answer = fresh(entry.answer)

    assert (entry.answer.reverse_offered, entry.answer.foreign_language) == (False, None)
    assert (entry.typed_word, entry.read_as) == ("город", "город")
