"""The version of Tonspur as the running program sees it."""

from importlib.metadata import version

__all__ = ["app_version"]


def app_version() -> str:
    """The version from the package metadata (tonspur-<version>.dist-info, written from
    pyproject.toml), e.g. "1.1.0". The one source at runtime: the info field of the GUI,
    ``tonspur --version``, ``tonspur-gui --version`` and the User-Agent of the online
    search all read it here, and packaging/smoke_test.py checks it in both programs."""
    return version("tonspur")
