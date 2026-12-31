"""Optional Telegram Bot API 9.4+ custom emoji ID mapping for inline buttons.

Populate any value with a Telegram custom emoji ID string (e.g. "5432109876543210987")
to display a custom emoji icon before the button label. Keep as None when using
standard Unicode emojis only (note: Telegram requires bot owner Premium or a
Fragment-linked bot username for custom emoji icons on inline buttons).
"""

CUSTOM_EMOJI_IDS: dict[str, str | None] = {
    "new_post": None,
    "channels": None,
    "queue": None,
    "language": None,
    "sources": None,
    "add": None,
    "remove": None,
    "delete": None,
    "confirm": None,
    "approve": None,
    "regenerate": None,
    "cancel": None,
    "post_now": None,
    "reschedule": None,
    "refresh": None,
    "back": None,
    "topic_tech": None,
    "topic_education": None,
    "topic_politics": None,
    "topic_drones": None,
    "topic_world": None,
    "topic_business": None,
    "topic_custom": None,
    "len_short": None,
    "len_medium": None,
    "len_long": None,
}
