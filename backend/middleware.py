"""Process-local request-size and rate limits for interactive endpoints."""
import os
import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse


class RequestLimitsMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, max_body_bytes=None, search_per_minute=None, chat_per_minute=None):
        super().__init__(app)
        self.max_body_bytes = max_body_bytes or int(os.getenv("MAX_REQUEST_BODY_BYTES", "32768"))
        self.limits = {
            "/search": search_per_minute or int(os.getenv("SEARCH_RATE_LIMIT_PER_MINUTE", "60")),
            "/chat": chat_per_minute or int(os.getenv("CHAT_RATE_LIMIT_PER_MINUTE", "20")),
            "/documents/upload": int(os.getenv("UPLOAD_RATE_LIMIT_PER_MINUTE", "10")),
        }
        self.requests = defaultdict(deque)

    async def dispatch(self, request, call_next):
        path = request.url.path
        rejection = self.check_request(
            path,
            request.client.host if request.client else "unknown",
            request.headers.get("content-length"),
        )
        if rejection:
            status, detail, headers = rejection
            return JSONResponse({"detail": detail}, status_code=status, headers=headers)
        return await call_next(request)

    def check_request(self, path, client_host, content_length):
        if path == "/chat/stream":
            path = "/chat"
        if path not in self.limits:
            return None
        key = (client_host or "unknown", path)
        now = time.monotonic()
        window = self.requests[key]
        while window and now - window[0] >= 60:
            window.popleft()
        if len(window) >= self.limits[path]:
            return 429, "Rate limit exceeded.", {"Retry-After": "60"}
        window.append(now)

        if content_length is not None:
            try:
                max_bytes = max(self.max_body_bytes, 10 * 1024 * 1024 + 65536) if path == "/documents/upload" else self.max_body_bytes
                if int(content_length) > max_bytes:
                    return 413, "Request body too large.", {}
            except ValueError:
                return 400, "Invalid Content-Length.", {}
        return None
