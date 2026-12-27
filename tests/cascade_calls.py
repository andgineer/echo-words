"""Driving one answer out of the real cascade, for the tests of its steps."""

from echo_words.cascade import Cascade
from echo_words.languages import Language


class ResetHook:
    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self) -> None:
        self.calls += 1


async def drain(stream) -> list[str]:
    return [delta async for delta in stream]


async def run(cascade: Cascade, language: Language, on_reset=None) -> list[str]:
    return await drain(cascade.stream_completion("prompt", language, on_reset=on_reset))
