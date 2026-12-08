"""Compact Tk UI for Mixput's Barrier-backed sharing session."""
import socket
import tkinter as tk
from tkinter import messagebox

from app.components import theme
from app.components.core.barrier_manager import (
    BARRIER_PORT,
    BarrierError,
    BarrierManager,
    normalize_screen_name,
)
from app.components.core.diagnostics import log_path, open_log_directory
from app.components.core.device_discovery import DeviceDiscovery
from app.components.core.network import get_active_network_info
from app.components.core.pairing_store import PairingStore


class _ServerView:
    def __init__(self, panel):
        self.panel = panel
        self.pairings = panel.pairings

    @property
    def running(self):
        return self.panel.manager.server_running

    @property
    def connected_devices(self):
        return list(self.panel._session_devices)

    @property
    def _control_owner(self):
        return "host"

    def revoke_device(self, device_id):
        return self.panel.revoke_device(device_id)


class _ClientView:
    def __init__(self, panel):
        self.panel = panel
        self._devices = []

    @property
    def running(self):
        return self.panel.manager.client_running

    @property
    def _control_owner(self):
        return "host"

    def disconnect(self):
        self.panel.manager.stop_client()
        self._devices = []


class ServerPreferences(tk.Frame):
    """Barrier lifecycle and peer discovery with a minimal sharing interface."""

    def __init__(self, parent):
        self.colors = theme.CURRENT_THEME
        super().__init__(parent, bg=self.colors["bg_secondary"])
        self.pairings = PairingStore()
        self.manager = BarrierManager(logger=self._queue_log)
        self.discovery = DeviceDiscovery(
            on_devices=self._queue_discovered_devices,
            tcp_port=BARRIER_PORT,
        )
        self.server = _ServerView(self)
        self.client = _ClientView(self)
        self.local_ip = "0.0.0.0"
        self._sharing_enabled = False
        self._discovered_devices = []
        self._session_devices = []
        self._prompted_clients = set()
        self._rejected_clients = set()
        self._active_host = None
        self._active_client_endpoint = None
        self._server_screen_names = ()
        self._server_status = "stopped"
        self._client_status = "disconnected"
        self._active_port = BARRIER_PORT
        self.chat_messages = []
        self.on_chat_message = lambda _message: None
        self.on_state_changed = lambda _state: None
        self.on_activity = lambda _message: None
        self.on_sharing_changed = lambda _sharing, _port: None
        self._build()
        self.refresh_network_info()
        self._queue_log(f"[Mixput] Diagnostic log: {log_path()}")
        self.discovery.start()

    def _build(self):
        c = self.colors
        self.configure(
            bg=c["bg_secondary"],
            highlightbackground=c["border"],
            highlightthickness=1,
        )
        tk.Label(
            self,
            text="Share keyboard and mouse",
            font=("Arial", 14, "bold"),
            bg=c["bg_secondary"],
            fg=c["text_primary"],
        ).pack(anchor=tk.W, padx=16, pady=(16, 4))
        tk.Label(
            self,
            text="Mixput finds nearby computers and manages Barrier connections automatically.",
            font=("Arial", 9),
            bg=c["bg_secondary"],
            fg=c["text_secondary"],
            justify=tk.LEFT,
            wraplength=680,
        ).pack(anchor=tk.W, padx=16, pady=(0, 14))

        self.status_label = tk.Label(
            self,
            text="Not sharing",
            font=("Arial", 10, "bold"),
            anchor=tk.W,
            bg=c["bg_main"],
            fg=c["text_secondary"],
            padx=12,
            pady=11,
        )
        self.status_label.pack(fill=tk.X, padx=12, pady=(0, 10))

        actions = tk.Frame(self, bg=c["bg_secondary"])
        actions.pack(fill=tk.X, padx=12, pady=(0, 12))
        self.start_button = tk.Button(
            actions,
            text="Start sharing",
            command=self.start_server,
            relief=tk.FLAT,
            cursor="hand2",
            padx=18,
            pady=9,
            bg=c["border"],
            fg=c["text_primary"],
            activebackground=c["border"],
            activeforeground=c["text_primary"],
        )
        self.start_button.pack(side=tk.LEFT)
        self.stop_button = tk.Button(
            actions,
            text="Stop sharing",
            command=self.stop_server,
            state=tk.DISABLED,
            relief=tk.FLAT,
            cursor="hand2",
            padx=18,
            pady=9,
            bg=c["bg_main"],
            fg=c["text_primary"],
            activebackground=c["border"],
            activeforeground=c["text_primary"],
        )
        self.stop_button.pack(side=tk.LEFT, padx=(8, 0))
        self.diagnostics_button = tk.Button(
            actions,
            text="Open diagnostics",
            command=self.open_diagnostics,
            relief=tk.FLAT,
            cursor="hand2",
            padx=12,
            pady=9,
            bg=c["bg_main"],
            fg=c["text_primary"],
            activebackground=c["border"],
            activeforeground=c["text_primary"],
        )
        self.diagnostics_button.pack(side=tk.RIGHT)

        tk.Label(
            self,
            text="Computers in this session",
            font=("Arial", 10, "bold"),
            bg=c["bg_secondary"],
            fg=c["text_primary"],
        ).pack(anchor=tk.W, padx=14, pady=(4, 6))
        self.devices_list = tk.Listbox(
            self,
            height=5,
            relief=tk.FLAT,
            borderwidth=0,
            bg=c["bg_main"],
            fg=c["text_primary"],
            selectbackground=c["border"],
            activestyle="none",
        )
        self.devices_list.pack(fill=tk.X, padx=12, pady=(0, 8))

        tk.Label(
            self,
            text="Approved computers",
            font=("Arial", 9, "bold"),
            bg=c["bg_secondary"],
            fg=c["text_secondary"],
        ).pack(anchor=tk.W, padx=14, pady=(2, 4))
        self.authorized_list = tk.Listbox(
            self,
            height=3,
            relief=tk.FLAT,
            borderwidth=0,
            bg=c["bg_main"],
            fg=c["text_primary"],
            selectbackground=c["border"],
            activestyle="none",
        )
        self.authorized_list.pack(fill=tk.X, padx=12, pady=(0, 6))
        self.revoke_button = tk.Button(
            self,
            text="Forget selected computer",
            command=self.revoke_selected_device,
            relief=tk.FLAT,
            cursor="hand2",
            padx=10,
            pady=6,
            bg=c["bg_main"],
            fg=c["text_primary"],
            activebackground=c["border"],
            activeforeground=c["text_primary"],
        )
        self.revoke_button.pack(anchor=tk.W, padx=12, pady=(0, 12))
        self._refresh_authorized_devices()

    def _queue_log(self, message):
        try:
            self.after(0, self._dispatch_log, str(message))
        except tk.TclError:
            pass

    def _dispatch_log(self, message):
        self.on_activity(message)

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
                tk.END,
                f'{peer.get("name", "Computer")} · {peer.get("ip", "Unknown")}',
            )

        if not self._sharing_enabled:
            return

        candidates = [{"id": self.pairings.device_id, "local": True}]
        candidates.extend(
            {"id": peer["id"], "local": False, "peer": peer}
            for peer in self._discovered_devices
            if isinstance(peer.get("id"), str) and len(peer["id"]) == 32
        )
        coordinator = min(candidates, key=lambda item: item["id"])
        if coordinator["local"]:
            self._become_server()
        else:
            self._join_server(coordinator["peer"])

    def _become_server(self):
        authorized = self.pairings.list_authorized_clients()
        by_id = {item["id"]: item for item in self._discovered_devices}
        accepted = []
        for record in authorized:
            peer = by_id.get(record["id"])
            if peer:
                accepted.append(peer)

        for peer in self._discovered_devices:
            device_id = peer.get("id")
            if not isinstance(device_id, str) or device_id in self._rejected_clients:
                continue
            if self.pairings.get_authorized_client(device_id):
                continue
            if device_id in self._prompted_clients:
                continue
            self._prompted_clients.add(device_id)
            approved = messagebox.askyesno(
                "Approve computer",
                f'{peer.get("name", "A computer")} ({peer.get("ip", "unknown IP")}) '
                "wants to join your Mixput session.\n\n"
                "Only approve computers you recognize.",
                parent=self.winfo_toplevel(),
            )
            if approved:
                self.pairings.authorize_client(
                    device_id,
                    peer.get("name", "Computer"),
                    peer.get("ip", ""),
                    "barrier-approved",
                )
                accepted.append(peer)
                self._queue_log(f'[Mixput] Approved {peer.get("name", "computer")}.')
                self._refresh_authorized_devices()
            else:
                self._rejected_clients.add(device_id)
                self._queue_log(f'[Mixput] Rejected {peer.get("name", "computer")}.')

        if len(accepted) > 3:
            accepted = accepted[:3]
        screen_names = [self.discovery.screen_name]
        screen_names.extend(peer.get("screen_name") or f'mixput_{peer["id"][:8]}' for peer in accepted)
        screen_names = tuple(screen_names)
        if not self.manager.server_running or screen_names != self._server_screen_names:
            try:
                fingerprint = self.manager.start_server(
                    screen_names,
                    local_screen=self.discovery.screen_name,
                )
                self.discovery.set_endpoint(
                    tcp_port=BARRIER_PORT,
                    sharing=True,
                    tls_fingerprint=fingerprint,
                )
                self._server_screen_names = screen_names
                self._server_status = "listening"
                self._client_status = "disconnected"
                self._active_host = None
                self._session_devices = [
                    {
                        "id": "host" if index == 0 else peer["id"],
                        "name": socket.gethostname() if index == 0 else peer.get("name", "Computer"),
                        "index": index,
                    }
                    for index, peer in enumerate([None, *accepted])
                ]
                self._queue_log("[Mixput] Barrier server is sharing this desktop.")
            except (BarrierError, OSError, ValueError) as error:
                self._server_status = "error"
                self._queue_log(f"[Mixput] {error}")
                messagebox.showerror("Barrier could not start", str(error), parent=self)

        self._refresh_status()

    def _join_server(self, host):
        self.manager.stop_server()
        fingerprint = host.get("tls_fingerprint", "")
        if not fingerprint:
            return
        address = host.get("ip", "")
        endpoint = (address, fingerprint)
        paired = self.pairings.get_host(address, BARRIER_PORT)
        if not paired or paired.get("host_id") != host.get("id") or paired.get("token") != fingerprint:
            approved = messagebox.askyesno(
                "Trust this computer?",
                f'{host.get("name", "Computer")} ({address}) is the session coordinator.\n\n'
                f"Barrier certificate fingerprint:\n{fingerprint}\n\n"
                "Confirm this fingerprint with the other computer before trusting it. "
                "The discovery announcement itself is not authenticated.",
                parent=self.winfo_toplevel(),
            )
            if not approved:
                self._client_status = "disconnected"
                self._refresh_status()
                return
            self.pairings.save_host(
                address,
                BARRIER_PORT,
                host.get("id", ""),
                host.get("name", "Computer"),
                fingerprint,
            )
        if self._active_client_endpoint == endpoint and self.manager.client_running:
            return
        try:
            self.manager.start_client(
                address,
                self.discovery.screen_name,
                fingerprint,
            )
            self._active_client_endpoint = endpoint
            self._active_host = host.get("id")
            self._client_status = "connected"
            self._server_status = "stopped"
            self.client._devices = [
                {"id": "host", "name": host.get("name", "Host"), "index": 0},
                {"id": self.pairings.device_id, "name": socket.gethostname(), "index": 1},
            ]
            self._queue_log(f'[Mixput] Barrier client connecting to {host.get("name", address)}.')
        except (BarrierError, OSError, ValueError) as error:
            self._client_status = "error"
            self._queue_log(f"[Mixput] {error}")
        self._refresh_status()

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
        except (BarrierError, OSError) as error:
            messagebox.showerror("Barrier setup failed", str(error), parent=self)
            return
        self._sharing_enabled = True
        self._prompted_clients.clear()
        self._rejected_clients.clear()
        self.discovery.set_endpoint(
            tcp_port=BARRIER_PORT,
            sharing=True,
            tls_fingerprint=fingerprint,
        )
        self.on_sharing_changed(True, BARRIER_PORT)
        self.start_button.configure(state=tk.DISABLED)
        self.stop_button.configure(state=tk.NORMAL)
        self._server_status = "listening"
        self._queue_log("[Mixput] Discovering computers and selecting the session coordinator.")
        self._apply_discovered_devices(self._discovered_devices)

    def stop_server(self):
        self._sharing_enabled = False
        self.discovery.set_endpoint(sharing=False, tls_fingerprint="")
        self.manager.shutdown()
        self._server_status = "stopped"
        self._client_status = "disconnected"
        self._active_client_endpoint = None
        self._active_host = None
        self._server_screen_names = ()
        self._session_devices = []
        self.client._devices = []
        self.on_sharing_changed(False, BARRIER_PORT)
        self.start_button.configure(state=tk.NORMAL)
        self.stop_button.configure(state=tk.DISABLED)
        self._refresh_status()
        self._queue_log("[Mixput] Sharing stopped.")

    def connect_discovered_device(self, address, port=BARRIER_PORT):
        peer = next(
            (item for item in self._discovered_devices if item.get("ip") == str(address)),
            None,
        )
        if not peer or not peer.get("tls_fingerprint"):
            messagebox.showerror(
                "Computer not ready",
                "Select a computer that is currently advertising Mixput sharing.",
                parent=self,
            )
            return False
        if not self._sharing_enabled:
            self.start_server()
        self._join_server(peer)
        return self.manager.client_running

    def disconnect_client(self):
        self.manager.stop_client()
        self._client_status = "disconnected"
        self._active_client_endpoint = None
        self.client._devices = []
        self._refresh_status()

    def send_chat_message(self, _text):
        return False

    def revoke_device(self, device_id):
        removed = self.pairings.revoke_client(device_id)
        if removed:
            self._refresh_authorized_devices()
            self._server_screen_names = ()
            self._queue_log("[Mixput] Device authorization removed.")
            self._apply_discovered_devices(self._discovered_devices)
        return removed

    def revoke_selected_device(self):
        selected = self.authorized_list.curselection()
        if not selected or selected[0] >= len(self._authorized_devices):
            return
        device = self._authorized_devices[selected[0]]
        if messagebox.askyesno(
            "Forget computer",
            f'Forget {device.get("name", "this computer")}? It will need approval again.',
            parent=self,
        ):
            self.revoke_device(device["id"])

    def _refresh_authorized_devices(self):
        self._authorized_devices = self.pairings.list_authorized_clients()
        if not hasattr(self, "authorized_list"):
            return
        self.authorized_list.delete(0, tk.END)
        for device in self._authorized_devices:
            self.authorized_list.insert(
                tk.END,
                f'{device.get("name", "Computer")} · {device.get("address", "")}',
            )

    def _refresh_status(self):
        if self._client_status == "connected":
            label = f'Connected to {self._active_host or "session host"}'
        elif self._server_status == "error" or self._client_status == "error":
            label = "Barrier connection error · open diagnostics"
        elif self.manager.server_running:
            label = "Sharing active · this computer is the session host"
        elif self.manager.client_running:
            label = "Connecting to the session host"
        elif self._sharing_enabled:
            label = "Searching for the session host"
        else:
            label = "Not sharing"
        self.status_label.configure(text=label)
        devices = self._session_devices or [
            {"id": "host", "name": socket.gethostname(), "index": 0}
        ]
        self.on_state_changed({
            "devices": devices,
            "owner": "host",
            "server_status": self._server_status,
            "client_status": self._client_status,
            "port": BARRIER_PORT,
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
                if isinstance(child, (tk.Listbox, tk.Text, tk.Entry)):
                    child.configure(
                        bg=colors["bg_main"],
                        fg=colors["text_primary"],
                        insertbackground=colors["text_primary"],
                        selectbackground=colors["border"],
                    )
                elif isinstance(child, tk.Button):
                    child.configure(
                        bg=colors["bg_main"],
                        fg=colors["text_primary"],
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
        self.discovery.stop()
        self.manager.shutdown()
        self.on_sharing_changed(False, BARRIER_PORT)

    def destroy(self):
        self.shutdown()
        super().destroy()


def create_server_preferences(parent):
    panel = ServerPreferences(parent)
    panel.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
    return panel
