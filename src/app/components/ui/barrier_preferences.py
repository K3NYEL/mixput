"""Compact Mixput UI backed by Barrier for keyboard/mouse transport.

Mixput retains its encrypted pairing channel. Barrier's public TLS fingerprint and
the per-client screen identity are delivered only after that pairing succeeds.
"""
import queue
import socket
import threading
import tkinter as tk
from tkinter import messagebox

from app.components import theme
from app.infrastructure.input_engines.barrier import (
    BarrierError,
    BarrierManager,
)
from app.infrastructure.input_engines.barrier.manager import screen_name_for_token
from app.components.core.diagnostics import log_path, open_log_directory
from app.components.core.networking.device_discovery import DeviceDiscovery
from app.components.core.networking.network import get_active_network_info
from app.components.core.networking.network_client import NetworkClient
from app.components.core.networking.network_server import NetworkServer
from app.components.core.pairing.pairing_store import PairingStore


class ServerPreferences(tk.Frame):
    """Owns discovery, secure pairing, and Barrier process lifecycle."""

    def __init__(self, parent, discovery=None):
        self.colors = theme.CURRENT_THEME
        super().__init__(parent, bg=self.colors["bg_secondary"])
        self._ui_events = queue.Queue()
        self._ui_poll_id = None
        self.manager = BarrierManager(logger=self._queue_log)
        self.pairings = discovery.pairings if discovery is not None else PairingStore()
        self.host_screen = f"mixput_{self.pairings.device_id[:8]}"
        self._owns_discovery = discovery is None
        self.discovery = discovery or DeviceDiscovery(
            on_devices=self._queue_discovered_devices,
            tcp_port=8080,
            pairing_store=self.pairings,
        )
        self.server = NetworkServer(
            on_log=self._queue_log,
            on_status=self._queue_server_status,
            on_pairing_request=self._queue_pairing_request,
            on_chat=self._queue_chat,
            on_devices=self._queue_server_devices,
            pairing_store=self.pairings,
        )
        self.client = NetworkClient(
            on_message=self._queue_log,
            on_status=self._queue_client_status,
            on_chat=self._queue_chat,
            on_session=self._queue_session,
            on_barrier_metadata=self._queue_barrier_metadata,
            pairing_store=self.pairings,
        )
        self._discovered_devices = []
        self._auto_peer_id = None
        self._auto_endpoint = None
        self._auto_lock = threading.RLock()
        self._approved_hosts = set()
        self._rejected_hosts = set()
        self._coordinator_rejected = False
        self._sharing_enabled = False
        self._is_coordinator = False
        self._coordinator_log_emitted = False
        self._coordinator_rejected = False
        self._approved_hosts.clear()
        self._server_status = "stopped"
        self._client_status = "disconnected"
        self._active_port = 8080
        self._barrier_fingerprint = ""
        self._barrier_client_endpoint = None
        self._barrier_server_screens = ()
        self._session_devices = []
        self._authorized_devices = []
        self.local_ip = "0.0.0.0"
        self.chat_messages = []
        self.on_chat_message = lambda message: None
        self.on_state_changed = lambda state: None
        self.on_activity = lambda message: None
        self.on_sharing_changed = lambda sharing, port: None
        self._build()
        self._ui_poll_id = self.after(40, self._drain_ui_events)
        self.refresh_network_info()
        self._queue_log(f"[Mixput] Diagnostic log: {log_path()}")
        self.discovery.start()
        self.after(400, self._auto_start_if_ready)

    def _auto_start_if_ready(self):
        available, reason = self.manager.availability()
        if not available:
            self.status_label.configure(text="Barrier not detected · install it to enable sharing")
            self._queue_log(f"[Mixput] {reason}")
            return
        try:
            self.manager.ensure_server_certificate()
        except (BarrierError, OSError, ValueError) as error:
            self.status_label.configure(text="Barrier setup required · check diagnostics")
            self._queue_log(f"[Mixput] Automatic startup skipped: {error}")
            return
        self.start_server()

    def _build(self):
        c = self.colors
        self.configure(bg=c["bg_secondary"], highlightbackground=c["border"], highlightthickness=1)
        tk.Label(
            self, text="Share keyboard and mouse", font=("Arial", 14, "bold"),
            bg=c["bg_secondary"], fg=c["text_primary"],
        ).pack(anchor=tk.W, padx=16, pady=(16, 4))
        tk.Label(
            self,
            text="Discover nearby computers, approve them once, and let Mixput manage Barrier connections.",
            font=("Arial", 9), bg=c["bg_secondary"], fg=c["text_secondary"],
            justify=tk.LEFT, wraplength=680,
        ).pack(anchor=tk.W, padx=16, pady=(0, 14))

        self.status_label = tk.Label(
            self, text="Not sharing", font=("Arial", 10, "bold"),
            anchor=tk.W, bg=c["bg_main"], fg=c["text_secondary"], padx=12, pady=11,
        )
        self.status_label.pack(fill=tk.X, padx=12, pady=(0, 10))

        actions = tk.Frame(self, bg=c["bg_secondary"])
        actions.pack(fill=tk.X, padx=12, pady=(0, 12))
        self.start_button = self._button(actions, "Start sharing", self.start_server)
        self.start_button.pack(side=tk.LEFT)
        self.stop_button = self._button(actions, "Stop sharing", self.stop_server)
        self.stop_button.configure(state=tk.DISABLED)
        self.stop_button.pack(side=tk.LEFT, padx=(8, 0))
        self.diagnostics_button = self._button(actions, "Open diagnostics", self.open_diagnostics)
        self.diagnostics_button.pack(side=tk.RIGHT)

        tk.Label(
            self, text="Computers in this session", font=("Arial", 10, "bold"),
            bg=c["bg_secondary"], fg=c["text_primary"],
        ).pack(anchor=tk.W, padx=14, pady=(4, 6))
        self.devices_list = tk.Listbox(
            self, height=5, relief=tk.FLAT, borderwidth=0,
            bg=c["bg_main"], fg=c["text_primary"],
            selectbackground=c["border"], activestyle="none",
        )
        self.devices_list.pack(fill=tk.X, padx=12, pady=(0, 8))

        tk.Label(
            self, text="Approved computers", font=("Arial", 9, "bold"),
            bg=c["bg_secondary"], fg=c["text_secondary"],
        ).pack(anchor=tk.W, padx=14, pady=(2, 4))
        self.authorized_list = tk.Listbox(
            self, height=3, relief=tk.FLAT, borderwidth=0,
            bg=c["bg_main"], fg=c["text_primary"],
            selectbackground=c["border"], activestyle="none",
        )
        self.authorized_list.pack(fill=tk.X, padx=12, pady=(0, 6))
        self.revoke_button = self._button(
            self, "Forget selected computer", self.revoke_selected_device
        )
        self.revoke_button.pack(anchor=tk.W, padx=12, pady=(0, 12))
        self._refresh_authorized_devices()

    def _button(self, parent, text, command):
        return tk.Button(
            parent, text=text, command=command, relief=tk.FLAT, cursor="hand2",
            padx=12, pady=8, bg=self.colors["bg_main"], fg=self.colors["text_primary"],
            activebackground=self.colors["border"], activeforeground=self.colors["text_primary"],
        )

    def _queue_log(self, message):
        try:
            self.after(0, self._dispatch_log, str(message))
        except tk.TclError:
            pass

    def _dispatch_log(self, message):
        self.on_activity(message)

    def _queue_chat(self, message):
        try:
            self.after(0, self._dispatch_chat, message)
        except tk.TclError:
            pass

    def _dispatch_chat(self, message):
        self.chat_messages.append(message)
        self.on_chat_message(message)

    def _queue_pairing_request(self, request):
        # This callback runs on a socket-worker thread. Never call Tk from it:
        # Tkinter may reject cross-thread after() calls and silently lose approvals.
        self._ui_events.put(("pairing_request", request))

    def _drain_ui_events(self):
        try:
            while True:
                try:
                    event, payload = self._ui_events.get_nowait()
                except queue.Empty:
                    break
                if event == "pairing_request":
                    self._ask_pairing_request(payload)
        except tk.TclError:
            return
        if self.winfo_exists():
            self._ui_poll_id = self.after(40, self._drain_ui_events)

    def _ask_pairing_request(self, request):
        approved = messagebox.askyesno(
            "Approve computer",
            f'{request.get("name", "A computer")} ({request.get("ip", "unknown IP")}) '
            "wants to join your Mixput session.\n\n"
            "Approve only computers you recognize.",
            parent=self.winfo_toplevel(),
        )
        self.server.approve_pairing(request["request_id"], approved)
        if approved:
            self._queue_log(f'[Mixput] Approved {request.get("name", "computer")}.')
            self.after(250, self._refresh_authorized_devices)

    def _queue_discovered_devices(self, devices):
        try:
            self.after(0, self._apply_discovered_devices, devices)
        except tk.TclError:
            pass

    def _apply_discovered_devices(self, devices):
        self._discovered_devices = [
            item for item in devices
            if isinstance(item, dict) and item.get("sharing") is True
        ]
        self._discovered_devices.sort(key=lambda item: item.get("id", ""))
        self.devices_list.delete(0, tk.END)
        self.devices_list.insert(tk.END, f"This computer · {self.local_ip}")
        for peer in self._discovered_devices:
            self.devices_list.insert(
                tk.END, f'{peer.get("name", "Computer")} · {peer.get("ip", "Unknown")}'
            )
        if not self._sharing_enabled or not self.server.running:
            return

        own_id = self.server.pairings.device_id
        candidates = [{"id": own_id, "local": True}]
        candidates.extend(
            {"id": item["id"], "local": False, "device": item}
            for item in self._discovered_devices
            if isinstance(item.get("id"), str) and len(item["id"]) == 32
        )
        coordinator = min(candidates, key=lambda item: item["id"])
        if coordinator["local"]:
            self._is_coordinator = True
            self._coordinator_rejected = False
            if self.client.running or (self.client._thread and self.client._thread.is_alive()):
                self.client.disconnect()
            self.manager.stop_client()
            self._barrier_client_endpoint = None
            with self._auto_lock:
                self._auto_peer_id = None
                self._auto_endpoint = None
            self._start_barrier_server()
            if not self._coordinator_log_emitted:
                self._queue_log("[Mixput] This computer is the session coordinator.")
                self._coordinator_log_emitted = True
            return

        self._is_coordinator = False
        self._coordinator_log_emitted = False
        peer = coordinator["device"]
        endpoint = (peer["ip"], int(peer.get("port", 8080)))
        peer_id = peer["id"]
        if peer_id in self._rejected_hosts:
            return
        self._coordinator_rejected = False
        saved_host = self.client.pairings.get_host(*endpoint)
        if saved_host and saved_host.get("host_id") != peer_id:
            approved_change = messagebox.askyesno(
                "Computer identity changed",
                f'{peer.get("name", "Computer")} at {endpoint[0]} has a different Mixput identity '
                "from the computer previously paired at this address.\n\n"
                "Approve pairing with this new identity?",
                parent=self.winfo_toplevel(),
            )
            if not approved_change:
                self._rejected_hosts.add(peer_id)
                self._pause_for_unapproved_coordinator()
                return
            self.client.pairings.forget_host(*endpoint)
            saved_host = None
            self._approved_hosts.add(peer_id)
            self._coordinator_rejected = False
        if not saved_host and peer_id not in self._approved_hosts:
            approved_host = messagebox.askyesno(
                "Connect to computer",
                f'Connect to {peer.get("name", "Computer")} ({endpoint[0]})?\n\n'
                "The coordinator will also ask you to approve this computer.",
                parent=self.winfo_toplevel(),
            )
            if not approved_host:
                self._rejected_hosts.add(peer_id)
                self._pause_for_unapproved_coordinator()
                return
            self._approved_hosts.add(peer_id)
            self._coordinator_rejected = False
        with self._auto_lock:
            if self._auto_peer_id == peer["id"] and self._auto_endpoint == endpoint:
                return
            previous_peer = self._auto_peer_id
            self._auto_peer_id = peer["id"]
            self._auto_endpoint = endpoint
        if previous_peer is not None or self.client.running or (
            self.client._thread and self.client._thread.is_alive()
        ):
            self.client.disconnect()
            self.manager.stop_client()
            self._barrier_client_endpoint = None
        self.manager.stop_server()
        self._barrier_server_screens = ()
        self._queue_log(f'[Mixput] Connecting securely to {peer.get("name", "computer")}…')
        if not self.client.connect(*endpoint, expected_host_id=peer_id):
            with self._auto_lock:
                self._auto_peer_id = None
                self._auto_endpoint = None

    def _pause_for_unapproved_coordinator(self):
        if self.client.running or (self.client._thread and self.client._thread.is_alive()):
            self.client.disconnect()
        with self._auto_lock:
            self._auto_peer_id = None
            self._auto_endpoint = None
        self.manager.shutdown()
        self._barrier_client_endpoint = None
        self._barrier_server_screens = ()
        self._server_status = "stopped"
        self._client_status = "disconnected"
        self._publish_state()

    def _queue_server_devices(self, devices):
        try:
            self.after(0, self._apply_server_devices, devices)
        except tk.TclError:
            pass

    def _apply_server_devices(self, devices):
        self._session_devices = devices or []
        self._refresh_authorized_devices()
        if self._sharing_enabled and self.server.running:
            self._start_barrier_server()
        self._publish_state()

    def _queue_session(self, state):
        try:
            self.after(0, self._apply_session, state)
        except tk.TclError:
            pass

    def _apply_session(self, state):
        devices = state.get("devices", [])
        self._session_devices = devices
        self.client._devices = devices
        if devices:
            names = [str(item.get("name", "Computer")) for item in sorted(
                devices, key=lambda item: item.get("index", 0)
            )]
            self.status_label.configure(text="Connected · " + " → ".join(names))
        self._publish_state()

    def _queue_barrier_metadata(self, metadata):
        try:
            self.after(0, self._start_barrier_client, metadata)
        except tk.TclError:
            pass

    def _start_barrier_server(self):
        records = self.server.pairings.list_authorized_clients()
        records_by_id = {record.get("id"): record for record in records}
        connected_ids = [
            device.get("id")
            for device in self.server.connected_devices[1:]
            if device.get("id") in records_by_id
        ]
        ordered_records = [records_by_id[device_id] for device_id in connected_ids]
        ordered_records.extend(
            record for record in records
            if record.get("id") not in set(connected_ids)
        )
        screen_names = [self.host_screen]
        for record in ordered_records[:3]:
            try:
                screen_names.append(screen_name_for_token(record.get("token", "")))
            except ValueError:
                continue
        screen_names = tuple(screen_names)
        if self.manager.server_running and screen_names == self._barrier_server_screens:
            return
        try:
            fingerprint = self.manager.start_server(
                screen_names, local_screen=self.host_screen
            )
            self._barrier_fingerprint = fingerprint
            self.server.set_barrier_fingerprint(fingerprint)
            self._barrier_server_screens = screen_names
            self._queue_log("[Mixput] Barrier server is running with encrypted transport.")
        except (BarrierError, OSError, ValueError) as error:
            self._server_status = "error"
            self._queue_log(f"[Mixput] Barrier server error: {error}")
            messagebox.showerror("Barrier could not start", str(error), parent=self)
        self._publish_state()

    def _start_barrier_client(self, metadata):
        fingerprint = metadata.get("tls_fingerprint")
        host = metadata.get("host")
        port = metadata.get("port", 8080)
        if not isinstance(fingerprint, str) or not host:
            return
        saved = self.client.pairings.get_host(host, port)
        if not saved or not saved.get("token"):
            self._queue_log("[Mixput] Barrier setup waiting for secure pairing credentials.")
            return
        endpoint = (host, fingerprint)
        if endpoint == self._barrier_client_endpoint and self.manager.client_running:
            return
        try:
            client_screen = screen_name_for_token(saved["token"])
            self.manager.start_client(host, client_screen, fingerprint)
            self._barrier_client_endpoint = endpoint
            self._queue_log(f"[Mixput] Barrier client connected to {host}.")
        except (BarrierError, OSError, ValueError) as error:
            self._client_status = "error"
            self._queue_log(f"[Mixput] Barrier client error: {error}")
        self._publish_state()

    def start_server(self):
        if self._sharing_enabled:
            return
        available, reason = self.manager.availability()
        if not available:
            messagebox.showerror("Barrier is required", reason, parent=self)
            return
        self.refresh_network_info()
        if self.local_ip == "0.0.0.0":
            messagebox.showerror(
                "Network unavailable",
                "Connect this computer to the same local network as the other computers.",
                parent=self,
            )
            return
        try:
            fingerprint = self.manager.ensure_server_certificate()
            self.server.set_barrier_fingerprint(fingerprint)
        except (BarrierError, OSError, ValueError) as error:
            messagebox.showerror("Barrier setup failed", str(error), parent=self)
            return
        if not self.server.start("0.0.0.0", 8080):
            messagebox.showinfo("Mixput", "The sharing service is already starting or stopping.", parent=self)
            return
        self._sharing_enabled = True
        self._rejected_hosts.clear()
        self._coordinator_rejected = False
        self._server_status = "listening"
        self.discovery.set_endpoint(tcp_port=8080, sharing=True)
        self.discovery.start()
        self.on_sharing_changed(True, 8080)
        self.start_button.configure(state=tk.DISABLED)
        self.stop_button.configure(state=tk.NORMAL)
        self._queue_log("[Mixput] Discovering computers and electing the session coordinator.")
        self._apply_discovered_devices(self._discovered_devices)
        self._publish_state()

    def stop_server(self):
        self._sharing_enabled = False
        self._is_coordinator = False
        self._coordinator_log_emitted = False
        self.discovery.set_endpoint(sharing=False)
        if self._owns_discovery:
            self.discovery.stop()
        self.client.disconnect()
        self.server.stop()
        self.manager.shutdown()
        with self._auto_lock:
            self._auto_peer_id = None
            self._auto_endpoint = None
        self._barrier_client_endpoint = None
        self._barrier_server_screens = ()
        self._server_status = "stopped"
        self._client_status = "disconnected"
        self._session_devices = []
        self.on_sharing_changed(False, self._active_port)
        self.start_button.configure(state=tk.NORMAL)
        self.stop_button.configure(state=tk.DISABLED)
        self._publish_state()
        self._queue_log("[Mixput] Sharing stopped.")

    def connect_discovered_device(self, address, port=8080):
        host = str(address).strip()
        try:
            port = int(port)
            if not 1 <= port <= 65535:
                raise ValueError
        except (TypeError, ValueError):
            messagebox.showerror("Connection settings", "Invalid TCP port.", parent=self)
            return False
        if not self._sharing_enabled:
            self.start_server()
        peer = next(
            (
                item for item in self._discovered_devices
                if item.get("ip") == host and int(item.get("port", 8080)) == port
            ),
            None,
        )
        if not peer:
            messagebox.showerror(
                "Computer not found",
                "Choose a computer currently discovered by Mixput.",
                parent=self,
            )
            return False
        if self.client.running or (self.client._thread and self.client._thread.is_alive()):
            return False
        return self.client.connect(host, port, expected_host_id=peer["id"])

    def disconnect_client(self):
        self.client.disconnect()
        self.manager.stop_client()
        self._client_status = "disconnected"
        self._barrier_client_endpoint = None
        self._publish_state()

    def send_chat_message(self, text):
        # A non-coordinator can have its local discovery server running while
        # its secure client session is connected to the coordinator. Prefer
        # the authenticated client channel in that case.
        if self._client_status == "connected" and self.client.running:
            return self.client.send_chat(text)
        if self._is_coordinator and self.server.running:
            return self.server.send_chat(text)
        return False

    def revoke_selected_device(self):
        selected = self.authorized_list.curselection()
        if not selected or selected[0] >= len(self._authorized_devices):
            return
        device = self._authorized_devices[selected[0]]
        if messagebox.askyesno(
            "Forget computer",
            f'Revoke access for {device.get("name", "this computer")}? It will need approval again.',
            parent=self,
        ):
            self.server.revoke_device(device["id"])
            self._refresh_authorized_devices()
            self._barrier_server_screens = ()
            self._start_barrier_server()

    def _refresh_authorized_devices(self):
        self._authorized_devices = self.server.pairings.list_authorized_clients()
        if not hasattr(self, "authorized_list"):
            return
        self.authorized_list.delete(0, tk.END)
        for device in self._authorized_devices:
            self.authorized_list.insert(
                tk.END, f'{device.get("name", "Computer")} · {device.get("address", "")}'
            )

    def _queue_server_status(self, status):
        try:
            self.after(0, self._apply_server_status, status)
        except tk.TclError:
            pass

    def _apply_server_status(self, status):
        self._server_status = status
        if status == "stopped" and self._sharing_enabled:
            self.status_label.configure(text="Sharing service stopped unexpectedly")
        self._publish_state()

    def _queue_client_status(self, status):
        try:
            self.after(0, self._apply_client_status, status)
        except tk.TclError:
            pass

    def _apply_client_status(self, status):
        self._client_status = status
        if status == "disconnected":
            self.manager.stop_client()
            self._barrier_client_endpoint = None
        self._publish_state()

    def _publish_state(self):
        devices = self._session_devices or [
            {"id": "host", "name": socket.gethostname(), "index": 0}
        ]
        if self._coordinator_rejected:
            status_text = "Coordinator not approved · sharing paused"
        elif self.manager.server_running:
            status_text = "Sharing active · this computer is the coordinator"
        elif self.manager.client_running:
            status_text = "Connected · Barrier is sharing this desktop"
        elif self._client_status == "connecting":
            status_text = "Connecting to the session coordinator…"
        elif self._server_status == "error" or self._client_status == "error":
            status_text = "Connection error · open diagnostics"
        elif self._sharing_enabled:
            status_text = "Searching for the session coordinator…"
        else:
            status_text = "Not sharing"
        self.status_label.configure(text=status_text)
        self.on_state_changed({
            "devices": devices,
            "owner": "host",
            "server_status": self._server_status if self._is_coordinator else "stopped",
            "client_status": self._client_status,
            "port": self._active_port,
            "local_ip": self.local_ip,
        })

    def refresh_network_info(self):
        _interface, self.local_ip = get_active_network_info()
        return self.local_ip

    def open_diagnostics(self):
        try:
            path = open_log_directory()
            self._queue_log(f"[Mixput] Diagnostics folder: {path}")
        except (OSError, RuntimeError) as error:
            messagebox.showerror(
                "Mixput diagnostics",
                f"Could not open diagnostics.\n\nLog: {log_path()}\n\n{error}",
                parent=self,
            )

    def apply_theme(self, colors):
        self.colors = colors
        self.configure(bg=colors["bg_secondary"], highlightbackground=colors["border"])
        self._apply_tree_theme(self, colors)

    def _apply_tree_theme(self, parent, colors):
        for child in parent.winfo_children():
            try:
                if isinstance(child, tk.Listbox):
                    child.configure(
                        bg=colors["bg_main"], fg=colors["text_primary"],
                        selectbackground=colors["border"],
                    )
                elif isinstance(child, tk.Button):
                    child.configure(
                        bg=colors["bg_main"], fg=colors["text_primary"],
                        activebackground=colors["border"],
                        activeforeground=colors["text_primary"],
                    )
                elif isinstance(child, (tk.Frame, tk.LabelFrame, tk.Label)):
                    child.configure(bg=colors["bg_secondary"])
                    if isinstance(child, tk.Label):
                        child.configure(fg=colors["text_primary"])
                self._apply_tree_theme(child, colors)
            except tk.TclError:
                continue

    def shutdown(self):
        if getattr(self, "_shutdown", False):
            return
        self._shutdown = True
        if self._ui_poll_id is not None:
            try:
                self.after_cancel(self._ui_poll_id)
            except tk.TclError:
                pass
            self._ui_poll_id = None
        if self._owns_discovery:
            self.discovery.stop()
        self.client.disconnect()
        self.server.stop()
        self.manager.shutdown()
        self.on_sharing_changed(False, self._active_port)

    def destroy(self):
        self.shutdown()
        super().destroy()


def create_server_preferences(parent, discovery=None):
    panel = ServerPreferences(parent, discovery=discovery)
    panel.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
    return panel
