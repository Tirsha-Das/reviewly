import json
import logging

from reviewly.logs import JsonFormatter


def record(msg: str, **extra) -> logging.LogRecord:
    rec = logging.LogRecord("reviewly.test", logging.INFO, "x.py", 1, msg, None, None)
    rec.__dict__.update(extra)
    return rec


def test_json_line_with_extra_fields() -> None:
    line = JsonFormatter().format(record("Reviewed PR", repo="octo/playground", tokens=42))
    entry = json.loads(line)
    assert (entry["level"], entry["logger"], entry["message"]) == (
        "INFO",
        "reviewly.test",
        "Reviewed PR",
    )
    assert (entry["repo"], entry["tokens"]) == ("octo/playground", 42)


def test_secrets_are_redacted() -> None:
    formatter = JsonFormatter(secrets=["my-llm-key"])
    token = "ghs_" + "a" * 36
    line = formatter.format(record(f"key my-llm-key token {token} header Bearer abc.def"))
    message = json.loads(line)["message"]
    assert "my-llm-key" not in message and token not in message and "abc.def" not in message
    assert message.count("[redacted]") == 3
