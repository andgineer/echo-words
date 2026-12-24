# A refused rating must not cost the reader the answer

**Status:** not started. Waits for the first llmbroker release after 1.13.3 in which rating
a result raises `UnknownCallError` when its call record was never acknowledged; raise the
`llmbroker` floor in `pyproject.toml` and `uv.lock` to that release in the same change.

## What changes in llmbroker

llmbroker delivers a pool answer even when its journal could not record the call. Rating
that answer through its own handle or result raises `llmbroker.UnknownCallError`, before
the rating is written and before the model's quality moves. A handle whose answer has not
ended still raises `ValueError`, and a rating write that fails still raises the store's own
error.

## Why it matters here

`UnknownCallError` is an `LLMBrokerError`, not an `LLMRequestError`, so nothing maps it to
`BackendError`. Every rating is awaited on the path that delivers the answer:

- `Completion.record_quality` in `src/echo_words/backend.py`, the one place every rating
  passes: it rates either the open `PoolStream` or, after a replacement or `another()`,
  the library's result directly;
- its callers: `_next_pool_answer`, the unreadable-payload branch, and the word,
  reverse-lookup and attestation paths in `src/echo_words/pipeline.py`.

A refusal there escapes to the queue worker, which logs an unexpected failure and fails
the word, although the complete answer is in hand. The store's own error on a failed
rating write takes the same route today.

## Work

1. In `Completion.record_quality`, catch `UnknownCallError` and log one informational
   line: the answer stands unrated. Catch any other failure of the rating write there too
   and log it with its traceback. Let `ValueError` through: rating an unfinished answer is
   a defect of this app, not of the journal.
2. In `tests/test_backend.py`, cover a pool handle and a replacement whose rating raises
   `UnknownCallError`, and one whose rating raises `OSError`: the completion keeps its text and model name and
   the call returns normally. Cover `ValueError` still propagating.
3. In `tests/test_pipeline.py`, cover one word whose rating is refused: the entry finishes
   with its answer and its card, not as failed.
4. State in `spec/decision-llm-backend.md` that a rating is best effort and never decides
   whether an answer is shown, then delete this plan.
