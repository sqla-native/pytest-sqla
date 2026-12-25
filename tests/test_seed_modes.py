"""sqla_seed through an async-only URL, and after sqla_schema = alembic."""

from __future__ import annotations

import pytest

from tests.alembic_kit import alembic_project
from tests.helpers import ASYNC_STARTS_SEEDED, SEED, STARTS_SEEDED, Project, seed_calls


@pytest.fixture
def seeded(project: Project) -> Project:
    project.models(SEED, name="seeds")
    project.ini(sqla_seed="seeds:seed")
    return project


def test_an_async_only_url_runs_the_same_function(seeded: Project) -> None:
    seeded.models()
    seeded.ini(sqla_metadata="models:Base", sqla_url="sqlite+aiosqlite://")
    seeded.tests(ASYNC_STARTS_SEEDED)
    seeded.run().assert_outcomes(passed=3)
    assert seed_calls(seeded) == 1


@pytest.mark.parametrize(
    ("url", "template", "tests"),
    [
        ("sqlite://", "generic", STARTS_SEEDED),
        ("sqlite+aiosqlite://", "async", ASYNC_STARTS_SEEDED),
    ],
    ids=["sync", "async"],
)
def test_a_migrated_database_is_seeded_after_the_migrations(
    seeded: Project, url: str, template: str, tests: str
) -> None:
    pytest.importorskip("alembic")
    alembic_project(seeded, template=template, tests=tests)
    seeded.ini(sqla_url=url)
    seeded.run().assert_outcomes(passed=3)
    assert seed_calls(seeded) == 1
