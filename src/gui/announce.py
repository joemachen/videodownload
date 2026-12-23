"""Speak a message through the user's screen reader, if one is running."""

from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent


def announce(widget, text: str, urgent: bool = False) -> None:
    if not QAccessible.isActive():
        return
    event = QAccessibleAnnouncementEvent(widget, text)
    level = QAccessible.AnnouncementPoliteness
    event.setPoliteness(level.Assertive if urgent else level.Polite)
    QAccessible.updateAccessibility(event)
