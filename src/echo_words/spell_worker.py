"""Ask Hunspell about one word in a process of its own, run as a script.

The binding holds the interpreter lock while it loads a dictionary and while it suggests,
and neither can be interrupted, so a thread would still stop the event loop.
"""

import json
import sys

from hunspell import Hunspell  # pyrefly: ignore[missing-import] - compiled, no type metadata.


def suggest(word: str, directory: str, names: list[str]) -> list[list[str]]:
    found = []
    for name in names:
        dictionary = Hunspell(name, hunspell_data_dir=directory, system_encoding="UTF-8")
        try:
            found.append(list(dictionary.suggest(word)))
        except UnicodeEncodeError:
            # Some dictionaries use an 8-bit alphabet without every letter a reader can type.
            found.append([])
    return found


if __name__ == "__main__":
    json.dump(suggest(**json.load(sys.stdin)), sys.stdout)
