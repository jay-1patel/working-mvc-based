from starlette.responses import RedirectResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class SecurityHeadersMiddleware:
    """Pure ASGI middleware — avoids BaseHTTPMiddleware stream body drops."""

    def __init__(
        self,
        app: ASGIApp,
        content_security_policy: str = "default-src 'self'",
        force_https: bool = False,
        frame_options: str = "DENY",
        content_type_nosniff: bool = True,
        strict_transport_security: str = "max-age=31536000; includeSubDomains; preload",
        referrer_policy: str = "strict-origin-when-cross-origin",
        x_xss_protection: str = "1; mode=block",
        x_content_type_options: str = "nosniff",
        x_frame_options: str = "DENY",
    ) -> None:
        self.app = app
        self.force_https = force_https
        self.headers: dict[str, str] = {}

        if content_security_policy:
            self.headers["Content-Security-Policy"] = content_security_policy
        if strict_transport_security:
            self.headers["Strict-Transport-Security"] = strict_transport_security
        if referrer_policy:
            self.headers["Referrer-Policy"] = referrer_policy
        if x_xss_protection:
            self.headers["X-XSS-Protection"] = x_xss_protection
        if x_content_type_options or content_type_nosniff:
            self.headers["X-Content-Type-Options"] = x_content_type_options or "nosniff"
        if x_frame_options or frame_options:
            self.headers["X-Frame-Options"] = x_frame_options or frame_options

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if self.force_https and scope.get("scheme") == "http":
            # Build absolute URL for redirect.
            host = None
            for key, value in scope.get("headers") or []:
                if key == b"host":
                    host = value.decode("latin-1")
                    break
            path = scope.get("path") or "/"
            qs = scope.get("query_string") or b""
            target = f"https://{host or 'localhost'}{path}"
            if qs:
                target = f"{target}?{qs.decode('latin-1')}"
            response = RedirectResponse(target, status_code=307)
            await response(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                existing = {k.lower() for k, _ in headers}
                for key, value in self.headers.items():
                    raw_key = key.lower().encode("latin-1")
                    if raw_key not in existing:
                        headers.append((raw_key, value.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


__all__ = ["SecurityHeadersMiddleware"]
