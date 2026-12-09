"""Tests for bridge token authentication, rotation and revocation.

These exercise the connection handshake with a real loopback WebSocket server,
so an unauthenticated peer can be shown to get no session and no dispatch.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
from pathlib import Path

import pytest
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


def test_token_file_rejects_symlink_and_non_owner_file(tmp_path) -> None:
    """A credential must not be adopted from a symlink or a foreign-owned file."""
    real = tmp_path / "real.token"
    token = generate_token()
    write_token_file(real, token)

    link = tmp_path / "link.token"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation is not permitted")
    # A symlinked credential path is never adopted.
    assert read_token_file(link) is None

    # A file that is group-readable is not private on POSIX.
    if os.name != "nt":
        real.chmod(0o644)
        try:
            assert read_token_file(real) is None
        finally:
            real.chmod(0o600)


def test_non_ascii_token_is_compared_as_utf8_bytes() -> None:
    """Non-ASCII credentials must still authenticate (constant-time)."""
    from dcc_mcp_godot.bridge_auth import token_matches

    token = "secret-令牌-🔑"
    assert token_matches(token, token)
    assert not token_matches("other", token)


def test_rotate_changes_active_token(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(bridge, "_bridge", None)
    monkeypatch.delenv(bridge.TOKEN_ENV, raising=False)
    monkeypatch.setattr(bridge, "default_token_file", lambda: tmp_path / "token")
    initial = generate_token()
    write_token_file(tmp_path / "token", initial)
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
    monkeypatch.delenv(bridge.TOKEN_ENV, raising=False)
    monkeypatch.setattr(bridge, "default_token_file", lambda: tmp_path / "token")
    write_token_file(tmp_path / "token", generate_token())
    started = bridge.get_bridge()
    assert isinstance(started, bridge.GodotDccBridge)
    assert started.requires_auth()

    bridge.revoke_bridge_token(tmp_path / "token")
    assert started._auth_token is started._AUTH_REVOKED
    assert not started._peer_is_authenticated(object())
    bridge.stop_bridge()


def test_rotate_revoke_reject_explicitly_configured_token(tmp_path, monkeypatch) -> None:
    """Rotate/revoke must not report success on an environment-backed token.

    With DCC_MCP_GODOT_BRIDGE_TOKEN set, rewriting the file changes nothing the
    bridge reads. The commands must refuse instead of silently doing nothing.
    """
    monkeypatch.setattr(bridge, "_bridge", None)
    monkeypatch.setenv(bridge.TOKEN_ENV, generate_token())
    monkeypatch.setattr(bridge, "default_token_file", lambda: tmp_path / "token")
    started = bridge.get_bridge()
    assert started._explicit_token is True
    with pytest.raises(bridge.BridgeTokenConfigurationError):
        bridge.rotate_bridge_token(tmp_path / "token")
    with pytest.raises(bridge.BridgeTokenConfigurationError):
        bridge.revoke_bridge_token(tmp_path / "token")
    assert started.requires_auth()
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


def test_hello_authenticated_with_stale_token_is_not_admitted_after_rotation() -> None:
    """A rotation between the hello token check and handshake must not admit it.

    The credential generation is snapshotted atomically with the token check;
    a rotation in between changes the generation, so the socket is registered
    neither as an authenticated peer nor as a live session.
    """
    port = _free_port()
    token = generate_token()
    running = bridge.GodotDccBridge(host="127.0.0.1", port=port)
    running.set_auth_token(token)
    _original_handle_hello = running._handle_hello

    async def rotate_during_handshake(message, ws, generation=None):
        # Simulate a rotation landing after the token was checked but before the
        # core registered the session (the race the generation guard closes).
        running.set_auth_token(generate_token())
        await _original_handle_hello(message, ws, generation)

    running._handle_hello = rotate_during_handshake  # type: ignore[method-assign]
    running.connect(wait_for_dcc=False)

    async def probe() -> None:
        async with websockets.connect(f"ws://127.0.0.1:{port}") as websocket:
            await websocket.send(
                json.dumps({"type": "hello", "client": "godot", TOKEN_HELLO_FIELD: token})
            )
            # The core sends hello_ack while registering the socket; the guard
            # must immediately tear the stale session down afterwards.
            await asyncio.wait_for(websocket.recv(), timeout=2.0)
            await asyncio.wait_for(websocket.wait_closed(), timeout=2.0)

        # No authenticated peer and no connected session may remain.
        await asyncio.sleep(0.05)
        assert running._authenticated_peers == set()
        assert not running.is_connected()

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


def test_default_token_file_uses_private_directory(monkeypatch, tmp_path) -> None:
    """The default credential must live in an owner-only private directory.

    Placing the token directly in a world-writable temp root (POSIX /tmp, mode
    1777) makes the watchdog reject it on every poll and self-revoke auth.
    """
    from dcc_mcp_godot import bridge_auth

    monkeypatch.setenv(bridge_auth.TOKEN_FILE_ENV, "")
    monkeypatch.setattr(bridge_auth.tempfile, "gettempdir", lambda: str(tmp_path))
    token_file = bridge_auth.default_token_file()
    assert token_file.parent.name.startswith(bridge_auth._DEFAULT_TOKEN_DIR_NAME + "-")
    assert token_file.name == bridge_auth._DEFAULT_TOKEN_FILE_NAME
    token = bridge_auth.load_or_create_token(token_file)
    assert bridge_auth.read_token_file(token_file) == token
    if os.name != "nt":
        assert token_file.parent.stat().st_mode & 0o077 == 0


def test_default_token_dir_is_per_account(monkeypatch, tmp_path) -> None:
    """Two accounts sharing a temp root must not resolve to the same directory."""
    from dcc_mcp_godot import bridge_auth

    monkeypatch.setenv(bridge_auth.TOKEN_FILE_ENV, "")
    monkeypatch.setattr(bridge_auth.tempfile, "gettempdir", lambda: str(tmp_path))
    # Fake account names cannot map to Windows SIDs; the ACL policy is covered
    # separately, so stub it here to isolate the per-user path derivation.
    monkeypatch.setattr(bridge_auth, "_apply_private_acl", lambda _p: None)
    monkeypatch.setattr(bridge_auth, "_acl_is_private", lambda _p: True)
    monkeypatch.setattr(bridge_auth.getpass, "getuser", lambda: "alice")
    first = bridge_auth.default_token_dir()
    monkeypatch.setattr(bridge_auth.getpass, "getuser", lambda: "bob")
    second = bridge_auth.default_token_dir()
    assert first != second
    assert "alice" in first.name and "bob" in second.name


def test_write_token_file_does_not_reopen_pathname(monkeypatch, tmp_path) -> None:
    """Credential bytes must go through the mkstemp descriptor, not a re-open."""
    from dcc_mcp_godot import bridge_auth

    monkeypatch.setattr(
        Path,
        "open",
        lambda self, *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("token file was reopened by path")
        ),
    )
    path = tmp_path / "bridge.token"
    token = bridge_auth.generate_token()
    bridge_auth.write_token_file(path, token)
    descriptor = os.open(path, os.O_RDONLY)
    try:
        assert os.read(descriptor, 4096).decode("utf-8") == token
    finally:
        os.close(descriptor)


def test_write_token_file_rejects_world_writable_parent(tmp_path) -> None:
    """A rotation into a directory the reader rejects must fail before writing."""
    from dcc_mcp_godot import bridge_auth

    if os.name == "nt":
        pytest.skip("POSIX mode bits are not meaningful on Windows")
    unsafe = tmp_path / "shared"
    unsafe.mkdir()
    unsafe.chmod(0o777)
    try:
        with pytest.raises(bridge_auth.BridgeAuthError):
            bridge_auth.write_token_file(unsafe / "bridge.token", bridge_auth.generate_token())
        assert not (unsafe / "bridge.token").exists()
    finally:
        unsafe.chmod(0o700)


def test_read_token_file_rejects_acl_without_current_user(monkeypatch, tmp_path) -> None:
    """A credential with a shared ACL must be rejected on Windows."""
    from dcc_mcp_godot import bridge_auth

    token = bridge_auth.generate_token()
    path = tmp_path / "shared.token"
    path.write_text(token, encoding="utf-8")
    monkeypatch.setattr(bridge_auth.os, "name", "nt")
    monkeypatch.setattr(bridge_auth, "_token_parent_is_private", lambda _p: True)
    monkeypatch.setattr(bridge_auth, "_acl_is_private", lambda _p: False)
    assert bridge_auth.read_token_file(path) is None
