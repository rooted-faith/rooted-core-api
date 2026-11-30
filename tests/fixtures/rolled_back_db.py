"""Real PostgreSQL session whose writes, including commits a caller does not make, are rolled back after the test."""

import pytest_asyncio

from tests.infrastructure.persistence.db import open_session_or_skip


@pytest_asyncio.fixture
async def rolled_back_db_session():
    session = await open_session_or_skip()
    # Fetch helpers do not open a transaction; execute() does, so every later write is rolled back.
    await session.execute("SELECT 1")
    try:
        yield session
    finally:
        await session.rollback()
        await session.close()
