from textwrap import dedent

import pytest


@pytest.mark.parametrize(
    ("pytest_args", "outcomes"),
    [
        (
            ["--skip-all"],
            {
                "passed": 0,
                "skipped": 2,
            },
        ),
        (
            [],
            {
                "passed": 2,
                "skipped": 0,
            },
        ),
    ],
)
def test_pytest_calls_hooks(
    pytester: pytest.Pytester, pytest_args: list[str], outcomes: dict[str, int]
) -> None:
    # Test pytest uses the hooks we are using
    pytester.makeconftest(
        dedent("""
        import pytest

        def pytest_addoption(parser: pytest.Parser) -> None:
            parser.addoption("--skip-all", action="store_true")

        def pytest_collection_modifyitems(config, items):
            if config.getoption("--skip-all"):
                for item in items:
                    item.add_marker(pytest.mark.skip(reason="Skipped"))
        """)
    )

    # Create a minimal test file
    pytester.makepyfile(
        test_foo=dedent("""
            def test_foo():
                assert True
        """),
        test_bar=dedent("""
            def test_bar():
                assert True
        """),
    )

    # Run pytest inline so we can inspect the plugin's state
    result = pytester.runpytest(*pytest_args)

    result.assert_outcomes(**outcomes)
