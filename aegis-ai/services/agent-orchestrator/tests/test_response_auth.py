from unittest.mock import AsyncMock
from uuid import UUID

import httpx
import pytest
from fastapi import FastAPI

from app.api.routes import router
from app.auth import Actor, current_actor
from app.database import get_db


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path,body", [
    ("PATCH", "approve", {"approved_by": "fake reviewer"}),
    ("PATCH", "reject", {}),
    ("POST", "execute", None),
])
async def test_response_mutation_requires_verified_session_before_query(method, path, body):
    app = FastAPI()
    app.include_router(router)
    db = AsyncMock()
    app.dependency_overrides[get_db] = lambda: db
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.request(method, f"/api/v1/tasks/{UUID(int=1)}/{path}", json=body)
        assert response.status_code == 401
        app.dependency_overrides[current_actor] = lambda: Actor(id=UUID(int=2), username="analyst", role="soc_analyst",
                                                               must_change_password=False)
        response = await client.request(method, f"/api/v1/tasks/{UUID(int=1)}/{path}", json=body)
        assert response.status_code == 403
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_cross_origin_cookie_is_rejected_without_gateway_lookup():
    app = FastAPI()
    app.include_router(router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                 cookies={"aegis_soc_session": "test"}) as client:
        response = await client.patch(f"/api/v1/tasks/{UUID(int=1)}/approve",
                                      headers={"Origin": "http://localhost:19999"}, json={})
    assert response.status_code == 403
