# False refusal of the German imperative “Wähl”

**Open.** The reader reported this failure. The proposed prompt change has
yet to be tested.

## Reproduce and check the expected result

Select German and submit `Wähl` alone for a card. The reported response was
“«Wähl» — модель не подтверждает такое слово. Карточка не создана.”
The reader also reports that the app expects `Wähle`. Try that spelling
separately as a control. The refusal message itself suggests no correction.

[Duden lists both forms](https://www.duden.de/konjugation/waehlen) as the
singular imperative of `wählen`. Either spelling should yield an analysis and
a note headed `wählen`, with the change of form treated as morphology. Neither
needs a spelling correction. This follows the [rules for inflections and
spelling](../functional-description.md).

In [Deutsche Welle’s exercise](https://static.dw.com/downloads/62995122/nicos-weg-b1-e15-l4-lehrerhandreichung-und-uebungen.pdf#page=2),
“Wähl alle richtigen Lösungen aus.” illustrates the short form in context.
Here the separated `aus` belongs to [`auswählen`](https://www.duden.de/konjugation/auswaehlen).
The sentence is running text. Its `Wähl aus` combination should lead to
`auswählen`. Bare `Wähl` supplies no such prefix.

## Where the refusal comes from

For a single word, `attestation.py` asks the free pool whether speakers use
the submitted wording, in parallel with the article. In `answering.py`, a
negative judgement can suppress even a correct article. A morphology result
does not override it. A declared typo triggers a separate check of the
correction. A missing verdict alone cannot cause this refusal. The browser
shows the quoted message for an `unattested` card request.

On this path the judge must have refused `Wähl`. Without the original model
replies we cannot tell why, how the article classified it or whether the
judge also refused a proposed correction. The question’s emphasis on exact
wording may have led the judge to overlook a valid short imperative. Check
the article and each verdict separately in the experiment.

## First experiment

Change only the standalone attestation prompt in `src/echo_words/prompt.py`.
Ask the judge to consider genuine inflected forms, including short imperatives
and sentence-initial capitals, when deciding whether speakers use the exact
wording. A plausible formation or a real underlying lemma alone is insufficient.
Keep the coinage guard, correction policy and article prompt intact. Avoid
word lists, suffix repairs and automatic acceptance based on the article.

1. Before spending quota, register paired article and judgement cases for
   `Wähl`, `wähl`, `Wähle` and another verified short imperative in
   `experiments/one_note_bench.py`. Score these separately from rare and
   ordinary words. Require an explicit positive verdict, the correct lemma
   and a cardable answer without a typo for each. Check the sentence and
   combination separately from the bare word.
2. Keep existing gates and controls for real words, typos, corrections and
   coinages. Interpret historical labels with the [usage audit](../decision-jev-attestation.md).
   Three supposed coinages have documented uses. Review any newly accepted
   inventions before recommending a change.
3. Run one planned free-pool tier covering those checks under
   [AGENTS.md](../../AGENTS.md). Check provider availability first. Have a
   fresh agent review every item in the review packet, including the verdicts
   and actual card headings. Record the evidence and decision in
   [the LLM decision](../decision-llm-backend.md).
4. Cover the prompt and scoring with tests and replay recorded answers in
   the pipeline tests. Run `uv run inv pre` then `uv run inv test`, including
   the frontend. Retire this plan once the measured fix lands.
