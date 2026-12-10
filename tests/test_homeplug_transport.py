"""Tests for the HomePlug transport's socket lifecycle (#Durchsicht)."""

import socket
from unittest import mock

import pytest

from custom_components.powerline.homeplug._base import _HomeplugBase


def test_open_socket_closes_socket_when_bind_fails(monkeypatch):
    """A socket that fails to bind must be closed before the next retry:
    otherwise every failing open leaks one file descriptor per attempt."""
    base = _HomeplugBase(interface="fake0")
    closed = []
    fake = mock.MagicMock(spec=socket.socket)
    fake.bind.side_effect = OSError("interface gone")
    fake.close.side_effect = lambda: closed.append(True)

    monkeypatch.setattr(
        "custom_components.powerline.homeplug._base.socket.socket",
        lambda *args, **kwargs: fake,
    )
    monkeypatch.setattr(
        "custom_components.powerline.homeplug._base.time.sleep", lambda s: None
    )

    with pytest.raises(OSError):
        base._open_socket(0x88E1)

    # 1 initial attempt + 2 retries, each closing its failed socket.
    assert len(closed) == 3
