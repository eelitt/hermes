"""Owned tool names, before transport namespacing."""

READ_TOOLS = frozenset(
    {
        "search_web",
        "crypto_search",
        "crypto_quote",
        "crypto_profile",
        "equity_quote",
        "equity_profile",
        "equity_snapshot",
        "watchlist_list",
    }
)

WRITE_TOOLS = frozenset({"watchlist_add", "note_save", "export_markdown"})
