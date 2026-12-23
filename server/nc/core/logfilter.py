"""Logfilter: Geheimnisse aus Zugriffslogs entfernen.

Der Bridge-Webhook nimmt sein Token auch als ``?token=...`` an. uvicorn schreibt
den vollständigen Pfad samt Query ins Zugriffslog - der Filter ersetzt den Wert
durch ``***``.
"""
from __future__ import annotations

import logging
import re

_SECRET_QUERY_RE = re.compile(r"((?:^|[?&;])[A-Za-z_]*(?:token|password|passwort|secret|key)=)[^&;\s\"]*",
                              re.IGNORECASE)


def redact(text: str) -> str:
    return _SECRET_QUERY_RE.sub(r"\1***", text)


class RedactQueryFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        elif isinstance(record.msg, str):
            record.msg = redact(record.msg)
        return True


def install(logger_name: str = "uvicorn.access") -> None:
    """Hängt den Filter einmalig an den Logger (nach uvicorns Log-Konfiguration aufrufen)."""
    logger = logging.getLogger(logger_name)
    if not any(isinstance(f, RedactQueryFilter) for f in logger.filters):
        logger.addFilter(RedactQueryFilter())
