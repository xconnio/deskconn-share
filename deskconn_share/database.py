import os

from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

load_dotenv()

# The account service's database: this service owns the `share` schema in it.
DATABASE_URL = os.getenv("DESKCONN_SHARE_DATABASE_URL") or None
if DATABASE_URL is None:
    raise ValueError("'DESKCONN_SHARE_DATABASE_URL' missing in environment variables.")

engine = create_async_engine(DATABASE_URL, echo=False)

AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def get_database() -> AsyncSession:
    async with AsyncSessionLocal() as session:
        yield session
