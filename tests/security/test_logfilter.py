"""uvicorn-Zugriffslog schreibt ?token=... nicht im Klartext."""
import logging


def test_redact_query():
    from nc.core.logfilter import redact
    assert redact("/api/v2/bridge/webhook?token=abc123&x=1") == "/api/v2/bridge/webhook?token=***&x=1"
    assert redact("/x?a=1&agent_token=geheim") == "/x?a=1&agent_token=***"
    assert redact("/api/v2/overview") == "/api/v2/overview"


def test_access_log_filter_after_uvicorn_config():
    import uvicorn
    from nc.core import logfilter
    uvicorn.Config(lambda *a: None)  # richtet die uvicorn-Logger ein (wie run.py)
    logfilter.install()
    logfilter.install()  # doppelt schadet nicht
    logger = logging.getLogger("uvicorn.access")
    assert sum(isinstance(f, logfilter.RedactQueryFilter) for f in logger.filters) == 1
    lines = []

    class Grab(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())
    h = Grab()
    logger.addHandler(h)
    try:
        logger.info('%s - "%s %s HTTP/%s" %d', "1.2.3.4:5", "POST", "/api/v2/bridge/webhook?token=s3cret", "1.1", 200)
    finally:
        logger.removeHandler(h)
    assert lines and "s3cret" not in lines[0] and "token=***" in lines[0]
