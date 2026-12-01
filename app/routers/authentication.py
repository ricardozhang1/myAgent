"""HTTP Bearer 参数接入与认证错误表达。"""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.dependencies import get_auth_service
from app.services.auth_service import AuthError, AuthService

bearer = HTTPBearer(auto_error=False, scheme_name="BearerAuth")


def authenticated_caller(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
    service: Annotated[AuthService, Depends(get_auth_service)],
) -> UUID:
    try:
        return service.authenticate(credentials.credentials if credentials else None)
    except AuthError as error:
        if error.code == "auth_not_configured":
            raise HTTPException(
                503, detail={"code": error.code, "message": "请配置调用者认证。"}
            ) from None
        raise HTTPException(
            401,
            detail={"code": "unauthenticated", "message": "需要有效的 Bearer Token。"},
            headers={"WWW-Authenticate": "Bearer"},
        ) from None


Caller = Annotated[UUID, Depends(authenticated_caller)]
