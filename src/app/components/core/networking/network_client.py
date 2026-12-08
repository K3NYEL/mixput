"""Authenticated Mixput client with server-managed horizontal topology and group chat."""
import base64
import os
import platform
import re
import socket
import threading

from app.components.core.diagnostics import get_logger

_LOG = get_logger("network_client")
from app.components.core.input.input_protocol import PROTOCOL_VERSION, EVENT_TYPES, ProtocolError
from app.components.core.pairing.pairing_handshake import (
    PAIRING_VERSION, send_control, receive_control, new_ephemeral_key,
    derive_pairing_key, decrypt_session_token,
)
from app.components.core.pairing.pairing_store import PairingStore
from app.components.core.networking.secure_transport import SecureChannel

MAX_CHAT_LENGTH = 1000


class NetworkClient:
    def __init__(self, on_message=None, on_status=None, on_chat=None, on_session=None,
                 input_backend=None, pairing_store=None, on_deskflow_metadata=None):
        self.on_message = on_message or (lambda message: None)
        self.on_status = on_status or (lambda status: None)
        self.on_chat = on_chat or (lambda message: None)
        self.on_session = on_session or (lambda state: None)
        self.on_deskflow_metadata = on_deskflow_metadata or (lambda metadata: None)
        self.deskflow_fingerprint = None
        self.input_backend = input_backend
        self.pairings = pairing_store or PairingStore()
        self.running = False
        self.sock = None
        self._channel = None
        self._thread = None
        self._stop_event = threading.Event()
        self._terminal_error = False
        self._lock = threading.RLock()
        self._control_owner = "host"
        self._ownership_epoch = -1
        self._last_input_sequences = {}
        self._input_sequence = 0
        self._local_mode = False
        self._device_id = self.pairings.device_id
        self._expected_host_id = None
        self._index = 1
        self._devices = []
        if self.input_backend is not None:
            self.input_backend.on_event = self._send_input
            self.input_backend.on_edge = self._on_local_edge
            self.input_backend.on_toggle_local = self.toggle_local_mode

    @property
    def local_mode(self):
        with self._lock:
            return self._local_mode

    def toggle_local_mode(self):
        return self.set_local_mode(not self.local_mode)

    def set_local_mode(self, enabled):
        enabled = bool(enabled)
        with self._lock:
            if self._local_mode == enabled:
                return False
            self._local_mode = enabled
        if self.input_backend:
            self.input_backend.release_all()
            with self._lock:
                capture_enabled = not enabled and self._ownership_epoch >= 0
                exclusive_capture = capture_enabled and self._control_owner != self._device_id
            self.input_backend.set_capture_enabled(capture_enabled)
            self.input_backend.set_exclusive_capture(exclusive_capture)
        with self._lock:
            channel = self._channel
            epoch = self._ownership_epoch
        if channel:
            try:
                if not channel.send({
                    "version": PROTOCOL_VERSION,
                    "kind": "local_mode",
                    "enabled": enabled,
                    "ownership_epoch": epoch,
                }):
                    self.on_message("[Mixput] The session closed before local mode could synchronize.")
            except (OSError, ProtocolError, ValueError) as error:
                self.on_message(f"[Mixput] Could not synchronize local mode: {error}")
        self.on_message(f"[Mixput] Local mode {'enabled' if enabled else 'disabled'}.")
        self.on_session({
            "devices": self._devices, "owner": self._control_owner,
            "index": self._index, "local_mode": enabled,
        })
        return True

    def connect(self, host, port=8080, expected_host_id=None):
        with self._lock:
            if self.running or (self._thread and self._thread.is_alive()):
                return False
        if not host:
            self.on_message("[Mixput] Select or enter the host laptop address.")
            return False
        with self._lock:
            if self.running or (self._thread and self._thread.is_alive()):
                return False
            self.running = True
            self._expected_host_id = (
                str(expected_host_id) if expected_host_id is not None else None
            )
            self._stop_event.clear()
            self._terminal_error = False
            self.on_status("connecting")
            self._thread = threading.Thread(
                target=self._run, args=(host, port),
                daemon=True, name="MixputClient",
            )
            self._thread.start()
        return True

    def _send_input(self, event):
        """Forward this computer's physical input to the currently active screen."""
        if not isinstance(event, dict) or event.get("type") not in EVENT_TYPES:
            return False
        with self._lock:
            if self._local_mode or self._control_owner == self._device_id:
                return False
            channel = self._channel
            target_id = self._control_owner
            epoch = self._ownership_epoch
            if channel is None or epoch < 0:
                return False
            self._input_sequence += 1
            sequence = self._input_sequence
        try:
            return bool(channel.send({
                "version": PROTOCOL_VERSION,
                "kind": "input",
                "target_id": target_id,
                "ownership_epoch": epoch,
                "sequence": sequence,
                "event": event,
            }))
        except (OSError, ProtocolError, ValueError) as error:
            self.on_message(f"[Mixput] Could not transmit local input: {error}")
            return False

    def request_control_transfer(self):
        """Ask the authenticated session coordinator to switch input ownership."""
        with self._lock:
            if self._local_mode or not self._channel or self._ownership_epoch < 0:
                return False
            if self._control_owner == self._device_id:
                return False
            channel = self._channel
            epoch = self._ownership_epoch
        try:
            sent = bool(channel.send({
                "version": PROTOCOL_VERSION,
                "kind": "control_transfer",
                "ownership_epoch": epoch,
            }))
            if not sent:
                self.on_message("[Mixput] The session closed before control transfer was sent.")
            return sent
        except (OSError, ProtocolError, ValueError) as error:
            self.on_message(f"[Mixput] Could not request control transfer: {error}")
            return False

    def _on_local_edge(self, side):
        if side not in ("left", "right"):
            return False
        with self._lock:
            if self._local_mode or self._control_owner != self._device_id or not self._channel:
                return False
            if len(self._devices) == 2:
                # In a two-device session either edge reaches the only other
                # computer, regardless of which device became coordinator.
                target_exists = any(d.get("id") != self._device_id for d in self._devices)
            else:
                target = self._index + (1 if side == "right" else -1)
                target_exists = any(d.get("index") == target for d in self._devices)
            channel = self._channel if target_exists else None
            epoch = self._ownership_epoch
        if channel is None:
            return False
        try:
            sent = bool(channel.send({
                "version": PROTOCOL_VERSION, "kind": "control_switch",
                "side": side, "ownership_epoch": epoch,
            }))
            if not sent:
                self.on_message("[Mixput] The session closed before the desktop switch was sent.")
            return sent
        except (OSError, ProtocolError, ValueError) as error:
            self.on_message(f"[Mixput] Could not switch device: {error}")
            return False

    def send_chat(self, text):
        if not isinstance(text, str):
            return False
        text = text.strip()
        if not text or len(text) > MAX_CHAT_LENGTH:
            return False
        with self._lock:
            channel = self._channel
        if not channel:
            return False
        message = {
            "version": PROTOCOL_VERSION,
            "kind": "chat",
            "sender_id": self._device_id,
            "sender": socket.gethostname()[:64],
            "text": text,
        }
        try:
            delivered = bool(channel.send(message))
            if delivered:
                # The coordinator relays chat to the other peers but does not
                # echo it to the sender. Add the sender's copy locally.
                self.on_chat(message)
            return delivered
        except (OSError, ProtocolError, ValueError):
            return False

    def _request_pairing(self, connection, host):
        private, public_text = new_ephemeral_key()
        salt = os.urandom(32)
        send_control(connection, {"type": "pair_request", "version": PAIRING_VERSION,
            "device_id": self.pairings.device_id, "name": socket.gethostname()[:64],
            "public_key": public_text, "nonce": base64.b64encode(salt).decode("ascii")})
        response = receive_control(connection)
        if response.get("type") == "pair_denied":
            reason = response.get("reason")
            raise ProtocolError("The Mixput server is full." if reason == "server_full" else "The host rejected the pairing request.")
        if response.get("type") != "pair_accept" or response.get("version") != PAIRING_VERSION:
            raise ProtocolError("The host did not complete device pairing.")
        key = derive_pairing_key(private, response.get("public_key", ""), salt)
        token = decrypt_session_token(key, response.get("nonce", ""), response.get("ciphertext", ""))
        host_id, host_name = response.get("host_id"), response.get("host_name")
        if not isinstance(host_id, str) or len(host_id) != 32 or not isinstance(host_name, str):
            raise ProtocolError("The host returned an invalid identity.")
        if self._expected_host_id and host_id != self._expected_host_id:
            raise ProtocolError("The host identity does not match the discovered computer.")
        self.pairings.save_host(host, self._port, host_id, host_name, token)
        self.on_message(f"[Mixput] Pairing approved by {host_name}. Authorization saved.")

    def _apply_session_state(self, message):
        devices, owner = message.get("devices"), message.get("owner")
        if not isinstance(devices, list) or not 2 <= len(devices) <= 4 or not isinstance(owner, str):
            raise ProtocolError("Invalid server topology.")
        epoch = message.get("ownership_epoch")
        if not isinstance(epoch, int) or isinstance(epoch, bool) or epoch < 0:
            raise ProtocolError("The server provided an invalid ownership epoch.")
        with self._lock:
            if epoch < self._ownership_epoch:
                return False
            previous_epoch = self._ownership_epoch
        valid_owners = {device.get("id") for device in devices}
        if owner not in valid_owners:
            raise ProtocolError("The server selected an unknown input owner.")
        own = next((d for d in devices if isinstance(d, dict) and d.get("id") == self._device_id), None)
        if own is None:
            raise ProtocolError("This device is missing from the server topology.")
        with self._lock:
            old_owner = self._control_owner
            self._devices = devices
            self._index = int(own.get("index", 1))
            self._control_owner = owner
            self._ownership_epoch = epoch
            if epoch != previous_epoch:
                self._last_input_sequences.clear()
            active = owner == self._device_id
        if self.input_backend:
            if old_owner == self._device_id and not active:
                self.input_backend.release_all()
            # When this computer is not the active screen, capture its local
            # peripherals and forward them to the active screen. The active
            # computer keeps native local input and does not suppress its devices.
            capture_enabled = not self.local_mode
            capture_remote = capture_enabled and not active
            self.input_backend.set_capture_enabled(capture_enabled)
            exclusive_ready = self.input_backend.set_exclusive_capture(capture_remote)
            if capture_remote and not exclusive_ready:
                _LOG.error(
                    "Remote desktop became active but local input capture failed "
                    "(platform=%s, device_id=%s, owner=%s, reason=%s)",
                    platform.system(), self._device_id, owner,
                    getattr(self.input_backend, "exclusive_capture_error", "No backend detail available"),
                )
                self.on_message(
                    "[Mixput] Could not activate exclusive keyboard/mouse capture. "
                    "Check the Mixput diagnostics log for details."
                )
            # A non-owner must use relative pointer motion. On Windows, pynput
            # recenters the physical cursor while forwarding deltas; on X11 the
            # native grab keeps the pointer confined and forwards raw deltas.
            # Leaving this disabled lets the local cursor drift and eventually
            # hit screen bounds while another computer owns the shared pointer.
            self.input_backend.set_relative_mode(capture_remote)
            if active and old_owner != self._device_id:
                self.input_backend.warp_to_edge(message.get("enter_edge") or "left")
        self.on_session({
            "devices": devices, "owner": owner, "index": self._index,
            "local_mode": self.local_mode,
            "ownership_epoch": self._ownership_epoch,
        })
        return True

    def _apply_remote_input(self, message):
        with self._lock:
            valid = (
                not self._local_mode
                and self._control_owner == self._device_id
                and message.get("target_id") == self._device_id
                and message.get("source_id") in {d.get("id") for d in self._devices}
                and message.get("source_id") != self._device_id
                and message.get("ownership_epoch") == self._ownership_epoch
                and isinstance(message.get("sequence"), int)
                and not isinstance(message.get("sequence"), bool)
                and message["sequence"] > self._last_input_sequences.get(message.get("source_id"), 0)
            )
            if not valid:
                return False
            self._last_input_sequences[message["source_id"]] = message["sequence"]
        event = message.get("event")
        if not isinstance(event, dict) or event.get("type") not in EVENT_TYPES or not self.input_backend:
            return False
        return bool(self.input_backend.apply_event(event))

    def _run(self, host, port):
        """Reconnect using saved pairing credentials with bounded exponential backoff."""
        delay = 1.0
        while self.running and not self._stop_event.is_set():
            self._run_session(host, port)
            if not self.running or self._stop_event.is_set() or self._terminal_error:
                if self._terminal_error:
                    self.running = False
                break
            self.on_status("reconnecting")
            self.on_message(f"[Mixput] Connection lost. Retrying in {delay:.0f}s...")
            self._stop_event.wait(delay)
            delay = min(delay * 2.0, 20.0)
        self.on_status("disconnected")

    def _run_session(self, host, port):
        channel = None
        try:
            self._port = int(port)
            self.on_message(f"[Mixput] Connecting to {host}:{port}...")
            connection = socket.create_connection((host, port), timeout=6)
            connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            connection.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            connection.settimeout(65.0)
            self.sock = connection
            if not self.running or self._stop_event.is_set():
                connection.close()
                return
            saved = self.pairings.get_host(host, port)
            if saved and self._expected_host_id and saved.get("host_id") != self._expected_host_id:
                raise ProtocolError("The saved host identity does not match the discovered computer.")
            if saved:
                send_control(connection, {"type": "resume", "version": PAIRING_VERSION,
                    "device_id": self.pairings.device_id, "host_id": saved["host_id"]})
                response = receive_control(connection)
                if response.get("type") == "resume_ok":
                    channel = SecureChannel(connection, saved["token"])
                elif response.get("type") != "pair_required":
                    raise ProtocolError("The host could not verify this device.")
            if channel is None:
                self._request_pairing(connection, host)
                saved = self.pairings.get_host(host, port)
                channel = SecureChannel(connection, saved["token"])
            self._channel = channel
            channel.send({"version": PROTOCOL_VERSION, "kind": "hello",
                          "deskflow_fingerprint": self.deskflow_fingerprint})
            hello = channel.receive()
            if not hello or hello.get("version") != PROTOCOL_VERSION or hello.get("kind") != "hello_ack":
                raise ProtocolError("The host rejected the secure session.")
            connection.settimeout(None)
            if self.input_backend:
                self.input_backend.start_capture()
                self.input_backend.set_capture_enabled(False)
                self.input_backend.set_relative_mode(False)
            self.on_status("connected")
            self.on_message(f"[Mixput] Connected to Mixput server at {host}.")
            while self.running:
                try:
                    message = channel.receive()
                except socket.timeout:
                    continue
                if message is None:
                    break
                if message.get("version") != PROTOCOL_VERSION:
                    raise ProtocolError("Unsupported peer protocol.")
                kind = message.get("kind")
                if kind == "session_state":
                    self._apply_session_state(message)
                elif kind == "input":
                    if not self._apply_remote_input(message):
                        self.on_message("[Mixput] Rejected stale, unauthorized, or invalid input event.")
                elif kind == "release_inputs":
                    if self.input_backend:
                        self.input_backend.release_all()
                elif kind == "deskflow_metadata":
                    fingerprint = message.get("tls_fingerprint")
                    if (
                        isinstance(fingerprint, str)
                        and re.fullmatch(
                            r"v2:sha256:[0-9A-Fa-f]{64}",
                            fingerprint,
                        )
                    ):
                        digest = fingerprint.split(":", 2)[2].upper()
                        self.on_deskflow_metadata({
                            "tls_fingerprint": "v2:sha256:" + digest.lower(),
                            "host": host,
                            "port": int(port),
                        })
                elif kind == "chat":
                    sender, text = message.get("sender"), message.get("text")
                    if isinstance(sender, str) and isinstance(text, str) and len(text) <= MAX_CHAT_LENGTH:
                        self.on_chat(message)
                elif kind == "disconnect":
                    break
        except ProtocolError as error:
            self._terminal_error = True
            if self.running:
                self.on_message(f"[Mixput] Connection rejected: {error}")
        except (OSError, ValueError, KeyError, RuntimeError, TypeError) as error:
            if self.running:
                self.on_message(f"[Mixput] Connection failed: {error}")
        finally:
            with self._lock:
                self._control_owner = "host"
                self._ownership_epoch = -1
                self._last_input_sequences.clear()
                self._devices = []
                self._local_mode = False
            if self.input_backend:
                self.input_backend.stop_capture()
                self.input_backend.release_all()
            if channel:
                channel.close()
            elif self.sock:
                try:
                    self.sock.close()
                except OSError:
                    pass
            self.sock = None
            self._channel = None
            self.on_session({"devices": [], "owner": "host", "index": 1})

    def disconnect(self):
        with self._lock:
            self.running = False
            self._stop_event.set()
            channel = self._channel
            sock = self.sock
            thread = self._thread
        if channel:
            try:
                channel.send({"version": PROTOCOL_VERSION, "kind": "disconnect"})
            except (OSError, ProtocolError):
                pass
            channel.close()
        elif sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        if thread and thread is not threading.current_thread() and thread.is_alive():
            thread.join(timeout=2.0)
        self.on_status("disconnected")
