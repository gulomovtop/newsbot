"""FSM state definitions for all interactive bot flows."""

from aiogram.fsm.state import State, StatesGroup


class AddChannelState(StatesGroup):
    """Adding a Telegram channel by forward or username."""

    waiting_for_channel = State()


class AddSourceState(StatesGroup):
    """Adding an RSS source with category and feed URL."""

    waiting_for_category = State()
    waiting_for_custom_category = State()
    waiting_for_rss_url = State()


class QueueRescheduleState(StatesGroup):
    """Rescheduling a pending queued post."""

    waiting_for_time = State()


class NewPostState(StatesGroup):
    """Multi-step AI news generation and scheduling wizard."""

    selecting_channel = State()
    confirming_language = State()
    selecting_topic = State()
    entering_custom_topic = State()
    selecting_length = State()
    selecting_count = State()
    reviewing_draft = State()
    entering_schedule_time = State()
