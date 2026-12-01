import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from deskconn_share import models
from deskconn_share.database import DATABASE_URL
from deskconn_share.models import SHARE_SCHEMA

config = context.config
config.set_main_option("sqlalchemy.url", DATABASE_URL)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = models.Base.metadata


def include_name(name, type_, parent_names) -> bool:
    # The database is the account service's: only the share schema is ours to migrate.
    if type_ == "schema":
        return name == SHARE_SCHEMA
    return True


def include_object(obj, name, type_, reflected, compare_to) -> bool:
    # The models map a few deskconn tables read-only: they aren't ours to create.
    if type_ == "table":
        return obj.schema == SHARE_SCHEMA
    return True


def configure(**kwargs) -> None:
    context.configure(
        target_metadata=target_metadata,
        include_schemas=True,
        include_name=include_name,
        include_object=include_object,
        # Its own version table, apart from the account service's deskconn.alembic_version.
        version_table_schema=SHARE_SCHEMA,
        **kwargs,
    )


def run_migrations_offline() -> None:
    configure(url=config.get_main_option("sqlalchemy.url"), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    configure(connection=connection, compare_type=True)
    # The share schema comes from sql/setup.sql (make db-setup): our database user may not create schemas.
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.", poolclass=pool.NullPool
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_async_migrations())
