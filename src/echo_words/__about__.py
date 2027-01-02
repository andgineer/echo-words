from echo_words.version import __version__

# Wikimedia refuses every request whose agent gives no way to reach the operator,
# httpx's default among them.
USER_AGENT = f"echo-words/{__version__} (https://github.com/andgineer/echo-words)"
