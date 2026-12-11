"""Loopback WebSocket bridge shared by the MCP server and Godot plugin."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
import threading
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeoutError
from pathlib import Path
from typing import Any, Protocol

from dcc_mcp_core.bridge import BridgeConnectionError, BridgeRpcError, BridgeTimeoutError, DccBridge

from .bridge_auth import (
    TOKEN_ENV,
    TOKEN_FILE_ENV,
    TOKEN_HELLO_FIELD,
    default_token_file,
    generate_token,
    load_or_create_token,
    read_token_file,
    revoke_token_file,
    token_matches,
    write_token_file,
)

logger = logging.getLogger(__name__)

# Upper bound for the bridge event loop to confirm a cancellation that a
# calling thread requested with ``call_soon_threadsafe``.  The confirmation is
# normally in the microsecond range; the bound only keeps a stalled or stopped
# loop from blocking the caller forever.
_TERMINAL_CANCEL_SYNC_TIMEOUT = 1.0
# How often the bridge checks the shared token file for a cross-process
# rotation/revocation while no editor message is arriving. Short enough that an
# idle authenticated session is dropped promptly, long enough to stay idle.
TOKEN_FILE_POLL_INTERVAL = 0.5
# Entire UTF-8 JSON messages, not source characters. Old addons retain Godot's
# default 65,535-byte receive buffer until their own connection advertises more.
MAX_BRIDGE_MESSAGE_BYTES = 1024 * 1024
LEGACY_BRIDGE_MESSAGE_BYTES = 65535
BRIDGE_MESSAGE_TOO_LARGE = -32005

_bridge: DccBridge | None = None
_lock = threading.Lock()


class BridgeTokenConfigurationError(RuntimeError):
    """Raised when rotate/revoke cannot affect an explicitly configured token."""


class HostCommitGuard(Protocol):
    """One-shot cancellation claim evaluated where a host mutation is sent."""

    def claim(self) -> None: ...


class _GuardedSendState:
    """Arbitrate a terminal timeout against host-side mutation authorization."""

    def __init__(self, guard: HostCommitGuard, request_id: str | int) -> None:
        self.guard = guard
        self.request_id = request_id
        self._lock = threading.Lock()
        self._terminal = False
        self._authorized = False
        self._task: asyncio.Task[Any] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._target: Any = None
        self._request_digest = ""
        self.pinned = False

    def bind(
        self,
        task: asyncio.Task[Any],
        loop: asyncio.AbstractEventLoop,
        target: Any,
        request_digest: str,
        *,
        pinned: bool = False,
    ) -> bool:
        with self._lock:
            if self._terminal:
                return False
            self._task = task
            self._loop = loop
            self._target = target
            self._request_digest = request_digest
            self.pinned = pinned
            return True

    def authorize(
        self,
        target: Any,
        request_id: str | int,
        request_digest: str,
    ) -> tuple[bool, str, BaseException | None]:
        """Atomically claim ownership only after the host asks to mutate."""
        with self._lock:
            if self._terminal:
                return False, "request_terminal", None
            if (
                self._target is not target
                or self.request_id != request_id
                or self._request_digest != request_digest
            ):
                return False, "request_identity_mismatch", None
            if self._authorized:
                return False, "request_already_authorized", None
            try:
                self.guard.claim()
            except BaseException as exc:
                self._terminal = True
                return False, "commit_guard_rejected", exc
            self._authorized = True
            return True, "authorized", None

    def terminate_if_unclaimed(self, *, await_cancellation: bool = False) -> bool:
        """Make an unclaimed request terminal, or preserve an owned commit.

        With ``await_cancellation`` the call blocks until the bridge event loop
        has actually applied the cancellation of an in-flight send.  The caller
        is about to report a terminal timeout, and a send that is only
        scheduled for cancellation may still complete on the wire afterwards.
        """
        task: asyncio.Task[Any] | None
        loop: asyncio.AbstractEventLoop | None
        with self._lock:
            if self._authorized:
                return False
            if self._terminal:
                return True
            self._terminal = True
            task = self._task
            loop = self._loop
        self._cancel_wire_send(task, loop, await_cancellation=await_cancellation)
        return True

    @staticmethod
    def _cancel_wire_send(
        task: asyncio.Task[Any] | None,
        loop: asyncio.AbstractEventLoop | None,
        *,
        await_cancellation: bool,
    ) -> None:
        """Cancel a guarded send, optionally waiting for the loop to apply it."""
        if task is None or loop is None or task.done():
            return
        applied = threading.Event()
        try:
            loop.call_soon_threadsafe(task.cancel)
            # ``call_soon_threadsafe`` is FIFO, so the event is set once the
            # cancellation above has run on the loop and the task is left
            # suspended on a cancelled await: its next resumption raises
            # ``CancelledError`` instead of completing the wire send.
            loop.call_soon_threadsafe(applied.set)
        except RuntimeError:
            # The loop is closed; there is no send left to cancel.
            return
        if await_cancellation:
            applied.wait(_TERMINAL_CANCEL_SYNC_TIMEOUT)

    @property
    def authorized(self) -> bool:
        with self._lock:
            return self._authorized

    def belongs_to(self, target: Any) -> bool:
        with self._lock:
            return self._target is target

    @property
    def needs_terminal_fence(self) -> bool:
        with self._lock:
            return self._target is not None

    def reject_authorization(self) -> None:
        with self._lock:
            self._authorized = False
            self._terminal = True


class GodotDccBridge(DccBridge):
    """Core bridge configured for an editor that may stop polling while idle."""

    _COMMIT_GUARD_PARAM = "__dcc_mcp_commit_guard_id"
    _COMMIT_FENCE_PARAM = "__dcc_mcp_commit_fence"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._commit_guards: dict[str, _GuardedSendState | HostCommitGuard] = {}
        self._commit_guards_lock = threading.Lock()
        self._peer_message_limits: dict[Any, int] = {}
        self._auth_lock = threading.Lock()
        # Three states: DISABLED lets any peer connect (operator opted out),
        # REVOKED refuses every peer until a token is installed, and a string
        # requires that exact token in the hello message.
        self._auth_token: str | None | object = self._AUTH_DISABLED
        self._authenticated_peers: set[Any] = set()
        # Set when authentication is backed by a token file, so a rotation or
        # revocation performed by the CLI in a *different* process can be picked
        # up and applied to this live bridge.
        self._token_file: Path | None = None
        # Cross-process rotation/revocation must take effect for an *idle*
        # editor, not only on its next message. A watchdog on the bridge event
        # loop polls the shared token file and drops stale sessions itself.
        self._token_watchdog: asyncio.Task[Any] | None = None
        self._token_poll_interval = TOKEN_FILE_POLL_INTERVAL
        # Bumped on every credential change. A hello that was authenticated
        # against generation N must not register a session after a rotation to
        # N+1 completes between its token check and its async handshake.
        self._auth_generation = 0
        # True when the bridge's credential came from an explicit environment
        # token rather than the shared file; rotate/revoke must not report
        # success while such a credential remains active.
        self._explicit_token = False

    _AUTH_DISABLED = object()
    _AUTH_REVOKED = object()

    def set_auth_token(self, token: str | object | None) -> None:
        """Install the active token, dropping established sessions.

        Rotation replaces the token and drops authenticated peers so an already
        connected editor loses its live session and must re-authenticate with
        the new credential. Passing ``None`` revokes authentication entirely:
        the bridge then refuses every connection until a new token is installed.
        Passing the internal ``_AUTH_DISABLED`` sentinel disables authentication
        (operator opt-out).
        """
        with self._auth_lock:
            if token is self._AUTH_DISABLED or token is self._AUTH_REVOKED:
                self._auth_token = token
            else:
                self._auth_token = token or self._AUTH_REVOKED
            # Any credential change invalidates in-flight hellos.
            self._auth_generation += 1
            stale_peers = self._authenticated_peers
            self._authenticated_peers = set()
        # Drop the live sockets too. Cleaning the peer set alone would leave the
        # editor's WebSocket open and its bridge session connected, so rotation
        # and revocation would not actually take effect until a reconnect.
        self._drop_peers(stale_peers)

    def _drop_peers(self, peers: set[Any]) -> None:
        """Close live sessions belonging to ``peers`` and fail their requests."""
        if not peers:
            return
        with self._sessions_lock:
            for session in self._sessions.values():
                if getattr(session, "websocket", None) in peers:
                    session.connected = False
                    session.ready = False
                    session.websocket = None
        # Core selects outbound requests via ``_ws`` while ``_connected`` is
        # true. Clearing only the Godot session set leaves a retired socket
        # selectable until its async handler exits, so a new request can be
        # sent to a peer whose credential was just revoked. Detach those
        # fields immediately; the async close below only frees the socket.
        if getattr(self, "_ws", None) in peers:
            self._ws = None
            self._connected = False
        connections = getattr(self, "_dcc_connections", None)
        if connections is not None:
            self._dcc_connections = [ws for ws in connections if ws not in peers]
        with self._pending_lock:
            by_ws = getattr(self, "_pending_websockets", None)
            stale_ids = {
                request_id
                for request_id, ws in (by_ws.items() if by_ws else self._pending.items())
                if ws in peers
            }
            for request_id in stale_ids:
                future = self._pending.pop(request_id, None)
                if by_ws is not None:
                    by_ws.pop(request_id, None)
                if future is not None and not future.done():
                    future.set_exception(BridgeConnectionError("Bridge credentials changed"))
        loop = getattr(self, "_loop", None)
        if loop is None or loop.is_closed():
            return

        async def _close() -> None:
            for ws in peers:
                try:
                    await ws.close(code=1008, reason="credentials changed")
                except Exception:  # pragma: no cover - peer already gone
                    pass

        try:
            asyncio.run_coroutine_threadsafe(_close(), loop)
        except RuntimeError:  # pragma: no cover - loop stopped
            pass

    def sync_token_file(self) -> bool:
        """Re-read the token file and apply external rotation/revocation.

        The ``rotate-token`` / ``revoke-token`` CLI verbs run in a separate
        process from the MCP server that owns a live bridge. Polling the shared
        owner-only file is what makes those commands invalidate an already
        connected editor. Returns ``True`` when the active credential changed.
        """
        with self._auth_lock:
            path = self._token_file
            if path is None:
                return False
            generation = self._auth_generation
        observed = read_token_file(path)
        with self._auth_lock:
            # An in-process rotation/revocation may have completed while the
            # file was being read. A token sampled before that change must not
            # restore an old credential over the new state.
            if self._auth_generation != generation or self._token_file != path:
                return False
            current = self._auth_token
            if observed is None:
                if current is self._AUTH_REVOKED or current is self._AUTH_DISABLED:
                    return False
                changed = True
            else:
                changed = current is not observed and observed != current
        if not changed:
            return False
        self.set_auth_token(observed)
        return True

    def requires_auth(self) -> bool:
        with self._auth_lock:
            return self._auth_token not in (self._AUTH_DISABLED,)

    def _authenticate_hello(self, message: dict[str, Any]) -> tuple[bool, int]:
        """Check the hello token and snapshot the credential generation atomically.

        Returning the generation from the same lock acquisition that reads the
        token closes the gap where a rotation between the check and the async
        handshake could otherwise admit a socket authenticated with the old
        credential.
        """
        with self._auth_lock:
            expected = self._auth_token
            generation = self._auth_generation
        if expected is self._AUTH_DISABLED:
            return True, generation
        if expected is self._AUTH_REVOKED:
            return False, generation
        return token_matches(message.get(TOKEN_HELLO_FIELD), expected), generation

    def _hello_is_authenticated(self, message: dict[str, Any]) -> bool:
        return self._authenticate_hello(message)[0]

    def _auth_generation_snapshot(self) -> int:
        with self._auth_lock:
            return self._auth_generation

    async def _reject_unauthenticated(self, ws: Any, reason: str) -> None:
        """Send a one-shot rejection and close the unauthenticated socket."""
        try:
            await self._send_bounded(
                json.dumps(
                    {"type": "auth_required", "reason": reason, "authorized": False},
                    separators=(",", ":"),
                ),
                ws,
            )
        except Exception:  # pragma: no cover - peer already gone
            pass
        try:
            await ws.close()
        except Exception:  # pragma: no cover - peer already gone
            pass

    def call_with_commit_guard(
        self,
        guard: HostCommitGuard,
        method: str,
        **params: Any,
    ) -> Any:
        """Authorize one exact typed-action commit at the host mutation boundary."""
        if method != "capability.commit_typed_action":
            raise ValueError("A guarded Godot call must be a typed-action commit")
        if not self._connected:
            raise BridgeConnectionError("No DCC plugin is connected.")
        guard_id = secrets.token_hex(16)
        request_id = self._next_request_id()
        state = _GuardedSendState(guard, request_id)
        with self._commit_guards_lock:
            if self._commit_guards:
                raise BridgeConnectionError("A previous Godot commit fence is still unresolved")
            self._commit_guards[guard_id] = state
        pending = Future()
        # Core 0.22+ rejects a response whose websocket differs from the one
        # recorded when the request was registered.  Bind the guarded request
        # to the connection that is active at dispatch time, exactly as
        # DccBridge.call() does, otherwise the host's response is silently
        # dropped and this guarded call waits until timeout.  Older Core
        # releases have no such ownership map, so degrade gracefully there.
        target_ws = getattr(self, "_ws", None)
        pending_websockets = getattr(self, "_pending_websockets", None)
        with self._pending_lock:
            self._pending[request_id] = pending
            if pending_websockets is not None:
                pending_websockets[request_id] = target_ws
        params[self._COMMIT_GUARD_PARAM] = guard_id
        message = {
            "type": "request",
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params,
        }
        send_future: Future | None = None
        terminal_timeout = False
        try:
            if target_ws is None:
                raise BridgeConnectionError("Godot host disconnected before guarded commit")
            send_future = asyncio.run_coroutine_threadsafe(
                self._send(json.dumps(message, separators=(",", ":")), pinned_ws=target_ws),
                self._loop,
            )
            try:
                result = pending.result(timeout=self._timeout)
            except FutureTimeoutError as exc:
                if state.terminate_if_unclaimed(await_cancellation=True):
                    terminal_timeout = True
                    raise BridgeTimeoutError(
                        f"Method '{method}' (id={request_id}) timed out after "
                        f"{self._timeout}s before host commit authorization."
                    ) from exc
                # The host won the atomic authorization race. Cancellation no
                # longer owns this mutation, so wait for its definitive result
                # or for the pinned connection to be lost.
                result = pending.result()
            if not state.authorized:
                raise BridgeConnectionError(
                    "Godot host returned a guarded result without commit authorization"
                )
            return result
        finally:
            if terminal_timeout:
                if send_future is not None:
                    send_future.cancel()
                # Keep the exact terminal fence until the pinned host presents
                # its late intent (which is denied) or that connection closes.
                if not state.needs_terminal_fence:
                    with self._commit_guards_lock:
                        self._commit_guards.pop(guard_id, None)
            else:
                state.terminate_if_unclaimed()
                with self._commit_guards_lock:
                    self._commit_guards.pop(guard_id, None)
            with self._pending_lock:
                self._pending.pop(request_id, None)
                pending_websockets = getattr(self, "_pending_websockets", None)
                if pending_websockets is not None:
                    pending_websockets.pop(request_id, None)

    async def _send(self, text: str, ws: Any = None, pinned_ws: Any = None) -> None:
        """Send wire text, optionally pinned to a specific guarded socket.

        ``ws`` is the explicit target override used by the Core send path;
        ``pinned_ws`` additionally locks the guarded request's response owner,
        state binding and dispatch target to the same socket so a later
        ``hello`` on a second plugin cannot split the request from its reply.
        """
        if ws is not None:
            await self._send_bounded(text, ws)
            return
        try:
            message = json.loads(text)
        except (TypeError, ValueError):
            await self._send_bounded(text, ws)
            return
        params = message.get("params")
        guard_id = params.pop(self._COMMIT_GUARD_PARAM, None) if isinstance(params, dict) else None
        if not isinstance(guard_id, str):
            await self._send_bounded(text, ws)
            return
        with self._commit_guards_lock:
            stored = self._commit_guards.get(guard_id)
        state: _GuardedSendState | None
        if isinstance(stored, _GuardedSendState):
            state = stored
        else:
            state = None
        # A pinned guarded request must use the same socket for its ownership
        # record (registered by the caller), its state binding and its wire
        # send.  Re-reading ``self._ws`` here would let a second plugin's
        # ``hello`` redirect the send away from the recorded response owner.
        target = pinned_ws if pinned_ws is not None else self._ws
        request_digest = self._guarded_request_digest(message)
        current_task = asyncio.current_task()
        if state is not None and (
            current_task is None
            or target is None
            or not state.bind(
                current_task,
                asyncio.get_running_loop(),
                target,
                request_digest,
                pinned=pinned_ws is not None,
            )
        ):
            return
        params[self._COMMIT_FENCE_PARAM] = {
            "guard_id": guard_id,
            "request_id": message.get("id"),
            "request_digest": request_digest,
        }
        try:
            if state is None:
                raise RuntimeError("Godot host commit guard is missing")
            if target is None:
                raise BridgeConnectionError("Godot host disconnected before guarded commit")
            if pinned_ws is None and self._ws is not target:
                raise BridgeConnectionError(
                    "Godot host connection changed before guarded commit intent"
                )
        except BaseException as exc:
            self._fail_guarded_request(message, exc)
            return
        try:
            await self._send_bounded(json.dumps(message, separators=(",", ":")), target)
        except Exception as exc:
            self._fail_guarded_request(
                message,
                BridgeConnectionError("Godot host disconnected during guarded commit"),
            )
            logger.debug("Failed to send guarded Godot commit: %s", exc)

    async def _send_bounded(self, text: str, ws: Any = None) -> None:
        """Reject the final wire representation before it can reach the host."""
        target = self._ws if ws is None else ws
        limit = self._peer_message_limits.get(target, LEGACY_BRIDGE_MESSAGE_BYTES)
        actual = len(text.encode("utf-8"))
        if actual > limit:
            error = BridgeRpcError(
                BRIDGE_MESSAGE_TOO_LARGE,
                "Godot bridge request exceeds the negotiated message byte limit",
                {
                    "direction": "request",
                    "actual_bytes": actual,
                    "max_bytes": limit,
                    "outcome": "not_dispatched",
                },
            )
            try:
                message = json.loads(text)
            except (TypeError, ValueError):
                raise error from None
            if isinstance(message, dict) and message.get("type") == "request":
                self._fail_guarded_request_by_id(message.get("id"), error)
                return
            raise error
        if target is not None:
            await target.send(text)

    async def _handle_hello(
        self, message: dict[str, Any], ws: Any, generation: int | None = None
    ) -> None:
        transport = message.get("transport")
        limit = transport.get("max_message_bytes") if isinstance(transport, dict) else None
        if type(limit) is not int or not LEGACY_BRIDGE_MESSAGE_BYTES <= limit <= (
            MAX_BRIDGE_MESSAGE_BYTES
        ):
            limit = LEGACY_BRIDGE_MESSAGE_BYTES
        self._peer_message_limits[ws] = limit
        if generation is None:
            generation = self._auth_generation_snapshot()
        await super()._handle_hello(message, ws)
        with self._auth_lock:
            stale = self._auth_generation != generation
            if not stale:
                self._authenticated_peers.add(ws)
        if stale:
            # A rotation landed while the core registered this socket. Drop the
            # session it just created so the old-credential hello cannot leave a
            # live, authenticated connection behind.
            self._drop_peers({ws})
            await self._reject_unauthenticated(ws, "credentials changed")

    @staticmethod
    def _guarded_request_digest(message: dict[str, Any]) -> str:
        canonical = json.dumps(message, separators=(",", ":"), sort_keys=True)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    async def _dispatch(self, raw: str, ws: Any) -> None:
        # Pick up CLI-driven rotation/revocation from another process before any
        # peer is dispatched, so a connected editor cannot keep using a revoked
        # credential until it happens to reconnect.
        self.sync_token_file()
        try:
            message = json.loads(raw)
        except (TypeError, ValueError):
            if not self._peer_is_authenticated(ws):
                await self._reject_unauthenticated(ws, "invalid_message")
                return
            await super()._dispatch(raw, ws)
            return
        message_type = message.get("type") if isinstance(message, dict) else None
        if message_type == "hello":
            authenticated, generation = self._authenticate_hello(message)
            if not authenticated:
                await self._reject_unauthenticated(ws, "invalid_token")
                return
            await self._handle_hello(message, ws, generation)
            return
        if not self._peer_is_authenticated(ws):
            await self._reject_unauthenticated(ws, "hello_required")
            return
        if message_type != "commit_intent":
            await super()._dispatch(raw, ws)
            return
        await self._handle_commit_intent(message, ws)

    def _peer_is_authenticated(self, ws: Any) -> bool:
        with self._auth_lock:
            current = self._auth_token
            if current is self._AUTH_DISABLED:
                return True
            if current is self._AUTH_REVOKED:
                return False
            return ws in self._authenticated_peers

    async def _handle_commit_intent(self, message: dict[str, Any], ws: Any) -> None:
        expected_keys = {"type", "guard_id", "request_id", "request_digest"}
        guard_id = message.get("guard_id")
        request_id = message.get("request_id")
        request_digest = message.get("request_digest")
        normalized_request_id = (
            int(request_id)
            if isinstance(request_id, float) and request_id.is_integer()
            else request_id
        )
        state: _GuardedSendState | None = None
        if (
            set(message) == expected_keys
            and isinstance(guard_id, str)
            and len(guard_id) == 32
            and all(character in "0123456789abcdef" for character in guard_id)
            and isinstance(normalized_request_id, int)
            and not isinstance(normalized_request_id, bool)
            and isinstance(request_digest, str)
            and len(request_digest) == 64
            and all(character in "0123456789abcdef" for character in request_digest)
        ):
            with self._commit_guards_lock:
                stored = self._commit_guards.get(guard_id)
            if isinstance(stored, _GuardedSendState):
                state = stored

        if state is None:
            authorized, reason, error = False, "request_terminal", None
        else:
            # A pinned request owns its response socket captured at dispatch
            # time; a later hello on a second plugin changes ``self._ws`` but
            # must not invalidate that binding.  Unpinned requests keep the
            # original "current connection" identity contract.
            owns_socket = state.pinned or self._ws is ws
            if not owns_socket or not state.belongs_to(ws):
                authorized, reason, error = False, "request_terminal", None
                state = None
            else:
                authorized, reason, error = state.authorize(
                    ws, normalized_request_id, request_digest
                )
        if authorized and self._ws is not ws and state is not None and not state.pinned:
            state.reject_authorization()
            authorized = False
            reason = "host_identity_mismatch"
            error = BridgeConnectionError(
                "Godot host connection changed at guarded commit boundary"
            )
        if error is not None and state is not None:
            self._fail_guarded_request_by_id(state.request_id, error)

        authorization = {
            "type": "commit_authorization",
            "guard_id": guard_id,
            "request_id": request_id,
            "request_digest": request_digest,
            "authorized": authorized,
            "reason": reason,
        }
        if not authorized and isinstance(guard_id, str):
            # Reclaim the entry before the denial reaches the wire.  A host may
            # react to the authorization the moment it is written, so cleaning
            # up afterwards would leave the fence observable after the host was
            # told the request is terminal.
            with self._commit_guards_lock:
                if self._commit_guards.get(guard_id) is state:
                    self._commit_guards.pop(guard_id, None)
        await self._send_bounded(
            json.dumps(authorization, separators=(",", ":")),
            ws,
        )

    async def _handle_dcc(self, ws: Any) -> None:
        try:
            await super()._handle_dcc(ws)
        finally:
            with self._auth_lock:
                self._authenticated_peers.discard(ws)
            self._peer_message_limits.pop(ws, None)
            disconnected: list[tuple[str, _GuardedSendState]] = []
            with self._commit_guards_lock:
                for guard_id, stored in list(self._commit_guards.items()):
                    if isinstance(stored, _GuardedSendState) and stored.belongs_to(ws):
                        disconnected.append((guard_id, stored))
                        self._commit_guards.pop(guard_id, None)
            for _guard_id, state in disconnected:
                self._fail_guarded_request_by_id(
                    state.request_id,
                    BridgeConnectionError("Godot host disconnected before guarded commit"),
                )

    def _fail_guarded_request(
        self,
        message: dict[str, Any],
        exc: BaseException,
    ) -> None:
        self._fail_guarded_request_by_id(message.get("id"), exc)

    def _fail_guarded_request_by_id(
        self,
        request_id: str | int | None,
        exc: BaseException,
    ) -> None:
        with self._pending_lock:
            pending = self._pending.pop(request_id, None)
            pending_websockets = getattr(self, "_pending_websockets", None)
            if pending_websockets is not None:
                pending_websockets.pop(request_id, None)
        if pending is not None and not pending.done():
            pending.set_exception(exc)

    def _ensure_token_watchdog(self) -> None:
        """Start token-file polling when the credential becomes file-backed.

        A bridge started with authentication disabled has no watchdog. An
        in-process rotation installs a file-backed credential later; without
        this transition an external revocation would never drop an idle peer.

        Core runs the bridge loop on a dedicated thread. Scheduling must go
        through ``call_soon_threadsafe`` when called from another thread so the
        idle loop wakes up and no task is created from the wrong thread.
        """
        if self._token_file is None:
            return
        shutdown_event = self._shutdown_event
        if shutdown_event is None:
            return
        loop = getattr(self, "_loop", None)
        if loop is None or loop.is_closed():
            return

        def start() -> None:
            watchdog = self._token_watchdog
            if self._token_file is None or watchdog is not None and not watchdog.done():
                return
            self._token_watchdog = loop.create_task(self._token_file_watchdog(shutdown_event))

        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if running_loop is loop:
            start()
        else:
            try:
                loop.call_soon_threadsafe(start)
            except RuntimeError:  # pragma: no cover - loop stopped mid-transition
                pass

    async def _token_file_watchdog(self, shutdown_event: asyncio.Event) -> None:
        """Poll the shared token file so cross-process changes drop idle peers.

        Dispatch-time syncing only reacts when a peer sends another message; an
        idle authenticated editor would otherwise keep a live session after the
        CLI rotated or revoked its credential. The watchdog runs on the same
        event loop and calls :meth:`sync_token_file`, which drops stale sockets
        as soon as the file changes.
        """
        try:
            while not shutdown_event.is_set():
                try:
                    await asyncio.wait_for(shutdown_event.wait(), timeout=self._token_poll_interval)
                    return
                except asyncio.TimeoutError:
                    pass
                if self._token_file is not None:
                    self.sync_token_file()
        except asyncio.CancelledError:  # pragma: no cover - shutdown race
            raise
        except Exception:  # pragma: no cover - never let polling kill the loop
            logger.exception("Godot bridge token watchdog failed")

    async def _serve(self) -> None:
        try:
            import websockets  # type: ignore[import-untyped]
        except ImportError as exc:
            raise ImportError(
                "The 'websockets' package is required for DccBridge. "
                "Install it with: pip install websockets"
            ) from exc

        shutdown_event = asyncio.Event()
        self._shutdown_event = shutdown_event
        try:
            # Godot's WebSocketPeer only handles control frames while the editor
            # main loop polls it.  An idle or unfocused editor may therefore miss
            # the library's default ping deadline despite remaining alive.  This
            # loopback transport relies on TCP close for process-death detection.
            async with websockets.serve(
                self._handle_dcc,
                self._host,
                self._port,
                ping_interval=None,
                max_size=MAX_BRIDGE_MESSAGE_BYTES,
            ) as server:
                self._ws_server = server
                self._server_ready.set()
                logger.debug("Godot DccBridge listening on %s", self.endpoint)
                self._ensure_token_watchdog()
                await shutdown_event.wait()
        finally:
            watchdog = self._token_watchdog
            self._token_watchdog = None
            if watchdog is not None and not watchdog.done():
                watchdog.cancel()
            self._shutdown_event = None
            self._ws_server = None


def get_bridge() -> DccBridge:
    """Return the process-wide bridge, creating it without starting it.

    Unless an operator explicitly opts out with an empty ``DCC_MCP_GODOT_BRIDGE_TOKEN``,
    a token is generated on first use and shared with the editor through an
    owner-only file. The editor reads the same file, so no secret is passed on a
    command line or stored in project files.
    """
    global _bridge
    with _lock:
        if _bridge is None:
            port = int(os.environ.get("DCC_MCP_GODOT_BRIDGE_PORT", "3847"))
            instance = GodotDccBridge(
                host="127.0.0.1",
                port=port,
                timeout=float(os.environ.get("DCC_MCP_GODOT_BRIDGE_TIMEOUT", "60")),
                server_name="dcc-mcp-godot",
            )
            configured = os.environ.get(TOKEN_ENV)
            if configured is None:
                token_file = default_token_file()
                instance._token_file = token_file
                token = load_or_create_token(token_file)
                # Publish the exact path so an editor launched as a child process
                # reads the same file without re-deriving a platform temp dir.
                os.environ[TOKEN_FILE_ENV] = str(token_file)
            elif configured.strip():
                # The editor uses the raw explicit value after stripping it;
                # use the same normalization here so both processes agree.
                token = configured.strip()
                # The credential lives in the environment, not the token file.
                # Rotate/revoke must refuse rather than report success while this
                # active credential stays valid.
                instance._explicit_token = True
            else:
                token = instance._AUTH_DISABLED
            instance.set_auth_token(token)
            _bridge = instance
            os.environ.setdefault("DCC_MCP_GODOT_BRIDGE_URL", f"ws://127.0.0.1:{port}")
        return _bridge


def start_bridge() -> DccBridge:
    bridge = get_bridge()
    bridge.connect(wait_for_dcc=False)
    return bridge


def stop_bridge() -> None:
    global _bridge
    with _lock:
        bridge, _bridge = _bridge, None
    if bridge is not None:
        bridge.disconnect()


def _assert_token_file_backed(running: DccBridge | None) -> None:
    """Refuse token-file operations when the active credential is not file-backed.

    With ``DCC_MCP_GODOT_BRIDGE_TOKEN`` set, the bridge reads the credential from
    the environment on every connection; rewriting the token file changes
    nothing. Reporting success there would be a lie, so callers must be told the
    token is externally configured and must be rotated by updating that source.
    """
    configured = os.environ.get(TOKEN_ENV)
    # Startup treats a blank/whitespace-only value as disabled. Use the same
    # normalization here so a non-credential does not block maintenance.
    if (configured is not None and bool(configured.strip())) or (
        isinstance(running, GodotDccBridge) and running._explicit_token
    ):
        raise BridgeTokenConfigurationError(
            "bridge token is configured through the environment; "
            "rotate it by updating that configuration and restarting"
        )


def rotate_bridge_token(path: Path | None = None) -> str:
    """Mint a new token, persist it, and revoke all current bridge sessions.

    Returns the new token so callers that manage distribution can hand it out.
    The running bridge (if any) is updated in place so the change takes effect
    without a restart. An explicitly configured (environment) token cannot be
    rotated this way and is rejected instead of silently doing nothing.
    """
    running = _bridge
    _assert_token_file_backed(running)
    target = path or default_token_file()
    token = generate_token()
    write_token_file(target, token)
    if isinstance(running, GodotDccBridge):
        running._token_file = target
        running.set_auth_token(token)
        running._ensure_token_watchdog()
    return token


def revoke_bridge_token(path: Path | None = None) -> bool:
    """Delete the token file and refuse all bridge connections until rotated.

    An explicitly configured (environment) token is not affected by the file, so
    this raises rather than reporting a revocation that did not happen.
    """
    running = _bridge
    _assert_token_file_backed(running)
    target = path or default_token_file()
    removed = revoke_token_file(target)
    if isinstance(running, GodotDccBridge):
        running._token_file = target
        running.set_auth_token(None)
        # Revocation makes a previously disabled bridge file-backed too: start
        # polling so a later external rotation/revocation reaches idle peers.
        running._ensure_token_watchdog()
    return removed


def call_host(
    method: str,
    params: dict[str, Any] | None = None,
    *,
    commit_guard: HostCommitGuard | None = None,
) -> dict[str, Any]:
    """Invoke one typed command in the connected Godot editor plugin."""
    wire_params = dict(params or {})
    if "method" in wire_params:
        # DccBridge.call() owns the Python ``method`` keyword. Keep the public
        # tool field while using a private wire key inside the Godot adapter.
        wire_params["__method__"] = wire_params.pop("method")
    running_bridge = get_bridge()
    if commit_guard is None:
        result = running_bridge.call(method, **wire_params)
    else:
        guarded_call = getattr(running_bridge, "call_with_commit_guard", None)
        if not callable(guarded_call):
            raise RuntimeError("Godot bridge does not support guarded host commits")
        result = guarded_call(commit_guard, method, **wire_params)
    if not isinstance(result, dict):
        return {"value": result}
    return result
