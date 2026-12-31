import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.core.config import get_settings
from app.core.database import Base
from app.modules.admin import models as _admin_models  # noqa: F401
from app.modules.ai import models as _ai_models  # noqa: F401
from app.modules.auth import models as _auth_models  # noqa: F401
from app.modules.categories import models as _cat_models  # noqa: F401
from app.modules.chat import models as _chat_models  # noqa: F401
from app.modules.embeddings import models as _emb_models  # noqa: F401
from app.modules.listings import models as _listing_models  # noqa: F401
from app.modules.locations import models as _loc_models  # noqa: F401
from app.modules.media import models as _media_models  # noqa: F401
from app.modules.promotions import models as _promotions_models  # noqa: F401
from app.modules.search import models as _search_models  # noqa: F401
from app.modules.stores import models as _stores_models  # noqa: F401
from app.modules.verticals import models as _vertical_models  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

settings = get_settings()
config.set_main_option("sqlalchemy.url", settings.database_url)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
