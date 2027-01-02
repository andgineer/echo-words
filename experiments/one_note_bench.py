"""Production-flow bench for the answer contract, complete chips and four cards.

The calling actions ask the real free pool, or the paid tier with `--paid
<alias>`, which spends real money. The report uses production prompt
construction and answer parsing, combines the verdict matrix with downstream
text/unit checks, separates archived prompt generations, and separates
deterministic contracts from thresholded model quality. Provider availability
and exact-boundary diagnostics stay visible without being misreported as
semantic success or zero-tolerance product contracts.

Raw answers are append-only so scoring can be changed without buying them again.
The smoke tier is 62 calls, confirmation 132 and full 234, plus the second
judgements a run happens to need. A tier answered by a different tier of model
belongs in its own `--out`: answers are matched by prompt hash, which two tiers
share, so one directory would let them stand in for each other.

Run:
    uv run python experiments/one_note_bench.py run --tier smoke --resume \
      --wait 180 --pace 2 --concurrency 1 \
      --out experiments/.bench-one-note-post
    uv run python experiments/one_note_bench.py run-clicks --tier smoke --resume \
      --wait 300 --pace 2 --concurrency 1 \
      --out experiments/.bench-one-note-post
    uv run python experiments/one_note_bench.py run-corrections --tier smoke \
      --resume --out experiments/.bench-one-note-post
    uv run python experiments/one_note_bench.py report \
      --tier smoke --out experiments/.bench-one-note-post

For morphology recovery, ask the full tier including clicks and correction judgements.
Then run the dictionary checks on the same canonical answers before reporting. The
four German forms must yield four notes without the dictionary: the app refuses a form
whatever the dictionary says, so a confirmation is a diagnostic that reaches no gate and
no count of notes. Keep explicit positive judgements, usable articles and their
intersection separate. Require the sentence and tap to preserve auswählen. Preserve the
historical six negatives alongside the usage audit.
    uv run python experiments/one_note_bench.py run-recovery --tier full --resume \
      --out experiments/.bench-morphology

Refusal interpretations use 50 independent free-pool calls through the production
cascade with its normal time budget, plus batched headword checks. Every case assumes
an unresolved word or an explicit request. No article or judgement is regenerated.
    uv run python experiments/one_note_bench.py run-readings --resume \
      --out experiments/.bench-readings-single
    uv run python experiments/one_note_bench.py report --out experiments/.bench-readings-single

The reverse lookup is measured on its own, in its own `--out`: 68 reverse calls, the
Serbian article and judgement for four Russian words, and the second judgements
those answers happen to need. `report` screens whichever of the two a directory holds.
    uv run python experiments/one_note_bench.py run-reverse --resume \
      --wait 180 --pace 2 --concurrency 1 --out experiments/.bench-reverse
    uv run python experiments/one_note_bench.py report --out experiments/.bench-reverse

A chip whose carried text is nothing but its own wording, and typed submissions whose
branch the answer decides — formulas, expressions and other ready-made chunks with the
punctuation copied with them, formulas whose closing mark is their own, formulas without
punctuation, formulas whose own wording has a comma between its words, and clauses,
free combinations and word lists that stay text, some with such a comma — are measured
on demand and outside every tier. A chip is asked only by id, and so is the judgement a
tap asks beside it (`attestation-` and the chip's id); the typed set by `run-typed`,
60 calls, or any part of it by id. `report` screens each on its own wherever a
directory holds it, over the fixtures that directory asked.
    uv run python experiments/one_note_bench.py run-clicks --resume --pace 2 \
      --concurrency 1 --out experiments/.bench-whole-text-chip \
      --shot whole-chip-de-bis-gleich whole-chip-en-good-night whole-chip-sr-laku-noc
    uv run python experiments/one_note_bench.py run-typed --resume --pace 2 \
      --concurrency 1 --out experiments/.bench-typed
    uv run python experiments/one_note_bench.py report --out experiments/.bench-typed

Nouns carded in the form a learner memorises, article and all, beside controls that
must come back as typed, are measured on their own as well: 23 calls by `run-articles`, or any
of them by id. French and Spanish are asked as the editor would add them, outside the
configured three, to see the one rule reach an article language nobody tuned it on.
    uv run python experiments/one_note_bench.py run-articles --resume --pace 2 \
      --concurrency 1 --out experiments/.bench-citation-form-v2
    uv run python experiments/one_note_bench.py report --out experiments/.bench-citation-form-v2

Follow-up questions about a recorded entry are measured on their own too, in their own
`--out`: 6 calls, the second turn asked after the reply its first turn actually got.
    uv run python experiments/one_note_bench.py run-follow-up --resume --pace 2 \
      --concurrency 1 --out experiments/.bench-follow-up
    uv run python experiments/one_note_bench.py report --out experiments/.bench-follow-up

Sentence follow-up uses three recorded translations and five free calls, including a question about the paid article
and one following the reply that was actually received. Deep translation asks
the same three passages through the configured paid detail model and its parameters.
    uv run python experiments/one_note_bench.py run-sentence-follow-up --resume \
      --pace 2 --concurrency 1 --out experiments/.bench-sentence-follow-up
    uv run python experiments/one_note_bench.py report --out experiments/.bench-sentence-follow-up
    uv run python experiments/one_note_bench.py run-deep-translation --paid gpt-mini --resume \
      --pace 2 --concurrency 1 --out experiments/.bench-sentence-deep-translation-v2
    uv run python experiments/one_note_bench.py report --out experiments/.bench-sentence-deep-translation-v2
"""

import argparse
import asyncio
from pathlib import Path

from one_note.reports import report, show
from one_note.running import COMMANDS
from one_note.tier_cases import TIER_NAMES


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=[*COMMANDS, "report", "show"])
    parser.add_argument("--tier", choices=TIER_NAMES, default="smoke")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--pace", type=float, default=2.0)
    parser.add_argument("--wait", type=float, default=180.0)
    parser.add_argument("--shot", nargs="+", default=[])
    parser.add_argument("--out", default=str(Path(__file__).parent / ".bench-one-note"))
    parser.add_argument(
        "--paid",
        default="",
        help="paid catalog alias to measure instead of the free pool; spends real money",
    )
    args = parser.parse_args()
    out = Path(args.out)
    if args.action in COMMANDS:
        asyncio.run(COMMANDS[args.action](args, out))
    elif args.action == "report":
        report(out, args.tier)
    else:
        show(out, args.shot)


if __name__ == "__main__":
    main()
