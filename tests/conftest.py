import os
import tempfile
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

# Configure isolated test environment BEFORE importing app modules
_tmp_dir = tempfile.mkdtemp(prefix="aponbazar_test_")
os.environ["APP_ENV"] = "test"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_tmp_dir}/test.db"
os.environ["MEDIA_LOCAL_DIR"] = f"{_tmp_dir}/media"
os.environ["SMS_PROVIDER"] = "sandbox"
os.environ["SEARCH_ENGINE"] = "local"

from app.core.config import get_settings
from app.core.database import Base, dispose_engine, get_engine, get_session_factory
from app.core.rate_limit import rate_limiter
from app.core.storage import LocalStorageBackend, reset_storage
from app.main import app
from app.modules.auth.models import Role, User, UserRole
from app.modules.auth.service import ensure_default_roles
from app.modules.search.adapters import LocalSearchAdapter
from app.modules.search.service import reset_search_adapter
from scripts.seed import seed_all

get_settings.cache_clear()


@pytest_asyncio.fixture(autouse=True)
async def _clean_db() -> AsyncGenerator[None, None]:
    rate_limiter.reset()
    reset_search_adapter(LocalSearchAdapter())
    reset_storage(LocalStorageBackend(f"{_tmp_dir}/media", "/media"))

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    async with get_session_factory()() as db:
        await ensure_default_roles(db)
        await seed_all(db)
    yield
    await dispose_engine()


@pytest_asyncio.fixture
async def db() -> AsyncGenerator[AsyncSession, None]:
    async with get_session_factory()() as session:
        yield session


@pytest_asyncio.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def register_and_get_headers(
    client: AsyncClient,
    *,
    full_name: str = "Rahim Uddin",
    email: str = "rahim@example.com",
    phone: str = "01700000001",
    password: str = "StrongPass123!",
) -> tuple[dict[str, str], dict]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "full_name": full_name,
            "email": email,
            "phone": phone,
            "password": password,
            "preferred_lang": "bn",
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()["data"]
    return {"Authorization": f"Bearer {data['access_token']}"}, data


async def grant_role(db: AsyncSession, user_id: str, role_code: str) -> None:
    role = await db.scalar(select(Role).where(Role.code == role_code))
    assert role is not None
    db.add(UserRole(user_id=user_id, role_id=role.id))
    await db.commit()
    user = await db.get(User, user_id)
    assert user is not None
