"""The startup line that says which library versions production installed."""

import logging
import sys
from importlib.metadata import PackageNotFoundError
from types import SimpleNamespace

import pytest

from app import main

NAMES = ("astroquery", "pyvo", "requests", "astropy", "langchain-google-genai")


def version_line(caplog):
    [record] = [r for r in caplog.records if r.getMessage().startswith("Library versions:")]
    assert record.levelno == logging.INFO
    return record.getMessage()


def fake_version(monkeypatch, failing=None, error=None):
    def version(name):
        if name == failing:
            raise error
        return "1.2.3"

    monkeypatch.setattr(main, "package_version", version)


def expected(**overrides):
    return "Library versions: " + " ".join(f"{n}={overrides.get(n, '1.2.3')}" for n in NAMES)


def test_the_line_lists_all_five_names_with_their_versions(monkeypatch, caplog):
    fake_version(monkeypatch)
    with caplog.at_level(logging.INFO):
        main.log_library_versions()
    assert version_line(caplog) == expected()


@pytest.mark.parametrize("missing", NAMES)
def test_a_missing_package_says_not_installed(monkeypatch, caplog, missing):
    fake_version(monkeypatch, failing=missing, error=PackageNotFoundError(missing))
    with caplog.at_level(logging.INFO):
        main.log_library_versions()
    assert version_line(caplog) == expected(**{missing: "not installed"})


def test_a_metadata_call_that_raises_says_unknown_and_does_not_leak_the_error(monkeypatch, caplog):
    fake_version(monkeypatch, failing="pyvo", error=OSError("SECRET-PATH"))
    with caplog.at_level(logging.INFO):
        main.log_library_versions()
    assert version_line(caplog) == expected(pyvo="unknown")
    assert "SECRET" not in caplog.text


def test_the_real_metadata_lookup_does_not_raise(caplog):
    with caplog.at_level(logging.INFO):
        main.log_library_versions()
    line = version_line(caplog)
    assert all(f"{name}=" in line for name in NAMES)


@pytest.mark.asyncio
async def test_app_startup_logs_the_line_once(monkeypatch, caplog):
    monkeypatch.setattr(main.settings, "app_env", "test")       # no scheduler
    monkeypatch.setitem(sys.modules, "rag.chain", SimpleNamespace(warm_up=lambda: None))
    fake_version(monkeypatch)

    with caplog.at_level(logging.INFO):
        async with main.lifespan(main.app):
            pass

    assert version_line(caplog) == expected()
