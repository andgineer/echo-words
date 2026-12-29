# False refusal of the German imperative “Wähl”

**Open.** The first prompt experiment reproduced the refusal. Its wording
is rejected. A second free-pool tier requires the operator’s decision.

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
judge also refused a proposed correction. The measured case below shows one way the refusal can arise.

## First experiment and next decision

Commit `b6bee46bf` contains the rejected standalone question and the full-tier
fixtures. The recorded answers and independent review packet are in
`experiments/.bench-imperative/` locally. The [measurement and decision](../decision-llm-backend.md#german-short-imperatives)
explain why the production question stays unchanged. The bench and pipeline
tests replay the observed failure.

Before spending more quota, agree with the operator on a second experiment.
Keep the four paired cases (`Wähl`, `wähl`, `Wähle`, `Hol`). Each needs an
explicit positive verdict and a cardable article under the correct lemma
without a typo. Check the sentence and combination separately. Preserve the
coinage guard and the correction policy. Interpret historical negatives with
the [usage audit](../decision-jev-attestation.md). Retire this plan only once
a measured fix lands.
