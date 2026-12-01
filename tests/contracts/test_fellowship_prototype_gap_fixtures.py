"""Fellowship prototype-gap fixtures (ROO-189) stay well formed and honest about what the API serves today.

Clients load these JSON files into fake repositories before the backend work lands. An `implemented` case must
match today's response serializer key for key. A `planned` case may only add keys to today's shape: no planned
contract drops or renames a field. When a gap ticket ships, it flips its cases to `implemented` and this test then
holds the fixture to the real serializer.

The JSON lives under docs/api/fixtures, not tests/data, because client repositories copy it as their contract
fixtures. An `implemented` case promises today's status code, `error_code`, and success body shape; `detail`
texts are illustrative.
"""

import importlib
import json
import re
from pathlib import Path
from typing import Any

import pytest

from portal.domain.fellowship.constants import FellowshipErrorCode

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "docs" / "api" / "fixtures" / "fellowship-prototype-gaps"
AREAS = {"directory", "settings", "invitations", "publications", "care", "homepage", "reports"}
REQUIRED_KINDS = {"success", "empty", "denied", "stale"}
KINDS = REQUIRED_KINDS | {"invalid"}
CONTRACT_STATUSES = {"planned", "implemented"}
# Codes the planned contracts introduce. Move a code into FellowshipErrorCode when its ticket ships.
PLANNED_ERROR_CODES = {"FELLOWSHIP_INVALID_PUBLICATION_FILTER"}
KNOWN_ERROR_CODES = {code.value for code in FellowshipErrorCode}
CAMEL_CASE = re.compile(r"^[a-z][a-zA-Z0-9]*$")
SNAKE_CASE = re.compile(r"^[a-z][a-z0-9_]*$")
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _fixture_files() -> list[Path]:
    return sorted(path for path in FIXTURE_DIR.glob("*.json") if path.name != "cast.json")


def _cases() -> list[tuple[str, dict[str, Any]]]:
    return [(f"{path.stem}:{case['name']}", case) for path in _fixture_files() for case in _load(path)["cases"]]


CASES = _cases()
CASE_IDS = [case_id for case_id, _ in CASES]


def _keys(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [*value.keys(), *(key for child in value.values() for key in _keys(child))]
    if isinstance(value, list):
        return [key for child in value for key in _keys(child)]
    return []


def _resolve(schema: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    if "$ref" in schema:
        return _resolve(root["$defs"][schema["$ref"].rsplit("/", 1)[-1]], root)
    if "anyOf" in schema:
        branches = [branch for branch in schema["anyOf"] if branch.get("type") != "null"]
        if len(branches) == 1:
            return _resolve(branches[0], root)
    return schema


def _shape_problems(body: Any, schema: dict[str, Any], root: dict[str, Any], path: str, *, exact: bool) -> list[str]:
    schema = _resolve(schema, root)
    if "properties" in schema and body is not None and not isinstance(body, dict):
        return [f"{path}: expected an object"]
    if isinstance(body, dict) and "properties" in schema:
        expected, actual = set(schema["properties"]), set(body)
        problems = [f"{path}: missing {sorted(expected - actual)}"] if expected - actual else []
        if exact and actual - expected:
            problems.append(f"{path}: not in today's serializer {sorted(actual - expected)}")
        for key in sorted(expected & actual):
            problems += _shape_problems(body[key], schema["properties"][key], root, f"{path}.{key}", exact=exact)
        return problems
    if isinstance(body, list) and "items" in schema:
        return [problem for index, item in enumerate(body) for problem in _shape_problems(item, schema["items"], root, f"{path}[{index}]", exact=exact)]
    return []


def _serialization_schema(model_path: str) -> dict[str, Any]:
    module_name, class_name = model_path.split(":")
    model = getattr(importlib.import_module(module_name), class_name)
    return model.model_json_schema(by_alias=True, mode="serialization")


def test_every_area_has_a_fixture_file_with_the_required_kinds():
    files = {path.stem: _load(path) for path in _fixture_files()}
    assert set(files) == AREAS
    for area, fixture in files.items():
        assert fixture["area"] == area
        assert fixture["tickets"], area
        kinds = {case["kind"] for case in fixture["cases"]}
        assert REQUIRED_KINDS <= kinds, f"{area} lacks {sorted(REQUIRED_KINDS - kinds)}"


def test_case_names_are_unique_within_an_area():
    for path in _fixture_files():
        names = [case["name"] for case in _load(path)["cases"]]
        assert len(names) == len(set(names)), path.name


def test_callers_are_in_the_cast():
    cast = _load(FIXTURE_DIR / "cast.json")
    callers = {*cast["users"], *cast["adminUsers"]}
    assert all(case["caller"] in callers for _, case in CASES)


def test_cast_ids_are_unique():
    cast = _load(FIXTURE_DIR / "cast.json")
    ids = [entry["id"] for group in cast.values() if isinstance(group, dict) for entry in group.values()]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize(("case_id", "case"), CASES, ids=CASE_IDS)
def test_case_envelope(case_id: str, case: dict[str, Any]):
    assert case["kind"] in KINDS, case_id
    assert case["contractStatus"] in CONTRACT_STATUSES, case_id
    assert case["summary"], case_id
    request, response = case["request"], case["response"]
    assert request["method"] in METHODS, case_id
    assert request["path"].startswith(("/api/v1/", "/admin/api/v1/")), case_id
    assert isinstance(response["status"], int), case_id


@pytest.mark.parametrize(("case_id", "case"), CASES, ids=CASE_IDS)
def test_requests_are_snake_case(case_id: str, case: dict[str, Any]):
    request = case["request"]
    keys = [*(request.get("query") or {}).keys(), *_keys(request.get("body"))]
    assert all(SNAKE_CASE.match(key) for key in keys), f"{case_id}: {keys}"


@pytest.mark.parametrize(("case_id", "case"), CASES, ids=CASE_IDS)
def test_success_bodies_are_camel_case_and_match_todays_serializer(case_id: str, case: dict[str, Any]):
    response = case["response"]
    if response["status"] >= 400 or response["status"] == 204:
        pytest.skip("error or empty body")
    body = response["body"]
    bad_keys = [key for key in _keys(body) if not CAMEL_CASE.match(key)]
    assert not bad_keys, f"{case_id}: {bad_keys}"
    schema = _serialization_schema(response["model"])
    problems = _shape_problems(body, schema, schema, "body", exact=case["contractStatus"] == "implemented")
    assert not problems, f"{case_id}: {problems}"


@pytest.mark.parametrize(("case_id", "case"), CASES, ids=CASE_IDS)
def test_error_bodies_use_the_envelope_and_known_codes(case_id: str, case: dict[str, Any]):
    response = case["response"]
    if response["status"] < 400:
        pytest.skip("success")
    body = response["body"]
    assert set(body) == {"detail", "error_code"}, case_id
    allowed = KNOWN_ERROR_CODES if case["contractStatus"] == "implemented" else KNOWN_ERROR_CODES | PLANNED_ERROR_CODES
    assert body["error_code"] in allowed, f"{case_id}: {body['error_code']}"


def test_planned_error_codes_are_not_already_implemented():
    assert not PLANNED_ERROR_CODES & KNOWN_ERROR_CODES
