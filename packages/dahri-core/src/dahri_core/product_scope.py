"""Paused until an explicit release review. Never rewrite saved preferences."""

SCREENSHOTS = False
SYSTEM_CHANGES = False


def paused_topic(topic: str | None) -> bool:
    return not SCREENSHOTS and topic in ("screenshots_pending", "screenshots_last_open")
