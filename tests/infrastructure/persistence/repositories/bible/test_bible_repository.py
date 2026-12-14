"""Tests for BibleRepository."""

from uuid import UUID, uuid4

import pytest

from portal.infrastructure.persistence.repositories.bible.bible_repository import BibleRepository
from portal.models import BibleVersion as BibleVersionModel


class FailingSession:
    def __getattr__(self, name: str):
        raise AssertionError(f"search must not access the database through {name}")


@pytest.mark.asyncio
async def test_search_verses_returns_an_empty_page_without_read_time_fill() -> None:
    repository = BibleRepository(session=FailingSession())

    page = await repository.search_verses(q="beginning", bible_version_id=None, book_id=None, limit=20, offset=0)

    assert page.results == []
    assert page.total == 0
    assert page.limit == 20
    assert page.offset == 0


class RecordingUpdate:
    def __init__(self, recorded: list[dict]) -> None:
        self._recorded = recorded

    def values(self, **values):
        self._recorded.append(values)
        return self

    def where(self, *_args):
        return self

    async def execute(self) -> None:
        return None


class RecordingSession:
    def __init__(self) -> None:
        self.recorded: list[dict] = []

    def update(self, _model):
        return RecordingUpdate(self.recorded)


@pytest.mark.asyncio
async def test_write_chapter_fill_passes_lines_as_python_values() -> None:
    session = RecordingSession()
    repository = BibleRepository(session=session)
    lines = [{"type": "heading", "style": "s1", "fragments": [{"text": "The Beginning"}]}]

    await repository.write_chapter_fill(book_id=uuid4(), chapter=1, fills=[{"verse": 1, "verse_end": None, "lines": lines, "search_text": "In the beginning"}])

    assert session.recorded[0]["lines"] == lines


async def _seed_version(db_session, *, language_tag: str, **metadata) -> UUID:
    version_id = uuid4()
    await (
        db_session.insert(BibleVersionModel)
        .values(
            id=version_id,
            youversion_bible_id=f"t{uuid4().hex[:12]}",
            abbreviation="TST",
            title="Test Bible",
            localized_title="Test Bible",
            language_tag=language_tag,
            is_active=True,
            **metadata,
        )
        .execute()
    )
    return version_id


@pytest.mark.asyncio
async def test_fetch_active_versions_reads_stored_promotional_content(db_session) -> None:
    language_tag = f"x-{uuid4().hex[:8]}"
    promotional_content = "Holy Bible, Test Version\nCopyright © Test Publisher\n\nUsed with permission."
    attributed_id = await _seed_version(
        db_session,
        language_tag=language_tag,
        copyright="Copyright © Test Publisher",
        promotional_content=promotional_content,
        publisher_url="https://example.test/publisher",
    )
    bare_id = await _seed_version(db_session, language_tag=language_tag)

    versions = {version.id: version for version in await BibleRepository(db_session).fetch_active_versions(language=language_tag)}

    assert versions[attributed_id].promotional_content == promotional_content
    assert versions[attributed_id].copyright == "Copyright © Test Publisher"
    assert versions[attributed_id].publisher_url == "https://example.test/publisher"
    assert versions[bare_id].promotional_content is None
    assert versions[bare_id].copyright is None
