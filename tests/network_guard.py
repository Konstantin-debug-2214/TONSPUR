"""Blocks and records every attempt to open a network connection in this process.

Used by the privacy tests: with the guard in place nothing can leave the computer, and
the list shows what would have. Name lookups (DNS) count as attempts as well.
"""

import socket
from typing import Any

import pytest


class NetworkGuard:
    def __init__(self) -> None:
        self.attempts: list[str] = []

    def hosts(self) -> set[str]:
        return {attempt.split(":")[0] for attempt in self.attempts}

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def refuse(target: object) -> OSError:
            self.attempts.append(_describe(target))
            return OSError(f"network blocked by the test: {_describe(target)}")

        def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
            raise refuse((host, port))

        def create_connection(address: Any, *args: Any, **kwargs: Any) -> Any:
            raise refuse(address)

        def connect(self_: socket.socket, address: Any) -> None:
            raise refuse(address)

        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
        monkeypatch.setattr(socket, "create_connection", create_connection)
        monkeypatch.setattr(socket.socket, "connect", connect)
        monkeypatch.setattr(socket.socket, "connect_ex", connect)


def _describe(target: object) -> str:
    if isinstance(target, tuple) and len(target) >= 2:
        return f"{target[0]}:{target[1]}"
    return str(target)
