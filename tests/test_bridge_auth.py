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
    # get_bridge() publishes the resolved path via TOKEN_FILE_ENV; this test's
    # monkeypatch must own the variable so teardown restores it (or removes it).
    monkeypatch.delenv(bridge.TOKEN_FILE_ENV, raising=False)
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
    monkeypatch.delenv(bridge.TOKEN_FILE_ENV, raising=False)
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
    # This test drives the sync manually; keep the watchdog from applying the
    # rotation first, which would make sync_token_file() correctly return False
    # because no change remains. Watchdog-only rotation has its own test.
    running._token_poll_interval = 60.0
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


def test_acl_is_private_decodes_getace_header(monkeypatch, tmp_path) -> None:
    """GetAce returns ((type, flags), mask, sid); a shared grant must be refused."""
    from dcc_mcp_godot import bridge_auth

    class _FakeDacl:
        def __init__(self, entries):
            self.entries = entries

        def GetAceCount(self):
            return len(self.entries)

        def GetAce(self, index):
            return self.entries[index]

    class _FakeSecurity:
        def __init__(self, dacl):
            self.dacl = dacl

        def GetSecurityDescriptorDacl(self):
            return self.dacl

    fake = bridge_auth.win32security
    if fake is None:
        pytest.skip("pywin32 not installed")
    current = fake.LookupAccountName(None, bridge_auth.getpass.getuser())[0]
    other = fake.ConvertStringSidToSid("S-1-5-21-111-222-333-1001")
    system = fake.ConvertStringSidToSid("S-1-5-18")
    allow = fake.ACCESS_ALLOWED_ACE_TYPE

    private = _FakeSecurity(
        _FakeDacl([((allow, 0), 0x1F01FF, current), ((allow, 0), 0x1F01FF, system)])
    )
    shared = _FakeSecurity(
        _FakeDacl([((allow, 0), 0x1F01FF, current), ((allow, 0), 0x1F01FF, other)])
    )
    monkeypatch.setattr(fake, "GetFileSecurity", lambda _p, _i: private)
    assert bridge_auth._acl_is_private(tmp_path) is True
    monkeypatch.setattr(fake, "GetFileSecurity", lambda _p, _i: shared)
    assert bridge_auth._acl_is_private(tmp_path) is False


def test_token_dir_name_matches_gdscript_normalization(monkeypatch) -> None:
    """Python and the editor must derive the same per-account directory name."""
    from dcc_mcp_godot import bridge_auth

    monkeypatch.setattr(bridge_auth.getpass, "getuser", lambda: "René")
    name = bridge_auth._token_dir_name()
    # Non-ASCII letters are replaced with '_' just like [^A-Za-z0-9_-] in GDScript.
    assert name == "dcc-mcp-godot-Ren_"
    assert name.isascii()


def test_read_token_file_rejects_fifo_without_opening(monkeypatch, tmp_path) -> None:
    """A non-regular credential must be rejected before a blocking open."""
    from dcc_mcp_godot import bridge_auth

    if os.name == "nt":
        pytest.skip("FIFO test is POSIX-only")
    path = tmp_path / "bridge.token"
    os.mkfifo(path)
    monkeypatch.setattr(bridge_auth, "_token_parent_is_private", lambda _p: True)

    def _forbid_open(*_args, **_kwargs):
        raise AssertionError("blocking open on a non-regular credential")

    monkeypatch.setattr(bridge_auth.os, "open", _forbid_open)
    assert bridge_auth._read_token_file_once(path) == (None, False)


def test_read_token_file_retries_after_concurrent_rotation(monkeypatch, tmp_path) -> None:
    """A rotation landing between lstat and open must be retried, not revoked."""
    from dcc_mcp_godot import bridge_auth

    path = tmp_path / "bridge.token"
    token = bridge_auth.generate_token()
    bridge_auth.write_token_file(path, token)
    monkeypatch.setattr(bridge_auth, "_token_parent_is_private", lambda _p: True)

    real_read = bridge_auth._read_token_file_once
    calls = {"n": 0}

    def flaky(_path):
        calls["n"] += 1
        if calls["n"] == 1:
            return None, True  # simulate a swap
        return real_read(_path)

    monkeypatch.setattr(bridge_auth, "_read_token_file_once", flaky)
    assert bridge_auth.read_token_file(path) == token
    assert calls["n"] == 2


def test_read_token_file_fails_closed_when_rotation_never_settles(monkeypatch, tmp_path) -> None:
    """A path that keeps swapping returns None instead of an unverified token."""
    from dcc_mcp_godot import bridge_auth

    monkeypatch.setattr(bridge_auth, "_token_parent_is_private", lambda _p: True)
    monkeypatch.setattr(bridge_auth, "_read_token_file_once", lambda _p: (None, True))
    assert bridge_auth.read_token_file(tmp_path / "bridge.token") is None


def test_rotation_starts_watchdog_when_bridge_becomes_file_backed(tmp_path, monkeypatch) -> None:
    """In-process rotation must start polling on a bridge that began disabled."""
    port = _free_port()
    running = bridge.GodotDccBridge(host="127.0.0.1", port=port)
    # Started without a token file and without a watchdog (auth disabled).
    assert running._token_file is None
    assert running._token_watchdog is None

    target = tmp_path / "token"
    written = generate_token()

    class _Loop:
        def is_closed(self):
            return False

        def call_soon_threadsafe(self, callback, *args):
            callback(*args)  # rotation runs on the test thread; apply in place

        def create_task(self, coro):
            coro.close()  # avoid an un-awaited coroutine warning
            return object()

    running._loop = _Loop()
    # The watchdog coroutine is closed by the fake loop above without running,
    # so a plain sentinel suffices. asyncio.Event() calls get_event_loop() on
    # Python 3.9 and raises when this synchronous test has no current loop.
    running._shutdown_event = object()
    monkeypatch.setattr(bridge, "_bridge", running)
    monkeypatch.setattr(bridge, "default_token_file", lambda: target)
    monkeypatch.delenv(bridge.TOKEN_ENV, raising=False)
    monkeypatch.setattr(bridge, "generate_token", lambda: written)

    bridge.rotate_bridge_token()
    assert running._token_file == target
    assert running._token_watchdog is not None


def test_token_matches_rejects_unencodable_presented() -> None:
    """An unpaired surrogate must return False, not raise UnicodeEncodeError."""
    from dcc_mcp_godot import bridge_auth

    surrogate = "\ud800" + "x" * 40
    assert bridge_auth.token_matches(surrogate, "a" * 40) is False


def test_read_token_file_rejects_oversized_credential(tmp_path) -> None:
    """An oversized owner-only file must be rejected without full decode."""
    from dcc_mcp_godot import bridge_auth

    path = tmp_path / "bridge.token"
    path.write_bytes(b"x" * (bridge_auth.TOKEN_MAX_BYTES + 1))
    os.chmod(path, 0o600)
    assert bridge_auth.read_token_file(path) is None


def test_revocation_persists_across_restart(tmp_path, monkeypatch) -> None:
    """A revoked token file must not be silently reissued on restart."""
    from dcc_mcp_godot import bridge_auth

    path = tmp_path / "bridge.token"
    bridge_auth.write_token_file(path, bridge_auth.generate_token())
    assert bridge_auth.revoke_token_file(path) is True
    with pytest.raises(bridge_auth.BridgeAuthError):
        bridge_auth.load_or_create_token(path)
    # Rotation clears the marker, so a new token can be issued.
    token = bridge_auth.generate_token()
    bridge_auth.write_token_file(path, token)
    assert bridge_auth.load_or_create_token(path) == token
