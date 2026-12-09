"""Tests for bridge token authentication, rotation and revocation.

These exercise the connection handshake with a real loopback WebSocket server,
so an unauthenticated peer can be shown to get no session and no dispatch.
"""

from __future__ import annotations

import asyncio
import json
import socket

import websockets

from dcc_mcp_godot import bridge
from dcc_mcp_godot.bridge_auth import (
    TOKEN_HELLO_FIELD,
    generate_token,
    read_token_file,
    revoke_token_file,
    token_matches,
    write_token_file,
)


def _free_port() -> int:
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        return int(reservation.getsockname()[1])


def test_generated_token_is_high_entropy() -> None:
    first = generate_token()
    second = generate_token()
    assert len(first) >= 32
    assert first != second
    assert token_matches(first, first)
    assert not token_matches(second, first)
    assert not token_matches(None, first)
    assert not token_matches("", first)


def test_token_file_roundtrip_and_revocation(tmp_path) -> None:
    path = tmp_path / "bridge.token"
    token = generate_token()
    write_token_file(path, token)
    assert read_token_file(path) == token
    assert revoke_token_file(path) is True
    assert read_token_file(path) is None
    assert revoke_token_file(path) is False


def test_rotate_changes_active_token(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(bridge, "_bridge", None)
    monkeypatch.setenv(bridge.TOKEN_ENV, generate_token())
    monkeypatch.setattr(bridge, "default_token_file", lambda: tmp_path / "token")
    monkeypatch.setattr(bridge, "load_or_create_token", lambda _path: generate_token())
    started = bridge.get_bridge()
    assert isinstance(started, bridge.GodotDccBridge)
    original = started._auth_token

    new_token = bridge.rotate_bridge_token(tmp_path / "token")
    assert new_token != original
    assert started._auth_token == new_token
    assert started._authenticated_peers == set()

    bridge.stop_bridge()


def test_revoke_refuses_all_connections_until_rotated(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(bridge, "_bridge", None)
    monkeypatch.setenv(bridge.TOKEN_ENV, generate_token())
    monkeypatch.setattr(bridge, "default_token_file", lambda: tmp_path / "token")
    monkeypatch.setattr(bridge, "load_or_create_token", lambda _path: generate_token())
    started = bridge.get_bridge()
    assert isinstance(started, bridge.GodotDccBridge)
    assert started.requires_auth()

    bridge.revoke_bridge_token(tmp_path / "token")
    assert started._auth_token is started._AUTH_REVOKED
    assert not started._peer_is_authenticated(object())
    bridge.stop_bridge()


def test_external_token_file_rotation_invalidates_live_bridge(tmp_path) -> None:
    """A CLI rotation in another process must invalidate a connected editor."""
    path = tmp_path / "shared.token"
    first, second = generate_token(), generate_token()
    write_token_file(path, first)
    port = _free_port()
    running = bridge.GodotDccBridge(host="127.0.0.1", port=port)
    running._token_file = path
    running.set_auth_token(first)
    running.connect(wait_for_dcc=False)

    async def probe() -> None:
        async with websockets.connect(f"ws://127.0.0.1:{port}") as websocket:
            await websocket.send(
                json.dumps({"type": "hello", "client": "godot", TOKEN_HELLO_FIELD: first})
            )
            assert (
                json.loads(await asyncio.wait_for(websocket.recv(), timeout=2.0))["type"]
                == "hello_ack"
            )
            deadline = asyncio.get_running_loop().time() + 2.0
            while not running.is_connected() and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.01)
            assert running.is_connected()

            # Simulate the CLI rewriting the shared token file in another process.
            write_token_file(path, second)
            assert running.sync_token_file() is True
            assert running._authenticated_peers == set()
            await asyncio.wait_for(websocket.wait_closed(), timeout=2.0)

        # The live bridge now requires the new token.
        async with websockets.connect(f"ws://127.0.0.1:{port}") as stale:
            await stale.send(
                json.dumps({"type": "hello", "client": "godot", TOKEN_HELLO_FIELD: first})
            )
            denied = json.loads(await asyncio.wait_for(stale.recv(), timeout=2.0))
            assert denied["type"] == "auth_required"
        async with websockets.connect(f"ws://127.0.0.1:{port}") as fresh:
            await fresh.send(
                json.dumps({"type": "hello", "client": "godot", TOKEN_HELLO_FIELD: second})
            )
            assert (
                json.loads(await asyncio.wait_for(fresh.recv(), timeout=2.0))["type"] == "hello_ack"
            )

    try:
        asyncio.run(probe())
    finally:
        running.disconnect()


def test_unauthenticated_peer_is_rejected_without_a_session() -> None:
    port = _free_port()
    running = bridge.GodotDccBridge(host="127.0.0.1", port=port)
    running.set_auth_token("correct-horse-battery-staple")
    running.connect(wait_for_dcc=False)

    async def probe() -> None:
        async with websockets.connect(f"ws://127.0.0.1:{port}") as websocket:
            await websocket.send(
                json.dumps({"type": "hello", "client": "intruder", "version": "4.x"})
            )
            reply = json.loads(await asyncio.wait_for(websocket.recv(), timeout=2.0))
            assert reply["type"] == "auth_required"
            assert reply["authorized"] is False
            assert reply["reason"] == "invalid_token"

    try:
        asyncio.run(probe())
        assert not running.is_connected()
    finally:
        running.disconnect()


def test_authenticated_peer_gets_a_session() -> None:
    port = _free_port()
    token = generate_token()
    running = bridge.GodotDccBridge(host="127.0.0.1", port=port)
    running.set_auth_token(token)
    running.connect(wait_for_dcc=False)

    async def probe() -> None:
        async with websockets.connect(f"ws://127.0.0.1:{port}") as websocket:
            await websocket.send(
                json.dumps(
                    {
                        "type": "hello",
                        "client": "godot",
                        "version": "4.x",
                        TOKEN_HELLO_FIELD: token,
                    }
                )
            )
            reply = json.loads(await asyncio.wait_for(websocket.recv(), timeout=2.0))
            assert reply["type"] == "hello_ack"
            deadline = asyncio.get_running_loop().time() + 2.0
            while not running.is_connected() and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.01)
            assert running.is_connected()

    try:
        asyncio.run(probe())
    finally:
        running.disconnect()


def test_rotation_revokes_an_existing_session() -> None:
    port = _free_port()
    token = generate_token()
    running = bridge.GodotDccBridge(host="127.0.0.1", port=port)
    running.set_auth_token(token)
    running.connect(wait_for_dcc=False)

    async def probe() -> None:
        async with websockets.connect(f"ws://127.0.0.1:{port}") as websocket:
            await websocket.send(
                json.dumps({"type": "hello", "client": "godot", TOKEN_HELLO_FIELD: token})
            )
            reply = json.loads(await asyncio.wait_for(websocket.recv(), timeout=2.0))
            assert reply["type"] == "hello_ack"
            deadline = asyncio.get_running_loop().time() + 2.0
            while not running.is_connected() and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.01)
            assert running.is_connected()

            # Rotate while the editor is connected: the live session is dropped,
            # so the editor socket is closed and must reconnect with the new token.
            new_token = generate_token()
            running.set_auth_token(new_token)
            assert running._authenticated_peers == set()
            await asyncio.wait_for(websocket.wait_closed(), timeout=2.0)

        # A fresh connection with the stale token is refused; the new one works.
        async with websockets.connect(f"ws://127.0.0.1:{port}") as stale:
            await stale.send(
                json.dumps({"type": "hello", "client": "godot", TOKEN_HELLO_FIELD: token})
            )
            denied = json.loads(await asyncio.wait_for(stale.recv(), timeout=2.0))
            assert denied["type"] == "auth_required"
            assert denied["reason"] == "invalid_token"
        async with websockets.connect(f"ws://127.0.0.1:{port}") as fresh:
            await fresh.send(
                json.dumps({"type": "hello", "client": "godot", TOKEN_HELLO_FIELD: new_token})
            )
            accepted = json.loads(await asyncio.wait_for(fresh.recv(), timeout=2.0))
            assert accepted["type"] == "hello_ack"

    try:
        asyncio.run(probe())
    finally:
        running.disconnect()


def test_idle_session_dropped_by_cross_process_rotation_without_message(tmp_path) -> None:
    """An idle editor must lose its session when another process rotates the token.

    No message is sent by the editor after hello and ``sync_token_file`` is
    never called by the test: the bridge's own watchdog must notice the file
    change and close the authenticated socket.
    """
    path = tmp_path / "shared.token"
    first, second = generate_token(), generate_token()
    write_token_file(path, first)
    port = _free_port()
    running = bridge.GodotDccBridge(host="127.0.0.1", port=port)
    running._token_file = path
    running._token_poll_interval = 0.05
    running.set_auth_token(first)
    running.connect(wait_for_dcc=False)

    async def probe() -> None:
        async with websockets.connect(f"ws://127.0.0.1:{port}") as websocket:
            await websocket.send(
                json.dumps({"type": "hello", "client": "godot", TOKEN_HELLO_FIELD: first})
            )
            assert (
                json.loads(await asyncio.wait_for(websocket.recv(), timeout=2.0))["type"]
                == "hello_ack"
            )
            deadline = asyncio.get_running_loop().time() + 2.0
            while not running.is_connected() and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.01)
            assert running.is_connected()

            # Rotate in a separate process. The editor sends nothing and the
            # test never calls sync_token_file: the watchdog must close it.
            write_token_file(path, second)
            await asyncio.wait_for(websocket.wait_closed(), timeout=3.0)
            assert running._auth_token == second
            assert running._authenticated_peers == set()

    try:
        asyncio.run(probe())
    finally:
        running.disconnect()


def test_idle_session_dropped_by_cross_process_revocation(tmp_path) -> None:
    """An idle editor must lose its session when another process revokes the token."""
    path = tmp_path / "shared.token"
    token = generate_token()
    write_token_file(path, token)
    port = _free_port()
    running = bridge.GodotDccBridge(host="127.0.0.1", port=port)
    running._token_file = path
    running._token_poll_interval = 0.05
    running.set_auth_token(token)
    running.connect(wait_for_dcc=False)

    async def probe() -> None:
        async with websockets.connect(f"ws://127.0.0.1:{port}") as websocket:
            await websocket.send(
                json.dumps({"type": "hello", "client": "godot", TOKEN_HELLO_FIELD: token})
            )
            assert (
                json.loads(await asyncio.wait_for(websocket.recv(), timeout=2.0))["type"]
                == "hello_ack"
            )
            deadline = asyncio.get_running_loop().time() + 2.0
            while not running.is_connected() and asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(0.01)
            assert running.is_connected()

            # Revoke in a separate process while the editor is completely idle.
            revoke_token_file(path)
            await asyncio.wait_for(websocket.wait_closed(), timeout=3.0)
            assert running._auth_token is running._AUTH_REVOKED

    try:
        asyncio.run(probe())
    finally:
        running.disconnect()
