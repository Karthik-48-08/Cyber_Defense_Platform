"""Validate SOC sessions at Gateway so role changes and revocation take effect."""
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ValidationError

from app.config import get_settings

COOKIE = "aegis_soc_session"


class Actor(BaseModel):
    id: UUID
    username: str
    role: str
    must_change_password: bool


async def current_actor(request: Request) -> Actor:
    settings = get_settings()
    bearer = request.headers.get("Authorization")
    if bearer is None:
        token = request.cookies.get(COOKIE)
        if token:
            if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("Origin") not in {
                origin.strip() for origin in settings.soc_session_origins.split(",")
            }:
                raise HTTPException(403, "SOC session origin rejected")
            bearer = f"Bearer {token}"
    if not bearer or not bearer.startswith("Bearer "):
        raise HTTPException(401, "Sign in to the SOC", headers={"WWW-Authenticate": "Bearer"})
    try:
        async with httpx.AsyncClient(timeout=4, trust_env=False) as client:
            result = await client.get(settings.gateway_url.rstrip("/") + "/api/v1/auth/me",
                                      headers={"Authorization": bearer})
        if result.status_code in {401, 403}:
            raise HTTPException(401, "SOC session is invalid or expired")
        result.raise_for_status()
        actor = Actor.model_validate(result.json())
    except (httpx.HTTPError, ValidationError, ValueError):
        raise HTTPException(503, "SOC authentication is unavailable") from None
    if actor.must_change_password:
        raise HTTPException(403, "Change your password before using SOC controls")
    return actor


async def analyst(actor: Annotated[Actor, Depends(current_actor)]) -> Actor:
    if actor.role not in {"soc_analyst", "threat_hunter", "soc_lead", "admin"}:
        raise HTTPException(403, "SOC analyst access required")
    return actor


async def reviewer(actor: Annotated[Actor, Depends(current_actor)]) -> Actor:
    if actor.role not in {"soc_lead", "admin"}:
        raise HTTPException(403, "SOC reviewer access required")
    return actor
