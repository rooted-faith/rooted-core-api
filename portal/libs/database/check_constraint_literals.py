"""Compare a model CHECK constraint with the database copy by the quoted values it names.

PostgreSQL stores CHECK text rewritten (`kind IN ('a', 'b')` comes back as
`((kind)::text = ANY ((ARRAY['a'::character varying, ...])::text[]))`), so the two texts never match
as strings. The quoted values survive the rewrite, though, and a changed value list (a new kind or
status) is the CHECK change this project makes. `alembic/env.py` uses this so autogenerate re-creates
such a CHECK instead of silently keeping the old one. Other changes (operators, columns) are not seen.

Kept free of Alembic imports: Alembic is a dev dependency.
"""

import re
from typing import Optional

_QUOTED = re.compile(r"'((?:[^']|'')*)'")


def _literals(sqltext: str) -> set[str]:
    return set(_QUOTED.findall(sqltext))


def changed_check_literals(model_sqltext: str, database_sqltext: str) -> Optional[str]:
    """Describe how the quoted values differ, or None when both sides name the same values."""
    model, database = _literals(model_sqltext), _literals(database_sqltext)
    if model == database:
        return None
    parts = []
    if added := model - database:
        parts.append("allowed values added: " + ", ".join(f"'{value}'" for value in sorted(added)))
    if removed := database - model:
        parts.append("allowed values removed: " + ", ".join(f"'{value}'" for value in sorted(removed)))
    return "; ".join(parts)
