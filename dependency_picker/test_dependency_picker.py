import ast
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from pytest_mock import MockerFixture

from .dependency_picker import (
    SKIP_MARK,
    get_ancestor_files,
    get_parent_files,
    pytest_collection_modifyitems,
    resolve_import_from_stmt_to_files,
    resolve_import_stmt_to_files,
)

DEFAULT_ROOT_DIR = Path("/project/root")


class FakeFile(BytesIO):
    """A fake file object that supports context manager protocol."""

    def __init__(self, path: Path, data: bytes) -> None:
        super().__init__(data)
        self._path = path

    def __enter__(self) -> "FakeFile":
        return self  # return self so code can call .read(), .write(), etc.

    def __exit__(self, *_args: object) -> None:
        self.close()


def fake_files_and_contents(file_and_contents: dict[str, str], mocker: MockerFixture) -> None:
    def mock_path_exists(self: Path) -> bool:
        return str(self) in file_and_contents

    def mock_path_is_file(self: Path) -> bool:
        return str(self) in file_and_contents

    def mock_path_open(self: Path, *_args: Any, **_kwargs: Any) -> FakeFile:  # noqa: ANN401
        content = file_and_contents[str(self)]
        return FakeFile(self, content.encode())

    mocker.patch.object(Path, "exists", mock_path_exists)
    mocker.patch.object(Path, "is_file", mock_path_is_file)
    mocker.patch.object(Path, "open", mock_path_open)


@pytest.mark.parametrize(
    ("import_statement", "expected"),
    [
        (
            "import pkg",
            {
                DEFAULT_ROOT_DIR / "pkg.py",
                DEFAULT_ROOT_DIR / Path("pkg/__init__.py"),
            },
        ),
        (
            "import pkg.mod",
            {
                DEFAULT_ROOT_DIR / Path("pkg/mod.py"),
                DEFAULT_ROOT_DIR / Path("pkg/mod/__init__.py"),
            },
        ),
    ],
)
def test_resolve_import_stmt_to_files(import_statement: str, expected: set[Path]) -> None:
    """Test resolving import statements to file paths."""
    tree = ast.parse(import_statement)
    import_node = tree.body[0]
    assert isinstance(import_node, ast.Import)

    result = resolve_import_stmt_to_files(
        DEFAULT_ROOT_DIR,
        import_node,
    )
    assert set(result) == expected


@pytest.mark.parametrize(
    ("import_from_statement", "working_dir", "expected"),
    [
        (
            "from pkg import mod_or_func",
            DEFAULT_ROOT_DIR / Path("api/models"),
            {
                DEFAULT_ROOT_DIR / Path("pkg.py"),
                DEFAULT_ROOT_DIR / Path("pkg/__init__.py"),
            },
        ),
        (
            "from .pkg import mod",
            DEFAULT_ROOT_DIR / Path("utils"),
            {
                DEFAULT_ROOT_DIR / Path("utils/pkg.py"),
                DEFAULT_ROOT_DIR / Path("utils/pkg/__init__.py"),
            },
        ),
        (
            "from . import mod",
            DEFAULT_ROOT_DIR / Path("utils"),
            {
                DEFAULT_ROOT_DIR / Path("utils/__init__.py"),
            },
        ),
        (
            "from ..utils import mod",
            DEFAULT_ROOT_DIR / Path("api"),
            {
                DEFAULT_ROOT_DIR / Path("utils.py"),
                DEFAULT_ROOT_DIR / Path("utils/__init__.py"),
            },
        ),
        (
            "from .. import mod",
            DEFAULT_ROOT_DIR / Path("api/utils"),
            {
                DEFAULT_ROOT_DIR / Path("api/__init__.py"),
            },
        ),
    ],
)
def test_resolve_import_from_stmt_to_files(
    import_from_statement: str, working_dir: Path, expected: set[Path]
) -> None:
    """Test resolving import from statements to file paths."""
    tree = ast.parse(import_from_statement)
    import_from_node = tree.body[0]
    assert isinstance(import_from_node, ast.ImportFrom)

    result = resolve_import_from_stmt_to_files(
        Path("/project/root"),
        working_dir,
        import_from_node,
    )
    assert set(result) == expected


def test_get_parent_files(mocker: MockerFixture) -> None:
    """Test getting parent files for relative imports."""
    # fmt: off
    file_and_contents = {
        "/project/root/wd_l1/wd_l2/mod.py": \
            "import pkg_l1.mod, pkg_l1.pkg_l2.mod\n"
            "from pkg_l1.pkg_l2.pkg_l3 import *\n"
            "from . import mod\n"
            "from .. import mod\n"
            "from ..lib import mod\n"
    }
    # fmt: on

    fake_files_and_contents(file_and_contents, mocker)

    result = get_parent_files(
        Path("/project/root/wd_l1/wd_l2/mod.py"),
        Path("/project/root"),
    )
    expected = {
        # import pkg_l1.mod, pkg_l1.pkg_l2.mod  # noqa: ERA001
        Path("/project/root/pkg_l1/mod.py"),
        Path("/project/root/pkg_l1/mod/__init__.py"),
        Path("/project/root/pkg_l1/pkg_l2/mod.py"),
        Path("/project/root/pkg_l1/pkg_l2/mod/__init__.py"),
        # from pkg_l1.pkg_l2.pkg_l3 import *  # noqa: ERA001
        Path("/project/root/pkg_l1/pkg_l2/pkg_l3.py"),
        Path("/project/root/pkg_l1/pkg_l2/pkg_l3/__init__.py"),
        # from . import mod  # noqa: ERA001
        Path("/project/root/wd_l1/wd_l2/__init__.py"),
        # from .. import mod  # noqa: ERA001
        Path("/project/root/wd_l1/__init__.py"),
        # from ..lib import mod  # noqa: ERA001
        Path("/project/root/wd_l1/lib.py"),
        Path("/project/root/wd_l1/lib/__init__.py"),
    }
    assert result == expected


def test_get_ancestor_files(mocker: MockerFixture) -> None:
    """Test getting ancestor files.

    Test that it is able to follow imports across multiple levels.
    Test that it also works in presence of circular imports.
    """
    # fmt: off
    file_and_contents = {
        "/project/root/mod.py": \
            "import utils.mod1\n",
        "/project/root/utils/mod1.py": \
            "from .mod2 import func\n",
        "/project/root/utils/mod2.py": \
            "from .mod1 import helper\n"
    }
    # fmt: on
    fake_files_and_contents(file_and_contents, mocker)

    result = get_ancestor_files(Path("/project/root/mod.py"), Path("/project/root"), {})
    expected = {
        # /project/root/mod.py: import utils.mod1
        Path("/project/root/utils/mod1.py"),
        Path("/project/root/utils/mod1/__init__.py"),
        # /project/root/utils/mod1.py: import .mod2
        Path("/project/root/utils/mod2.py"),
        Path("/project/root/utils/mod2/__init__.py"),
        # /project/root/utils/mod2.py: import .mod1
        # no new paths
    }
    assert result == expected


def test_pytest_collection_modifyitems_no_branch_option(mocker: MockerFixture) -> None:
    """Test that function does nothing when no branch option is provided."""
    config = mocker.Mock()
    config.getoption.side_effect = None  # no --dep-picker
    config.rootpath = Path("/project/root")
    config.args = ["/project/root"]
    items = [mocker.Mock(path=Path("/project/root/test_mod.py"))]

    mocker.patch(
        "dependency_picker.dependency_picker.get_changed_files_against_branch",
        return_value={Path("/project/root/test_mod.py")},
    )

    pytest_collection_modifyitems(config, items)

    # Items should remain unchanged
    config.getoption.assert_called_once_with("--dep-picker")

    for item in items:
        item.add_marker.assert_not_called()


def test_pytest_collection_modifyitems_filter_out_affected_tests(mocker: MockerFixture) -> None:
    """Test that function does nothing when no branch option is provided."""
    fake_files_and_contents(
        {
            "/project/root/test_mod1.py": "import os",  # changed
            "/project/root/test_mod2.py": "import utils2",
            "/project/root/utils2.py": "",  # changed
            "/project/root/test_mod3.py": "import utils3",
            "/project/root/utils3.py": "from .lib3 import func",
            "/project/root/lib3.py": "",  # changed
            "/project/root/test_mod4.py": "",
        },
        mocker,
    )
    config = mocker.Mock()
    config.getoption.return_value = "dev"  # --dep-picker=dev
    config.rootpath = Path("/project/root")
    config.args = ["/project/root"]
    items = [
        mocker.Mock(path=Path("/project/root/test_mod1.py")),
        mocker.Mock(path=Path("/project/root/test_mod2.py")),
        mocker.Mock(path=Path("/project/root/test_mod3.py")),
        mocker.Mock(path=Path("/project/root/test_mod4.py")),
    ]

    mocker.patch(
        "dependency_picker.dependency_picker.get_changed_files_against_branch",
        return_value={
            Path("/project/root/test_mod1.py"),
            Path("/project/root/utils2.py"),
            Path("/project/root/lib3.py"),
        },
    )

    pytest_collection_modifyitems(config, items)

    # Items should remain unchanged
    config.getoption.assert_called_once_with("--dep-picker")

    items[0].add_marker.assert_not_called()
    items[1].add_marker.assert_not_called()
    items[2].add_marker.assert_not_called()
    items[3].add_marker.assert_called_once_with(SKIP_MARK)


def test_pytest_collection_modifyitems_collects_directly_specified_test_modules(
    mocker: MockerFixture,
) -> None:
    """Test that function does not skip explicitely specified test modules."""
    fake_files_and_contents(
        {
            "/project/root/test_mod.py": "",
        },
        mocker,
    )
    config = mocker.Mock()
    config.getoption.return_value = "dev"  # --dep-picker=dev
    config.rootpath = Path("/project/root")
    config.args = ["/project/root/test_mod.py"]
    items = [mocker.Mock(path=Path("/project/root/test_mod.py"))]

    mocker.patch(
        "dependency_picker.dependency_picker.get_changed_files_against_branch",
        return_value={},
    )

    pytest_collection_modifyitems(config, items)

    config.getoption.assert_called_once_with("--dep-picker")
    items[0].add_marker.assert_not_called()
