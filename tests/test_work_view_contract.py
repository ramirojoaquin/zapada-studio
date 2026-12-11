"""Each area of the work view (a `work_<area>.py` mixin) uses only its own members, those of QWidget and those listed in
`WorkViewHost`; and `WorkView` has every member the host promises."""
from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest
from PySide6.QtWidgets import QWidget

from zapada.app.work import work_view_host
from zapada.app.work.work_view import WorkView
from zapada.app.work.work_view_host import WorkViewHost

MIXIN_CLASSES = [base for base in WorkView.__mro__ if base.__name__.startswith("Work")
                 and base.__name__.endswith("Mixin")]


def _host_members() -> set[str]:
    tree = ast.parse(Path(work_view_host.__file__).read_text(encoding="utf-8"))
    host = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == WorkViewHost.__name__)
    members = {node.target.id for node in host.body if isinstance(node, ast.AnnAssign)}
    return members | {node.name for node in host.body if isinstance(node, ast.FunctionDef)}


def _self_attributes(tree: ast.AST) -> tuple[set[str], set[str]]:
    """The `self.<name>` that the module assigns and the ones it reads."""
    assigned, used = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
            (assigned if isinstance(node.ctx, ast.Store) else used).add(node.attr)
    return assigned, used


@pytest.mark.parametrize("mixin", MIXIN_CLASSES, ids=lambda mixin: mixin.__name__)
def test_a_mixin_uses_only_its_own_members_and_the_host_ones(mixin):
    tree = ast.parse(inspect.getsource(inspect.getmodule(mixin)))
    assigned, used = _self_attributes(tree)
    own = assigned | {name for name in vars(mixin)}
    undeclared = used - own - _host_members() - set(dir(QWidget))
    assert not undeclared, f"{mixin.__name__} uses members missing from WorkViewHost: {sorted(undeclared)}"


def test_the_work_view_has_every_member_of_the_host(qtbot):
    from zapada.app.tasks.jobs import JobQueue

    view = WorkView(JobQueue())
    qtbot.addWidget(view)
    missing = sorted(name for name in _host_members() if not hasattr(view, name))
    view.shutdown()
    assert not missing
