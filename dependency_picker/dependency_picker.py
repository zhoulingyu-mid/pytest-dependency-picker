import ast
import logging
import subprocess
from pathlib import Path

import pytest

LOG = logging.getLogger(__name__)

SKIP_MARK = pytest.mark.skip(reason="Skipped by dependency picker")


# -------------------------------
# pytest hooks
# -------------------------------
def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--dep-picker",
        action="store",
        type=str,
        default=None,
        help="Set the git branch with which we derive diffs against current branch",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    parent_branch = config.getoption("--dep-picker")
    if parent_branch is None:
        return
    LOG.info("Comparing git tracked files against branch: %s", parent_branch)
    project_root = config.rootpath

    # Collect non-skippable test modules
    non_skippable_test_modules = collect_non_skippable_test_modules(config)
    LOG.info("Specified test files are always selected to run:")
    for t in sorted(non_skippable_test_modules):
        LOG.info(" - %s", t)

    # Collect changed files using git diff
    changed_files = get_changed_files_against_branch(parent_branch, project_root)
    LOG.info("Changed files detected:")
    for f in sorted(changed_files):
        LOG.info(" - %s", str(f.relative_to(project_root)))

    # Cache useful for ancestor lookups for all items for the duration of this function call
    # key: python file path
    # value: set of ancestor path or None
    # functools cache wont cut it, because it also act as a import loop stopper.
    # When value is None, it means the file has been visited but not yet fully processed
    ancestor_cache: dict[Path, set[Path] | None] = {}

    # Go through collected test modules
    # Note, item.path is an absolute path, starting with project_root already
    for item in items:
        if item.path in changed_files:
            # If the test module is changed, keep it for run
            continue
        if item.path in non_skippable_test_modules:
            # If the test module is specified in args, keep it for run
            continue
        # Else, we check import ancestors to determine if the test need to be run
        ancestor_files = get_ancestor_files(item.path, project_root, ancestor_cache)
        intersection = ancestor_files.intersection(changed_files)
        if intersection:
            LOG.info(
                "%s selected due to changes in dependencies: %s", item.fspath, list(intersection)
            )
        else:
            item.add_marker(SKIP_MARK)


# -------------------------------
# Helpers
# -------------------------------
def collect_non_skippable_test_modules(config: pytest.Config) -> set[Path]:
    non_skippable_test_modules = set()
    for arg in config.args:
        test_file = Path(arg)
        if test_file.is_file():
            non_skippable_test_modules.add(test_file)
    return non_skippable_test_modules


def get_changed_files_against_branch(from_branch: str, project_root: Path) -> set[Path]:
    """Get changed Python files between specified branch and current branch.

    This return a list of changed files, tracked and untracked
    Path is always converted to absolute path.

    """
    # Check git command existence
    subprocess.check_output(args=["git", "--version"], cwd=project_root)

    # Check git root dir
    # git_root may be parent of python project root in a mixed repo
    git_toplevel_cmd = ["git", "rev-parse", "--show-toplevel"]
    git_root = subprocess.check_output(
        args=git_toplevel_cmd,
        text=True,
        cwd=project_root,
    ).strip()

    # Check branch existence
    check_branch_cmd = ["git", "rev-parse", from_branch]
    subprocess.check_output(
        args=check_branch_cmd,
        cwd=project_root,
    )

    # Collect tracked diffs
    diff_cmd = ["git", "diff", "--name-only", from_branch]
    output = subprocess.check_output(
        args=diff_cmd,
        text=True,
        cwd=project_root,
    )
    tracked_files = [f.strip() for f in output.splitlines() if f.strip()]

    # Collect untracked files
    ls_untracked_cmd = ["git", "ls-files", "--others", "--exclude-standard"]
    output = subprocess.check_output(
        args=ls_untracked_cmd,
        text=True,
        cwd=project_root,
    )
    untracked_files = [f.strip() for f in output.splitlines() if f.strip()]

    # Convert to absolute paths
    collected_files = set()
    for file in tracked_files + untracked_files:
        abs_path = Path(git_root) / file
        collected_files.add(abs_path)

    return collected_files


def get_ancestor_files(
    py_file: Path,
    project_root: Path,
    ancestor_cache: dict[Path, set[Path] | None],
) -> set[Path]:
    """Get files imported directly or indirectly by the test file."""
    cached_ancestors = ancestor_cache.get(py_file)
    if cached_ancestors is not None:
        return cached_ancestors
    assert py_file not in ancestor_cache  # Stops import loop
    if not py_file.exists():
        return set()
    assert py_file.name.endswith(".py"), "Only Python files are supported"

    ancestor_cache[py_file] = None  # Stops import loop
    ancestor_files: set[Path] = set()

    parent_files = get_parent_files(py_file, project_root)

    ancestor_files = ancestor_files.union(parent_files)
    for parent in parent_files:
        if parent in ancestor_cache:
            continue  # Stops import loop
        ancestor_files = ancestor_files.union(
            get_ancestor_files(parent, project_root, ancestor_cache)
        )
    ancestor_cache[py_file] = ancestor_files
    return ancestor_files


def get_parent_files(py_file: Path, project_root: Path) -> set[Path]:
    """Get files that are directly imported by the file."""
    if not py_file.exists():
        return set()
    assert py_file.name.endswith(".py"), "Only Python files are supported"
    parent_files: set[Path] = set()

    # Collect imports
    import_stmts: list[ast.Import] = []
    import_from_stmts: list[ast.ImportFrom] = []
    with py_file.open("r") as f:
        tree = ast.parse(f.read())

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                import_stmts.append(node)

            elif isinstance(node, ast.ImportFrom):
                import_from_stmts.append(node)

    for node in import_stmts:
        parent_files = parent_files.union(resolve_import_stmt_to_files(project_root, node))

    for node in import_from_stmts:
        parent_files = parent_files.union(
            resolve_import_from_stmt_to_files(project_root, py_file.parent, node)
        )
    return parent_files


def resolve_import_stmt_to_files(project_root: Path, import_node: ast.Import) -> list[Path]:
    """Resolve an import statement to files.

    Examples:
    import pandas as pd  # noqa: ERA001
    import networkx  # noqa: ERA001
    import api.models.ExampleModel  # noqa: ERA001
    import os, sys, json  # noqa: ERA001

    Terminology (accoding to AST)
    import NAME_NODE, NAME_NODE
    import NAME, NAME  # noqa: ERA001
    import NAME as ALIAS, NAME as ALIAS  # noqa: ERA001

    """
    resolved_files = []

    # Collect import names
    import_names = []
    for name_node in import_node.names:
        import_names.append(name_node.name)  # noqa: PERF401

    # Resolve import names to file paths
    # Note, api.model.util can be potentially resolved to
    #  api/model/util.py,
    #  api/model/util/__init__.py,
    #  api/model.py
    #  api/model/__init__.py,
    for import_name in import_names:
        candidates = [
            project_root / Path(f"{import_name.replace('.', '/')}.py"),
            project_root / Path(f"{import_name.replace('.', '/')}/__init__.py"),
        ]
        resolved_files.extend(candidates)

    return resolved_files


def resolve_import_from_stmt_to_files(
    project_root: Path, working_dir: Path, import_from_node: ast.ImportFrom
) -> list[Path]:
    """Resolve an import from statement to files.

    Aside from similarities with import statement, import from support relative imports
    Examples:
    from .api import module, route, utils
    from . import api, benchling

    Terminology (accoding to AST)
    from MODULE import NAME_NODE, NAME_NODE
    from MODULE import NAME, NAME
    from MODULE import NAME as ALIAS, NAME as ALIAS

    """
    resolved_files = []

    # Resolve import_root
    import_root = None
    if import_from_node.level == 0:
        import_root = project_root
    else:  # import_from_node.level > 0:
        import_root = working_dir
        for _i in range(1, import_from_node.level):
            import_root = import_root.parent

    # Resolve import names to file paths
    if import_from_node.module is not None:
        resolved_files = [
            import_root / Path(f"{import_from_node.module.replace('.', '/')}.py"),
            import_root / Path(f"{import_from_node.module.replace('.', '/')}") / "__init__.py",
        ]
    else:  # import_from_node.module is None:
        resolved_files = [
            import_root / "__init__.py",
        ]

    return resolved_files
