"""The parts every review packet shares."""

import json
from pathlib import Path

from one_note.shots import Shot


def _extra_packet(tier: str, rows: dict[str, Shot], expected_ids: frozenset[str], items: list) -> dict:
    return {
        "screen": {},
        "tier": tier,
        "prompt_status": (
            "pending_semantic_review" if expected_ids <= set(rows) else "unmeasured"
        ),
        "semantic_review_required": True,
        "acceptance_instruction": (
            "A fresh agent must semantically review every concrete item and record "
            "the prompt-bound decision in a checked-in decision spec before acceptance."
        ),
        "items": items,
    }


def _write_extra_packet(out: Path, name: str, packet: dict[str, object]) -> None:
    path = out / f"review-packet-{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nreview packet: {path}")
    print("AUTOMATED SCREEN ONLY — semantic acceptance is not auto-proven.\n")


def _review_item(
    shot: Shot,
    categories: set[str],
    *,
    expected: dict[str, object],
    actual: dict[str, object],
) -> dict[str, object]:
    return {
        "fixture_id": shot.shot_id,
        "categories": sorted(categories),
        "input": {
            "language": shot.lang,
            "submitted": shot.source,
            "context": shot.context,
        },
        "expected": expected,
        "actual": actual,
        "raw_evidence": {"error": shot.error, "answer": shot.text},
    }
