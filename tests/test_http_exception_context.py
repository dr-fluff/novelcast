import asyncio

from fastapi import HTTPException
from starlette.requests import Request

from novelcast.api.errors import http_exception_handler


def test_http_exception_log_includes_client_and_verified_session_user(caplog):
    caplog.set_level("WARNING", logger="novelcast.api.errors")
    request = Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/reading-heartbeat",
            "raw_path": b"/api/reading-heartbeat",
            "query_string": b"",
            "headers": [],
            "server": ("localhost", 8000),
            "client": ("192.0.2.10", 12345),
            "state": {"user": None, "session_user_id": 42},
        }
    )

    asyncio.run(
        http_exception_handler(
            request,
            HTTPException(status_code=401, detail="Authentication required"),
        )
    )

    record = next(record for record in caplog.records if record.message == "HTTP exception occurred")
    assert record.extra_data["ip_address"] == "192.0.2.10"
    assert record.extra_data["user_id"] == 42
    assert record.extra_data["username"] is None
