"""Bearer-token authentication and role authorization.

The six demo identities (who they are, which company, which role) are defined
here because they are not secret. The token VALUES are secret and come only
from environment variables (TOKEN_ALDER_FEED, ...). Company scope is always
taken from the authenticated identity, never from the request body.
"""

import hmac
import os
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

ROLE_FEED = "feed"
ROLE_OPERATIONS = "operations"
ROLE_FINANCE = "finance"

# Which document visibilities each reader role may see.
VISIBLE_TO_ROLE = {
    ROLE_OPERATIONS: ("operations",),
    ROLE_FINANCE: ("operations", "finance"),
}


@dataclass(frozen=True)
class Identity:
    name: str
    company_id: str
    role: str


# identity name -> (company, role). Env var holding the token: TOKEN_<NAME upper>.
IDENTITIES = {
    "alder_feed": ("alder", ROLE_FEED),
    "birch_feed": ("birch", ROLE_FEED),
    "alder_operations": ("alder", ROLE_OPERATIONS),
    "alder_finance": ("alder", ROLE_FINANCE),
    "birch_operations": ("birch", ROLE_OPERATIONS),
    "birch_finance": ("birch", ROLE_FINANCE),
}


def token_env_var(identity_name: str) -> str:
    return f"TOKEN_{identity_name.upper()}"


def load_token_map() -> dict[str, Identity]:
    """Build {token: Identity} from the environment. Fails fast on bad config."""
    token_map: dict[str, Identity] = {}
    for name, (company_id, role) in IDENTITIES.items():
        token = os.environ.get(token_env_var(name), "").strip()
        if len(token) < 24:
            raise RuntimeError(f"{token_env_var(name)} is missing or shorter than 24 characters")
        if token in token_map:
            raise RuntimeError(f"{token_env_var(name)} duplicates another identity's token")
        token_map[token] = Identity(name=name, company_id=company_id, role=role)
    return token_map


def find_identity(token_map: dict[str, Identity], presented: str) -> Identity | None:
    """Constant-time comparison against every configured token."""
    found = None
    for token, identity in token_map.items():
        if hmac.compare_digest(token.encode(), presented.encode()):
            found = identity
    return found


_bearer = HTTPBearer(auto_error=False)


def authenticate(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> Identity:
    """401 when the token is missing or unknown."""
    identity = None
    if credentials is not None and credentials.scheme.lower() == "bearer":
        identity = find_identity(request.app.state.token_map, credentials.credentials)
    if identity is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "unauthorized", "message": "Missing or invalid bearer token."},
            headers={"WWW-Authenticate": "Bearer"},
        )
    request.state.identity = identity  # used only for sanitized request logging
    return identity


def require_feed(identity: Identity = Depends(authenticate)) -> Identity:
    """403 unless the caller is a feed identity."""
    if identity.role != ROLE_FEED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": "forbidden", "message": "Only feed identities may ingest events."},
        )
    return identity


def require_reader(identity: Identity = Depends(authenticate)) -> Identity:
    """403 unless the caller is an operations or finance reader."""
    if identity.role not in VISIBLE_TO_ROLE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": "forbidden", "message": "Only reader identities may ask questions."},
        )
    return identity
