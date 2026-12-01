"""服务端登记的 opaque Bearer Token 身份验证。"""

from hashlib import sha256
from hmac import compare_digest
from uuid import UUID


class AuthError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class AuthService:
    def __init__(self, tokens: dict[str, UUID]) -> None:
        self.tokens = tuple(tokens.items())

    def authenticate(self, token: str | None) -> UUID:
        if not self.tokens:
            raise AuthError("auth_not_configured")
        digest = sha256((token or "").encode()).hexdigest()
        for expected, owner_id in self.tokens:
            if compare_digest(digest, expected) and token:
                return owner_id
        raise AuthError("unauthenticated")
