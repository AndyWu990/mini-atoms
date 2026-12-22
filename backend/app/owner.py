"""Anonymous identity: the server mints an owner id and stores it in an HttpOnly cookie."""

import re
import uuid
from http.cookies import SimpleCookie

from fastapi import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

COOKIE_NAME = "owner_id"
MAX_AGE = 60 * 60 * 24 * 365
_VALID = re.compile(r"^[0-9a-f]{32}$")


class OwnerMiddleware:
    """Pure ASGI middleware (BaseHTTPMiddleware is avoided because it interferes with SSE)."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        cookie = SimpleCookie(headers.get("cookie", ""))
        owner_id = cookie[COOKIE_NAME].value if COOKIE_NAME in cookie else ""
        is_new = not _VALID.match(owner_id)
        if is_new:
            owner_id = uuid.uuid4().hex
        scope.setdefault("state", {})["owner_id"] = owner_id

        secure = headers.get("x-forwarded-proto", scope.get("scheme", "http")) == "https"

        async def send_with_cookie(message: Message) -> None:
            if is_new and message["type"] == "http.response.start":
                value = (
                    f"{COOKIE_NAME}={owner_id}; Path=/; Max-Age={MAX_AGE}; HttpOnly; SameSite=Lax"
                )
                if secure:
                    value += "; Secure"
                message.setdefault("headers", []).append((b"set-cookie", value.encode("latin-1")))
            await send(message)

        await self.app(scope, receive, send_with_cookie)


def get_owner_id(request: Request) -> str:
    return request.state.owner_id
