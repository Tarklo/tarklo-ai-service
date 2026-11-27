import hmac
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status

from app.config import Settings, get_settings


def require_internal_token(
    settings: Annotated[Settings, Depends(get_settings)],
    x_internal_token: Annotated[str | None, Header()] = None,
) -> None:
    """Only tarklo-server may call this service; it sends the shared INTERNAL_TOKEN."""
    expected = settings.internal_token
    if not expected:
        if settings.env == "development":
            return
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "INTERNAL_TOKEN is not set")
    if not x_internal_token or not hmac.compare_digest(x_internal_token, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid internal token")
