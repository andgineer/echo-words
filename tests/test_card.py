from echo_words.card import joined_translations


def test_translations_are_parted_by_semicolons_only_where_one_holds_a_comma():
    assert joined_translations(["банк", "берег"]) == "банк, берег"
    assert joined_translations(["нет, спасибо", "спасибо, не надо"]) == (
        "нет, спасибо; спасибо, не надо"
    )
    assert joined_translations(["взаимно", "спасибо, и вам того же"]) == (
        "взаимно; спасибо, и вам того же"
    )
