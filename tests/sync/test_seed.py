"""sqla_seed: rows inserted once, as the schema is built, that every test starts with."""

from __future__ import annotations

import pytest

from tests.helpers import SEED, STARTS_SEEDED, Project, seed_calls, table_names


@pytest.fixture
def seeded(project: Project) -> Project:
    project.models()
    project.models(SEED, name="seeds")
    project.ini(sqla_url="sqlite://", sqla_seed="seeds:seed")
    return project


def test_every_test_starts_from_the_seed_and_it_runs_once(seeded: Project) -> None:
    seeded.tests(STARTS_SEEDED)
    seeded.run().assert_outcomes(passed=3)
    assert seed_calls(seeded) == 1


def test_the_seed_goes_with_the_schema(seeded: Project) -> None:
    url = seeded.sqlite()
    seeded.tests(STARTS_SEEDED)
    seeded.run().assert_outcomes(passed=3)
    assert table_names(url) == []
    seeded.run().assert_outcomes(passed=3)
    assert seed_calls(seeded) == 2


def test_recreating_a_leftover_schema_seeds_it_again(seeded: Project) -> None:
    url = seeded.sqlite()
    seeded.tests("def test_leaves_its_schema(sqla_schema):\n    import os\n    os._exit(0)\n")
    seeded.run_subprocess()
    assert "user_account" in table_names(url)
    seeded.tests(STARTS_SEEDED)
    seeded.run("--sqla-recreate-schema").assert_outcomes(passed=3)
    assert seed_calls(seeded) == 2


def test_the_fixture_can_return_the_function(project: Project) -> None:
    project.models()
    project.ini(sqla_url="sqlite://")
    project.conftest(
        """
        import pytest
        from models import User

        @pytest.fixture(scope="session")
        def sqla_seed():
            return lambda session: session.add(User(email="ada@example.com"))
        """
    )
    project.tests(
        """
        from models import count

        def test_seeded(sqla_session):
            assert count(sqla_session) == 1
        """
    )
    project.run().assert_outcomes(passed=1)


def test_the_seed_may_commit_and_roll_back_its_own_work(project: Project) -> None:
    project.models()
    project.models(
        """
        from models import User

        def seed(session):
            session.add(User(email="kept@example.com"))
            session.commit()
            session.add(User(email="dropped@example.com"))
            session.flush()
            session.rollback()
            session.add(User(email="last@example.com"))
        """,
        name="seeds",
    )
    project.ini(sqla_url="sqlite://", sqla_seed="seeds:seed")
    project.tests(
        """
        from sqlalchemy import select
        from models import User

        def test_seeded(sqla_session):
            emails = sqla_session.scalars(select(User.email).order_by(User.email)).all()
            assert emails == ["kept@example.com", "last@example.com"]
        """
    )
    project.run().assert_outcomes(passed=1)


@pytest.mark.parametrize(
    ("body", "reported"),
    [
        ("raise RuntimeError('no such country')", "*RuntimeError: no such country"),
        ("import pytest; pytest.fail('stopped')", "*Failed: stopped"),
    ],
    ids=["raises", "pytest.fail"],
)
def test_a_seed_that_fails_leaves_no_schema_behind(
    project: Project, body: str, reported: str
) -> None:
    project.models()
    project.models(
        "from models import User\n\n\ndef seed(session):\n"
        f"    session.add(User(email='ada@example.com'))\n    session.commit()\n    {body}\n",
        name="seeds",
    )
    url = project.sqlite()
    project.ini(sqla_seed="seeds:seed")
    project.tests("def test_one(sqla_session):\n    pass\n\ndef test_unrelated():\n    pass\n")
    result = project.run()
    result.assert_outcomes(passed=1, errors=1)
    result.stdout.fnmatch_lines([f"E {reported}"])
    assert table_names(url) == []


@pytest.mark.parametrize(
    ("source", "message"),
    [
        (
            "seed = 3",
            "*pytest-sqla: sqla_seed = 'seeds:seed' is a int, not a function that takes a Session.",
        ),
        (
            "async def seed(session):\n    pass",
            "*pytest-sqla: sqla_seed = 'seeds:seed' is an async function. Make it a plain one "
            "that takes a sync Session: pytest-sqla runs it through the async driver when that "
            "is the only one configured.",
        ),
        (
            "async def insert(session):\n    pass\n\n\ndef seed(session):\n"
            "    return insert(session)",
            "*TypeError: pytest-sqla: the sqla_seed function returned a coroutine, so it "
            "inserted nothing. Make it a plain function that takes a sync Session.",
        ),
        (
            "",
            "*pytest-sqla: cannot import sqla_seed = 'seeds:seed': AttributeError: module "
            "'seeds' has no attribute 'seed'",
        ),
    ],
    ids=["not-callable", "async", "returns-a-coroutine", "missing"],
)
def test_a_seed_that_cannot_run_says_why(project: Project, source: str, message: str) -> None:
    project.models()
    project.models(source + "\n", name="seeds")
    project.ini(sqla_url="sqlite://", sqla_seed="seeds:seed")
    project.tests("def test_one(sqla_session):\n    pass\n")
    result = project.run()
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines([message])


def test_a_malformed_path_is_a_usage_error(project: Project) -> None:
    project.ini(sqla_seed="tests/seed.py")
    result = project.run()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(
        [
            "ERROR: pytest-sqla: sqla_seed must be an import path like 'tests.seed:seed', got "
            "'tests/seed.py'."
        ]
    )


REFUSED = (
    "pytest-sqla: sqla_seed commits its rows as pytest-sqla builds the schema, and sqla_schema = "
    "none builds none: the database is yours, and pytest-sqla does not write to it. Seed it "
    "before the run, or set sqla_schema = create or alembic."
)


def test_none_mode_refuses_the_setting(seeded: Project) -> None:
    seeded.ini(sqla_schema="none")
    result = seeded.run()
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([f"ERROR: {REFUSED}"])


def test_none_mode_refuses_the_fixture_too(project: Project) -> None:
    project.models()
    project.ini(sqla_url="sqlite://", sqla_schema="none")
    project.conftest(
        """
        import pytest

        @pytest.fixture(scope="session")
        def sqla_seed():
            return print
        """
    )
    project.tests("def test_one(sqla_session):\n    pass\n")
    result = project.run()
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines([REFUSED])


def test_a_run_without_database_tests_never_imports_the_seed(project: Project) -> None:
    project.ini(sqla_url="sqlite://", sqla_seed="nowhere:seed")
    project.tests("def test_unrelated():\n    pass\n")
    project.run().assert_outcomes(passed=1)
