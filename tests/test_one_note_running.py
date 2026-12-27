import argparse
import asyncio
import json
from dataclasses import replace

import pytest
from fakes import FakeBroker, FakeDirectClient
from one_note.fixtures import deep_translation_shots, text_shots, verdict_shots
from one_note.metrics import score
from one_note.reports import report
from one_note.running import pending, run_deep_translation
from one_note.shots import prompt_fingerprint
from one_note_answers import unit_answer

from echo_words.config import settings as default_settings


def test_resume_retries_availability_and_parse_misses_for_verdicts():
    job = next(shot for shot in verdict_shots() if shot.shot_id == "verdict:clauses:en:0")
    unavailable = replace(job, prompt_hash=prompt_fingerprint(job))
    unavailable.metrics = {
        "answered": False,
        "payload_valid": False,
        "actual_kind": None,
    }

    assert pending([job], {job.shot_id: unavailable}, resume=True) == [job]

    invalid_json = score(
        replace(
            job,
            prompt_hash=prompt_fingerprint(job),
            text="analysis===CARD==={",
        ),
    )

    assert pending([job], {job.shot_id: invalid_json}, resume=True) == [job]


def test_resume_does_not_replace_a_usable_wrong_branch_with_a_lucky_retry():
    job = next(shot for shot in text_shots() if shot.shot_id == "text-en-0")
    wrong_branch = score(
        replace(
            job,
            prompt_hash=prompt_fingerprint(job),
            text=unit_answer("give up"),
        ),
    )

    assert wrong_branch.metrics["actual_kind"] == "unit"
    assert wrong_branch.metrics["semantic_payload_valid"] is True
    assert pending([job], {job.shot_id: wrong_branch}, resume=True) == []


def test_deep_translation_resume_and_report_require_the_recorded_model_profile(
    tmp_path,
    monkeypatch,
):
    configured = default_settings.model_copy(
        update={
            "detail_model": "gpt-mini",
            "detail_params": {"service_tier": "priority", "reasoning_effort": "low"},
        }
    )
    client = FakeDirectClient(["<p>Перевод.</p>"])
    monkeypatch.setattr("one_note.recordings.settings", configured)
    monkeypatch.setattr("one_note.running.settings", configured)
    monkeypatch.setattr("one_note.running.AsyncBroker", FakeBroker)
    monkeypatch.setattr("one_note.running.AsyncDirectClient", lambda **_: client)
    monkeypatch.setattr("one_note.running.load_keys", dict)
    args = argparse.Namespace(
        paid=configured.detail_model, resume=True, concurrency=1, pace=0, wait=1
    )

    asyncio.run(run_deep_translation(args, tmp_path))
    count = len(deep_translation_shots())
    assert len(client.calls) == count
    assert all(call["params"] == configured.detail_params for call in client.calls)
    asyncio.run(run_deep_translation(args, tmp_path))
    assert len(client.calls) == count
    report(tmp_path, "smoke")
    packet_path = tmp_path / "review-packet-deep-translation.json"
    original = packet_path.read_bytes()
    assert json.loads(original)["profile"]["params"] == configured.detail_params

    for changes in (
        {"detail_model": "gpt"},
        {"detail_params": {"reasoning_effort": "medium"}},
    ):
        settings = configured.model_copy(update=changes)
        monkeypatch.setattr("one_note.recordings.settings", settings)
        monkeypatch.setattr("one_note.running.settings", settings)
        args.paid = settings.detail_model
        with pytest.raises(SystemExit, match="Deep translation model profile differs"):
            asyncio.run(run_deep_translation(args, tmp_path))
        with pytest.raises(SystemExit, match="Deep translation model profile differs"):
            report(tmp_path, "smoke")
        assert len(client.calls) == count
        assert packet_path.read_bytes() == original

    monkeypatch.setattr("one_note.recordings.settings", configured)
    monkeypatch.setattr("one_note.running.settings", configured)
    args.paid = configured.detail_model
    (tmp_path / "deep-translation-profile.json").unlink()
    with pytest.raises(SystemExit, match="No Deep translation model profile"):
        asyncio.run(run_deep_translation(args, tmp_path))
    assert len(client.calls) == count
