import socket
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def forbid_real_network(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError(
            "Offline tests must never contact DS, RAGFlow or another service"
        )

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)


@pytest.fixture(autouse=True)
def current_user():
    from deerflow.runtime.user_context import reset_current_user, set_current_user

    token = set_current_user(SimpleNamespace(id="default"))
    try:
        yield
    finally:
        reset_current_user(token)
