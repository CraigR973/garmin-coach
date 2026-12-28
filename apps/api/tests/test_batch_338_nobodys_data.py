"""Batch 338: the public repo carries nobody's data.

Its samples, examples and defaults are invented. These checks look for the shape of a real
export: an account number, a person's details, a place finer than a town. The other half of
the rule, that no figure or sentence of Mark's is copied into a test, cannot be checked from
a public file; it is written in ``AGENTS.md``.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from src.config import Settings
from tests import moved_band
from tests.garmin_fixture_ids import GARMIN_TEST_ACTIVITY_ID, GARMIN_TEST_PROFILE_PK
from tests.replay_season import season

REPO = Path(__file__).resolve().parents[3]
FIXTURES = Path(__file__).parent / "fixtures"

#: Invented account numbers start here; no real one is this high.
INVENTED_FROM = 900_000_000
#: What a home or account export says about a person, and an invented fixture never needs.
PERSONAL = re.compile(
    r"^(?:first|last|full|user|display|owner(?:display|full)?|owner_?)name$|surname|e-?mail|"
    r"phone|mobile|postcode|postal|address|street|^city$|^county$|latitude|longitude|"
    r"token|password|secret",
    re.IGNORECASE,
)
ACCOUNT = re.compile(
    r"^(?:userid|userprofilepk|userprofileid|ownerid|activityid|deviceid|profileid|homeid)$",
    re.IGNORECASE,
)
UUID = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE
)
#: The town's own coordinates carry two decimals, about a kilometre. A third is a street.
FINE_PLACE = re.compile(r"\b55\.6\d{2,}|\b4\.5\d{2,}\b")


def _provider_fixtures() -> list[Path]:
    found = sorted([*FIXTURES.glob("garmin/*.json"), *FIXTURES.glob("hive/*.json")])
    assert len(found) >= 15
    return found


def _leaves(value: Any, key: str = "") -> Iterator[tuple[str, Any]]:
    if isinstance(value, dict):
        for name, inner in value.items():
            yield from _leaves(inner, str(name))
    elif isinstance(value, list):
        for inner in value:
            yield from _leaves(inner, key)
    else:
        yield key, value


@pytest.mark.parametrize("path", _provider_fixtures(), ids=lambda path: path.name)
def test_a_provider_fixture_names_no_person_place_or_account(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for key, value in _leaves(json.loads(text)):
        assert not (PERSONAL.search(key) and value), f"{path.name}: {key} is filled in"
        if ACCOUNT.match(key) and value is not None:
            assert int(value) >= INVENTED_FROM, f"{path.name}: {key} looks like a real account"
    for found in UUID.findall(text):
        assert found.startswith("00000000-0000-4000-8000-"), f"{path.name}: {found}"


def test_the_shared_test_ids_are_invented() -> None:
    assert min(GARMIN_TEST_PROFILE_PK, GARMIN_TEST_ACTIVITY_ID) >= INVENTED_FROM


def test_the_verdict_tests_read_an_invented_season() -> None:
    """A real export is full of days already lived, so the invented ones are dated past them."""
    days = re.findall(r"\b20\d\d-\d\d-\d\d\b", json.dumps(season(), default=str))
    assert len(set(days)) > 150
    assert min(days) >= "2031-12-01"
    assert moved_band.FIRST_DAY.year == 2032
    assert not list(FIXTURES.glob("verdict_replay*"))


def test_no_tracked_file_places_him_closer_than_his_town() -> None:
    listed = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "-z"], capture_output=True, check=True, text=True
    ).stdout
    seen = 0
    for name in filter(None, listed.split("\0")):
        path = REPO / name
        if path.is_symlink() or not path.is_file() or path.name.endswith(("lock.yaml", ".lock")):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        seen += 1
        if "55.6" not in text:
            continue
        for line in text.splitlines():
            if "55.6" in line and re.search(r"lat|long|4\.5", line, re.IGNORECASE):
                assert not FINE_PLACE.search(line), f"{name}: {line.strip()[:80]}"
    assert seen > 500


def test_the_app_ships_with_no_account_of_his_as_a_default() -> None:
    fields = Settings.model_fields
    for name in ("intervals_athlete_id", "intervals_api_key"):
        assert fields[name].default == ""
    assert round(float(fields["weather_latitude"].default), 2) == fields["weather_latitude"].default
    assert (
        round(float(fields["weather_longitude"].default), 2) == fields["weather_longitude"].default
    )


# -- the notes reader's evaluation: his own notes stay in a private folder ----------------------


def _eval_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "run_notes_eval_338", REPO / "scripts" / "run_notes_eval.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _private_run(tmp_path: Path, *, drop: str | None = None) -> tuple[Path, Path, Path]:
    """A private folder holding every invented case, one private case, and a run over them."""
    base = tmp_path / "notes-eval"
    (base / "recordings").mkdir(parents=True)
    base.chmod(0o700)
    corpus = json.loads((FIXTURES / "notes_eval_2026_09.json").read_text(encoding="utf-8"))
    private = {**corpus["cases"][0], "id": "R01", "source": "real", "text": "An invented note."}
    corpus["cases"] = [private, *corpus["cases"]]
    (base / "cases.json").write_text(json.dumps(corpus), encoding="utf-8")
    recording = json.loads(
        (FIXTURES / "notes_eval_recorded" / "claude-sonnet-5.json").read_text(encoding="utf-8")
    )
    recording["cases"] = {"R01": [{"private": True}], **recording["cases"]}
    if drop is not None:
        del recording["cases"][drop]
    (base / "recordings" / "claude-sonnet-5.json").write_text(json.dumps(recording), "utf-8")
    public = tmp_path / "public"
    public.mkdir()
    return base / "cases.json", base / "recordings", public


def test_publishing_a_private_run_copies_the_invented_cases_only(tmp_path: Path) -> None:
    cases, recordings, public = _private_run(tmp_path)
    _eval_script().publish("claude-sonnet-5", cases, recordings, record_dir=public)
    published = (public / "claude-sonnet-5.json").read_text(encoding="utf-8")
    committed = FIXTURES / "notes_eval_recorded" / "claude-sonnet-5.json"
    assert json.loads(published) == json.loads(committed.read_text(encoding="utf-8"))
    assert "R01" not in published and "private" not in published


def test_publishing_stops_when_a_case_is_missing_or_differs(tmp_path: Path) -> None:
    script = _eval_script()
    cases, recordings, public = _private_run(tmp_path, drop="H02")
    with pytest.raises(ValueError, match="no reading for H02"):
        script.publish("claude-sonnet-5", cases, recordings, record_dir=public)
    corpus = json.loads(cases.read_text(encoding="utf-8"))
    corpus["cases"][1]["text"] = "Reworded since."
    cases.write_text(json.dumps(corpus), encoding="utf-8")
    with pytest.raises(ValueError, match="differ"):
        script.publish("claude-sonnet-5", cases, recordings, record_dir=public)
    assert list(public.iterdir()) == []


def test_the_private_folder_is_owner_only_and_outside_any_checkout(tmp_path: Path) -> None:
    script = _eval_script()
    base = tmp_path / "notes-eval"
    base.mkdir(mode=0o700)
    assert script._private_eval_paths(base)[0] == base.resolve() / "cases.json"
    base.chmod(0o750)
    with pytest.raises(ValueError, match="only to its owner"):
        script._private_eval_paths(base)
    base.chmod(0o700)
    (tmp_path / ".git").mkdir()
    with pytest.raises(ValueError, match="outside any Git checkout"):
        script._private_eval_paths(base)


def test_a_real_note_is_refused_from_the_public_cases(tmp_path: Path) -> None:
    script = _eval_script()
    cases, _, _ = _private_run(tmp_path)
    script.FIXTURE = cases
    with pytest.raises(ValueError, match="private eval directory"):
        script._eval_cases(cases)
