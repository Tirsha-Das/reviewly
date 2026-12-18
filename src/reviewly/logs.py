"""Structured logging: one JSON object per line, with secrets scrubbed before it is written.

JSON lines can be searched and filtered (`docker compose logs worker | jq`), and any
`extra={...}` fields a log call passes (repo, tokens, latency) become keys of the object.
"""

import json
import logging
import re
from collections.abc import Iterable

# Attributes every LogRecord has; anything else on a record came from `extra=` and is logged.
_STANDARD = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {"message", "asctime"}
# GitHub tokens, Authorization headers and PEM private keys, in case one reaches a message.
_SECRET_PATTERN = re.compile(
    r"gh[pousr]_[A-Za-z0-9]{20,}|(?:Bearer|Basic) [A-Za-z0-9._~+/=-]+"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
)
REDACTED = "[redacted]"


class JsonFormatter(logging.Formatter):
    """Formats a record as one JSON line and replaces known secrets with [redacted]."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        """secrets: exact strings (webhook secret, LLM key) to scrub on top of the patterns."""
        super().__init__()
        self.secrets = [s for s in secrets if s]

    def format(self, record: logging.LogRecord) -> str:
        """The record as a JSON object: time, level, logger, message, extras, exception."""
        entry = {
            "time": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        entry |= {k: v for k, v in record.__dict__.items() if k not in _STANDARD}
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return self.redact(json.dumps(entry, default=str))

    def redact(self, text: str) -> str:
        """text with every secret replaced by [redacted]."""
        for secret in self.secrets:
            text = text.replace(secret, REDACTED)
        return _SECRET_PATTERN.sub(REDACTED, text)


# Loggers that uvicorn and arq give their own plain-text handlers when they start.
_SERVER_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access", "arq")


def setup_logging(secrets: Iterable[str] = ()) -> None:
    """Send every log record, ours and the libraries', to stderr as redacted JSON lines."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter(secrets))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    for name in _SERVER_LOGGERS:  # route them through the JSON handler too, once each
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
