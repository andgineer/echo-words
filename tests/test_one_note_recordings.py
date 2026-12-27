from dataclasses import replace

from one_note.fixtures import bare_shots, registered_shots, verdict_shots
from one_note.recordings import append, read, read_arms, read_attempts
from one_note.running import pending
from one_note.shots import prompt_fingerprint
from one_note_answers import text_answer, unit_answer


def test_append_only_answers_retain_the_first_terminal_prompt_attempt(tmp_path):
    out = tmp_path / "bench"
    canonical = next(shot for shot in verdict_shots() if shot.shot_id == "verdict:clauses:en:0")
    old = replace(canonical)
    old.prompt_hash = "archived"
    old.text = text_answer()
    old.answered_by = "old-provider"
    append(out, old)

    current = replace(canonical)
    current.prompt_hash = prompt_fingerprint(current)
    current.text = text_answer()
    current.answered_by = "first-current-provider"
    append(out, current)

    retry = replace(canonical)
    retry.prompt_hash = current.prompt_hash
    retry.text = current.text
    retry.answered_by = "latest-current-provider"
    append(out, retry)

    attempts = read_attempts(out)
    arms = read_arms(out, attempts)
    production = read(out, attempts)

    assert len(attempts) == 3
    assert [len(arm) for arm in arms] == [1, 1]
    assert arms[0][old.shot_id].answered_by == "old-provider"
    assert arms[1][current.shot_id].answered_by == "first-current-provider"
    assert production[current.shot_id].answered_by == "first-current-provider"


def test_current_selection_rejects_stale_fixture_metadata_and_prompt_hash(tmp_path):
    out = tmp_path / "bench"
    canonical = next(shot for shot in verdict_shots() if shot.shot_id == "verdict:clauses:en:0")

    stale_source = replace(canonical, source=canonical.source + " now")
    stale_source.prompt_hash = prompt_fingerprint(stale_source)
    stale_source.text = text_answer()
    stale_source.answered_by = "provider"
    append(out, stale_source)

    stale_expected = replace(canonical, expected_kind="unit")
    stale_expected.prompt_hash = prompt_fingerprint(canonical)
    stale_expected.text = text_answer()
    stale_expected.answered_by = "provider"
    append(out, stale_expected)

    stale_hash = replace(canonical, prompt_hash="stale-hash")
    stale_hash.text = text_answer()
    stale_hash.answered_by = "provider"
    append(out, stale_hash)

    assert canonical.shot_id not in read(out)


def test_later_lucky_attempt_cannot_wash_away_explicit_unit_wrong_branch(tmp_path):
    out = tmp_path / "bench"
    job = next(shot for shot in bare_shots() if shot.shot_id == "bare-en-bank")
    prompt_hash = prompt_fingerprint(job)
    wrong_branch = replace(
        job,
        prompt_hash=prompt_hash,
        answered_by="semantic-wrong-branch",
        text=text_answer(),
    )
    lucky_retry = replace(
        job,
        prompt_hash=prompt_hash,
        answered_by="lucky-retry",
        text=unit_answer("bank"),
    )
    append(out, wrong_branch)
    append(out, lucky_retry)

    attempts = read_attempts(out)
    current = read(out, attempts)
    arms = read_arms(out, attempts)
    selected = current[job.shot_id]

    assert selected.answered_by == "semantic-wrong-branch"
    assert selected.metrics["actual_kind"] == "text"
    assert selected.metrics["payload_valid"] is False
    assert selected.metrics["unit_intent_wrong_branch"] is True
    assert arms[0][job.shot_id].answered_by == "semantic-wrong-branch"
    assert pending([job], current, resume=True) == []


def test_an_answer_to_any_registered_fixture_is_read_back(tmp_path):
    shots = registered_shots()
    for shot in shots:
        shot.prompt_hash = prompt_fingerprint(shot)
        append(tmp_path, shot)

    assert len({shot.shot_id for shot in shots}) == len(shots)
    assert set(read(tmp_path)) == {shot.shot_id for shot in shots}
