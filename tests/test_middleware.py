from backend.middleware import RequestLimitsMiddleware


def middleware(search_limit=10, chat_limit=10, max_body=100):
    return RequestLimitsMiddleware(
        app=lambda scope, receive, send: None,
        max_body_bytes=max_body,
        search_per_minute=search_limit,
        chat_per_minute=chat_limit,
    )


def test_declared_request_size_limit():
    limiter = middleware(max_body=32)
    assert limiter.check_request("/search", "client", "100") == (
        413, "Request body too large.", {}
    )


def test_rate_limit_is_per_route_and_client():
    limiter = middleware(search_limit=1, chat_limit=1)
    assert limiter.check_request("/search", "client", "10") is None
    assert limiter.check_request("/search", "client", "10") == (
        429, "Rate limit exceeded.", {"Retry-After": "60"}
    )
    assert limiter.check_request("/chat", "client", "10") is None
    assert limiter.check_request("/search", "other-client", "10") is None


def test_malformed_content_length_is_rejected():
    assert middleware().check_request("/chat", "client", "not-an-integer") == (
        400, "Invalid Content-Length.", {}
    )
