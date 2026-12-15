import json
import uuid
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, status

from app.api.deps import DB
from app.services import repositories

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

MAX_BODY_BYTES = 5 * 1024 * 1024  # GitHub's own limit is 25 MB; ordinary events are tiny.


async def read_limited_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Payload too large")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Payload too large")
    return body


@router.post("/github/{repository_id}", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook(
    repository_id: uuid.UUID,
    request: Request,
    db: DB,
    x_github_event: Annotated[str | None, Header()] = None,
    x_hub_signature_256: Annotated[str | None, Header()] = None,
):
    """Receives GitHub deliveries. Authenticated only by the HMAC signature, not by a login."""
    body = await read_limited_body(request)
    try:
        repo = repositories.verify_signature(db, repository_id, body, x_hub_signature_256)
    except repositories.InvalidSignature:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid signature") from None
    try:
        payload = json.loads(body)
        result = repositories.handle_event(db, repo, x_github_event or "", payload)
        db.commit()
    except (ValueError, KeyError, TypeError, AttributeError):
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Malformed payload") from None
    return {"result": result}
