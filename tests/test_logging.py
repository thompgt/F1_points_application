import json
import logging

from fastapi.testclient import TestClient

from log_config import JsonFormatter, TextFormatter, request_id_var


def _record(msg="hello", **extra):
    record = logging.LogRecord("f1_api.test", logging.WARNING, __file__, 1, msg, None, None)
    record.__dict__.update(extra)
    record.request_id = request_id_var.get()
    return record


def test_json_lines_carry_severity_request_id_and_extra_fields():
    token = request_id_var.set("abc123")
    try:
        line = JsonFormatter().format(_record(status=429, path="/api/chat"))
    finally:
        request_id_var.reset(token)
    entry = json.loads(line)
    assert entry["severity"] == "WARNING"
    assert entry["message"] == "hello"
    assert entry["request_id"] == "abc123"
    assert entry["status"] == 429 and entry["path"] == "/api/chat"


def test_text_lines_show_extra_fields_as_key_value_pairs():
    line = TextFormatter().format(_record(status=200))
    assert "hello" in line and "status=200" in line


def test_each_request_is_logged_once_with_its_fields(caplog):
    from main import app

    with caplog.at_level(logging.INFO, logger="f1_api"):
        response = TestClient(app).get("/api/points-systems", headers={"X-Request-ID": "trace-42"})

    assert response.headers["X-Request-ID"] == "trace-42"
    lines = [r for r in caplog.records if getattr(r, "path", None) == "/api/points-systems"]
    assert len(lines) == 1
    assert lines[0].status == 200
    assert lines[0].method == "GET"
    assert lines[0].request_id == "trace-42"


def test_a_request_id_that_is_not_an_id_is_replaced():
    from main import app

    response = TestClient(app).get("/api/points-systems", headers={"X-Request-ID": "bad id\nINJECTED"})
    assert response.headers["X-Request-ID"] != "bad id\nINJECTED"
    assert "\n" not in response.headers["X-Request-ID"]
