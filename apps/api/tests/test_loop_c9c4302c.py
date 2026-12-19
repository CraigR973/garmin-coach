import io
import logging

from src.logging_config import configure_logging

RELAY_URL = "https://script.google.com/macros/s/made-up-id/exec"
REDIRECT_URL = "https://script.googleusercontent.com/macros/echo?user_content_key=made-up"
OTHER_URL = "https://api.open-meteo.com/v1/forecast"


def _logged(*urls: str) -> str:
    original_handlers = logging.getLogger().handlers
    try:
        configure_logging()
        root = logging.getLogger()
        stream = io.StringIO()
        root.handlers[0].setStream(stream)
        client_log = logging.getLogger("httpx")
        for url in urls:
            client_log.info("%s %s", "POST", url)
        return stream.getvalue()
    finally:
        logging.getLogger().handlers = original_handlers


def test_relay_request_lines_are_not_logged() -> None:
    output = _logged(RELAY_URL, REDIRECT_URL)
    assert "made-up-id" not in output
    assert "made-up" not in output
    assert "script.google" not in output


def test_other_request_lines_are_still_logged() -> None:
    output = _logged(OTHER_URL)
    assert "api.open-meteo.com" in output
