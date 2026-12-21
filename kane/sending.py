"""What a channel answers when asked to send one message."""
from __future__ import annotations


class Sent(tuple):
    """(status, provider_message_id), as the channels have always returned, plus .retry for a failed send:
    a number = wait that many seconds before trying again (Telegram's retry_after), False = trying again can't
    help (the address is wrong, the seller blocked the bot), None = try again after the usual wait."""

    retry: float | bool | None

    def __new__(cls, status: str, provider_id: str | None = None, retry: float | bool | None = None):
        self = super().__new__(cls, (status, provider_id))
        self.retry = retry
        return self


def failed_http(status_code: int, retry_after: float | None = None) -> Sent:
    """A refused send. 429 and 5xx pass; any other 4xx will be refused again."""
    if status_code == 429:
        return Sent("failed", None, retry_after)
    return Sent("failed", None, None if status_code >= 500 or status_code == 408 else False)
