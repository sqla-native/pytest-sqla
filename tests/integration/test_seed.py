"""sqla_seed on real servers: one seed per schema, whoever builds it, and none left by a failure."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.alembic_kit import alembic_project
from tests.helpers import ASYNC_STARTS_SEEDED, SEED, STARTS_SEEDED, Project, seed_calls
from tests.integration.conftest import Database
from tests.integration.test_databases import drop_databases, owned_databases

FAILS = SEED + '    session.commit()\n    raise RuntimeError("seed fails on purpose")\n'
MODES = pytest.mark.parametrize("schema", ["create", "alembic"])


@pytest.fixture(autouse=True)
def _no_database_left_behind(request: pytest.FixtureRequest) -> Iterator[None]:
    databases = [
        request.getfixturevalue(name)
        for name in ("sync_database", "async_database")
        if name in request.fixturenames
    ]
    yield
    for database in databases:
        drop_databases(database, owned_databases(database))


def arrange(project: Project, schema: str, *, template: str, tests: str, seed: str) -> None:
    """``create`` builds in the configured database, ``alembic`` in one of the run's own."""
    if schema == "alembic":
        pytest.importorskip("alembic")
        alembic_project(project, template=template, tests=tests)
        project.ini(sqla_database="run")
    else:
        project.models()
        project.tests(tests)
    project.pytester.makepyfile(seeds=seed)
    project.ini(sqla_seed="seeds:seed")


@MODES
def test_sync_drivers(project: Project, sync_database: Database, schema: str) -> None:
    arrange(project, schema, template="generic", tests=STARTS_SEEDED, seed=SEED)
    project.run("--sqla-url", sync_database.url).assert_outcomes(passed=3)
    assert seed_calls(project) == 1
    assert sync_database.tables() == []
    assert owned_databases(sync_database) == []


@MODES
def test_async_drivers(project: Project, async_database: Database, schema: str) -> None:
    arrange(project, schema, template="async", tests=ASYNC_STARTS_SEEDED, seed=SEED)
    project.run("--sqla-url", async_database.url).assert_outcomes(passed=3)
    assert seed_calls(project) == 1
    assert async_database.tables() == []
    assert owned_databases(async_database) == []


@MODES
def test_xdist_workers_share_one_seed(
    project: Project, sync_database: Database, schema: str
) -> None:
    """Workers that join wait for the lock, so none of them sees the schema unseeded."""
    pytest.importorskip("xdist")
    tests = STARTS_SEEDED.replace("range(3)", "range(12)")
    arrange(project, schema, template="generic", tests=tests, seed=SEED)
    result = project.run_subprocess("-n", "3", "--sqla-url", sync_database.url)
    result.assert_outcomes(passed=12)
    assert seed_calls(project) == 1
    assert sync_database.tables() == []


def test_a_database_per_worker_is_seeded_per_worker(
    project: Project, sync_database: Database
) -> None:
    pytest.importorskip("xdist")
    arrange(project, "create", template="generic", tests=STARTS_SEEDED, seed=SEED)
    project.ini(sqla_database="worker")
    result = project.run_subprocess("-n", "2", "--dist=each", "--sqla-url", sync_database.url)
    result.assert_outcomes(passed=6)
    assert seed_calls(project) == 2
    assert owned_databases(sync_database) == []


@MODES
def test_a_seed_that_fails_leaves_nothing_behind(
    project: Project, sync_database: Database, schema: str
) -> None:
    """MySQL commits each CREATE TABLE on its own, so there the tables are dropped by hand."""
    arrange(project, schema, template="generic", tests=STARTS_SEEDED, seed=FAILS)
    result = project.run("--sqla-url", sync_database.url)
    result.assert_outcomes(errors=3)
    result.stdout.fnmatch_lines(["E *RuntimeError: seed fails on purpose"])
    assert sync_database.tables() == []
    assert owned_databases(sync_database) == []
