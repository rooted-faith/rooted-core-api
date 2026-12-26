"""Private writing never enters Fellowship code paths (ADR 0017, AGENTS.md privacy invariant, ROO-131).

Journals, personal prayers, and Lesson note bodies are reachable only through their own contexts. A
Fellowship module that imports their models or names their tables could leak them into a query or output.
"""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[5]
FELLOWSHIP_MODULES = sorted(
    [
        *ROOT.glob("portal/domain/fellowship/*.py"),
        *ROOT.glob("portal/application/fellowship/*.py"),
        *ROOT.glob("portal/infrastructure/fellowship/*.py"),
        *ROOT.glob("portal/infrastructure/persistence/repositories/fellowship/*.py"),
        *ROOT.glob("portal/models/fellowship/*.py"),
        *ROOT.glob("portal/routers/apis/v1/fellowship*.py"),
        *ROOT.glob("portal/serializers/apis/v1/fellowship*.py"),
    ]
)
PRIVATE_MODULE_PREFIXES = ("portal.models.devotion", "portal.models.journal", "portal.application.journal", "portal.application.devotion")
PRIVATE_NAMES = ("LessonNote", "Journal", "PersonalPrayer", "ReflectionAnswer")
PRIVATE_TABLES = ("lesson_notes", "journal_entries", "personal_prayers", "personal_prayer_events", "reflection_answers")


def test_the_scan_covers_the_publication_slice() -> None:
    names = {path.name for path in FELLOWSHIP_MODULES}
    assert {"fellowship_publication_service.py", "fellowship_publication_repository.py", "publication_policies.py", "publication.py"} <= names


@pytest.mark.parametrize("path", FELLOWSHIP_MODULES, ids=lambda path: str(path.relative_to(ROOT)))
def test_fellowship_modules_import_and_name_no_private_writing(path: Path) -> None:
    source = path.read_text()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(PRIVATE_MODULE_PREFIXES), f"{path.name} imports {node.module}"
            assert not any(alias.name.startswith(PRIVATE_NAMES) for alias in node.names), f"{path.name} imports private model"
        if isinstance(node, ast.Import):
            assert not any(alias.name.startswith(PRIVATE_MODULE_PREFIXES) for alias in node.names), f"{path.name} imports private module"
    assert not any(table in source for table in PRIVATE_TABLES), f"{path.name} names a private table"
