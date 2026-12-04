"""Load the pure integration modules without bootstrapping Home Assistant."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

_PURE_PATH = Path(__file__).resolve().parents[1] / "custom_components" / "azan"
_PACKAGE = "_azan_pure"


def load_pure(name: str) -> ModuleType:
    """Load a module by file path in an isolated package for relative imports."""
    package = sys.modules.setdefault(_PACKAGE, ModuleType(_PACKAGE))
    package.__path__ = [str(_PURE_PATH)]
    qualified_name = f"{_PACKAGE}.{name}"
    if qualified_name in sys.modules:
        return sys.modules[qualified_name]
    spec = importlib.util.spec_from_file_location(qualified_name, _PURE_PATH / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[qualified_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def prayer_times() -> ModuleType:
    return load_pure("prayer_times")


@pytest.fixture(scope="session")
def audio() -> ModuleType:
    return load_pure("audio")


@pytest.fixture(scope="session")
def hijri() -> ModuleType:
    return load_pure("hijri")


@pytest.fixture(scope="session")
def recovery() -> ModuleType:
    return load_pure("recovery")


@pytest.fixture(scope="session")
def schedule() -> ModuleType:
    return load_pure("schedule")


@pytest.fixture(scope="session")
def recitations() -> ModuleType:
    return load_pure("recitations")
