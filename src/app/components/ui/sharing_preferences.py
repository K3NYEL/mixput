"""Compact Mixput UI backed by Deskflow for keyboard/mouse transport.

Mixput retains its encrypted pairing channel. Deskflow's TLS fingerprint and
the per-client screen identity are delivered only after that pairing succeeds.
"""
import ipaddress
import queue
import socket
import tkinter as tk
from tkinter import messagebox

from app.components import theme
from app.infrastructure.input_engines.deskflow import (
    DeskflowError,
    DeskflowManager,
    computer_name_for_token,
)
from app.components.core.diagnostics import log_path, open_log_directory
from app.components.core.networking.device_discovery import DeviceDiscovery
from app.components.core.networking.network import get_active_network_info
from app.components.core.networking.network_client import NetworkClient
from app.components.core.networking.network_server import NetworkServer
from app.components.core.pairing.pairing_store import PairingStore


class ServerPreferences(tk.Frame):
    """Owns discovery, secure pairing, and Deskflow process lifecycle."""

    def __init__(self, parent, discovery=None):
        self.colors = theme.CURRENT_THEME
        super().__init__(parent, bg=self.colors["bg_secondary"])
        self._ui_events = queue.Queue()
        self._ui_poll_id = None
        self.manager = DeskflowManager(logger=self._queue_log)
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
            on_deskflow_fingerprint=self._trust_deskflow_client_fingerprint,
        )
        self.client = NetworkClient(
            on_message=self._queue_log,
            on_status=self._queue_client_status,
            on_chat=self._queue_chat,
            on_session=self._queue_session,
            on_deskflow_metadata=self._queue_deskflow_metadata,
            pairing_store=self.pairings,
        )
        if discovery is not None:
            previous_callback = getattr(self.discovery, "on_devices", None)
            def notify_both(devices):
                if previous_callback:
                    previous_callback(devices)
                self._queue_discovered_devices(devices)
            self.discovery.on_devices = notify_both
        self._discovered_devices = []
        self._sharing_enabled = False
        self._is_server = False
        self._server_status = "stopped"
        self._deskflow_error = None
        self._client_status = "disconnected"
        self._active_port = 8080
        self._deskflow_client_endpoint = None
        self._deskflow_server_screens = ()
        self._session_devices = []
        self._authorized_devices = []
        self.local_ip = "0.0.0.0"
        self.chat_messages = []
        self.on_chat_message = lambda message: None
        self.on_state_changed = lambda state: None
        self.on_activity = lambda message: None
        self.on_sharing_changed = lambda sharing, port: None
        self.role_var = tk.StringVar(value="server")
        self._role = "server"
        self._build()
        self._ui_poll_id = self.after(40, self._drain_ui_events)
        self.refresh_network_info()
        self._queue_log(f"[Mixput] Diagnostic log: {log_path()}")
        self.discovery.start()
        self.after(400, self._check_deskflow_availability)

    def _check_deskflow_availability(self):
        available, reason = self.manager.availability()
        self.status_label.configure(
            text=reason if available else "Deskflow unavailable · install Deskflow 1.27.0+"
        )
        if not available:
            self._queue_log(f"[Mixput] {reason}")

    def _build(self):
        c = self.colors
        self.configure(bg=c["bg_secondary"], highlightbackground=c["border"], highlightthickness=1)
        tk.Label(
            self, text="Share keyboard and mouse", font=("Arial", 14, "bold"),
            bg=c["bg_secondary"], fg=c["text_primary"],
        ).pack(anchor=tk.W, padx=16, pady=(16, 4))
        tk.Label(
            self,
            text="Discover nearby computers, approve them once, and choose whether this computer is a Deskflow server or client.",
            font=("Arial", 9), bg=c["bg_secondary"], fg=c["text_secondary"],
            justify=tk.LEFT, wraplength=680,
        ).pack(anchor=tk.W, padx=16, pady=(0, 14))

        self.status_label = tk.Label(
            self, text="Choose how this computer joins the session",
            font=("Arial", 10, "bold"), anchor=tk.W,
            bg=c["bg_main"], fg=c["text_secondary"], padx=12, pady=11,
        )
        self.status_label.pack(fill=tk.X, padx=12, pady=(0, 10))

        role_frame = tk.Frame(self, bg=c["bg_secondary"])
        role_frame.pack(fill=tk.X, padx=12, pady=(0, 10))
        tk.Label(
            role_frame, text="This computer will act as:",
            font=("Arial", 9, "bold"), bg=c["bg_secondary"], fg=c["text_primary"],
        ).pack(anchor=tk.W, pady=(0, 5))
        for label, value in (
            ("Server · share this computer's keyboard and mouse", "server"),
            ("Client · connect to another computer", "client"),
        ):
            tk.Radiobutton(
                role_frame, text=label, value=value, variable=self.role_var,
                command=self._on_role_changed, anchor=tk.W,
                bg=c["bg_secondary"], fg=c["text_primary"],
                selectcolor=c["bg_main"], activebackground=c["bg_secondary"],
                activeforeground=c["text_primary"],
            ).pack(anchor=tk.W)

        actions = tk.Frame(self, bg=c["bg_secondary"])
        actions.pack(fill=tk.X, padx=12, pady=(0, 12))
        self.start_button = self._button(actions, "Start server", self.start_selected_role)
        self.start_button.pack(side=tk.LEFT)
        self.stop_button = self._button(actions, "Stop session", self.stop_server)
        self.stop_button.configure(state=tk.DISABLED)
        self.stop_button.pack(side=tk.LEFT, padx=(8, 0))
        self.transfer_button = self._button(actions, "Transfer control", self.transfer_control)
        self.transfer_button.configure(state=tk.DISABLED)
        self.transfer_button.pack(side=tk.LEFT, padx=(8, 0))
        self.layout_button = self._button(
            actions, "Configure screen layout", self.open_deskflow_layout
        )
        self.layout_button.pack(side=tk.LEFT, padx=(8, 0))
        self.apply_layout_button = self._button(
            actions, "Apply saved layout", self.apply_deskflow_layout
        )
        self.apply_layout_button.pack(side=tk.LEFT, padx=(8, 0))
        self.diagnostics_button = self._button(actions, "Open diagnostics", self.open_diagnostics)
        self.diagnostics_button.pack(side=tk.RIGHT)

        self.devices_heading = tk.Label(
            self, text="Computers in this session", font=("Arial", 10, "bold"),
            bg=c["bg_secondary"], fg=c["text_primary"],
        )
        self.devices_heading.pack(anchor=tk.W, padx=14, pady=(4, 6))
        self.devices_list = tk.Listbox(
            self, height=5, relief=tk.FLAT, borderwidth=0,
            bg=c["bg_main"], fg=c["text_primary"],
            selectbackground=c["border"], activestyle="none",
        )
        self.devices_list.pack(fill=tk.X, padx=12, pady=(0, 8))
        self.devices_list.bind("<Double-Button-1>", lambda _event: self.connect_selected_device())

        manual_frame = tk.Frame(self, bg=c["bg_secondary"])
        manual_frame.pack(fill=tk.X, padx=12, pady=(0, 12))
        tk.Label(
            manual_frame, text="Add computer manually",
            font=("Arial", 9, "bold"), bg=c["bg_secondary"], fg=c["text_primary"],
        ).pack(anchor=tk.W, pady=(0, 5))
        manual_fields = tk.Frame(manual_frame, bg=c["bg_secondary"])
        manual_fields.pack(fill=tk.X)
        self.manual_host_entry = tk.Entry(
            manual_fields, relief=tk.FLAT, bg=c["bg_main"], fg=c["text_primary"],
            insertbackground=c["text_primary"], font=("Arial", 10),
        )
        self.manual_host_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=7)
        self.manual_port_entry = tk.Entry(
            manual_fields, width=7, relief=tk.FLAT, bg=c["bg_main"],
            fg=c["text_primary"], insertbackground=c["text_primary"],
            font=("Arial", 10),
        )
        self.manual_port_entry.insert(0, "8080")
        self.manual_port_entry.pack(side=tk.LEFT, padx=(7, 0), ipady=7)
        self.manual_connect_button = self._button(
            manual_fields, "Connect", self.connect_manual_device
        )
        self.manual_connect_button.pack(side=tk.LEFT, padx=(7, 0))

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

    def transfer_control(self):
        """Switch the active desktop in a two-computer Mixput session."""
        try:
            if self._role == "server" and self.server.running:
                transferred = self.server.transfer_control()
            elif self._role == "client" and self.client.running:
                transferred = self.client.request_control_transfer()
            else:
                transferred = False
            if not transferred:
                messagebox.showinfo(
                    "Transfer control",
                    "Connect exactly two computers and make sure shared-control mode is enabled.",
                    parent=self,
                )
            return transferred
        except Exception as error:
            self._queue_log(f"[Mixput] Control transfer failed: {error}")
            messagebox.showerror("Transfer control", str(error), parent=self)
            return False

    def open_deskflow_layout(self):
        if self._role != "server":
            messagebox.showinfo(
                "Server mode required",
                "Configure the screen layout on the computer acting as the Deskflow server.",
                parent=self,
            )
            return False
        try:
            self.manager.open_layout_editor(self._authorized_deskflow_names())
            self._queue_log(
                "[Mixput] Deskflow layout editor opened. Arrange and save the screens, then click Apply saved layout."
            )
            return True
        except (DeskflowError, OSError, ValueError) as error:
            messagebox.showerror("Deskflow layout", str(error), parent=self)
            return False

    def apply_deskflow_layout(self):
        if self._role != "server" or not self._sharing_enabled:
            messagebox.showinfo(
                "Server session required",
                "Start a Mixput server session before applying its screen layout.",
                parent=self,
            )
            return False
        names = self._authorized_deskflow_names()
        if len(names) < 2:
            messagebox.showinfo(
                "No connected computers",
                "Connect and approve at least one client before applying a multi-screen layout.",
                parent=self,
            )
            return False
        self.manager.stop()
        self._deskflow_server_screens = ()
        self._start_deskflow_server()
        self._queue_log("[Mixput] Applied the saved Deskflow screen layout.")
        return self.manager.server_running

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
                elif event == "deskflow_metadata":
                    self._start_deskflow_client(payload)
                elif event == "discovered_devices":
                    self._apply_discovered_devices(payload)
                elif event == "deskflow_server_error":
                    self._apply_deskflow_server_error(payload)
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
        self._ui_events.put(("discovered_devices", devices))

    def _apply_discovered_devices(self, devices):
        self._discovered_devices = [
            item for item in devices
            if isinstance(item, dict) and item.get("sharing") is True
            and isinstance(item.get("id"), str) and len(item["id"]) == 32
        ]
        self._discovered_devices.sort(key=lambda item: item.get("name", "").lower())
        self.devices_list.delete(0, tk.END)
        if self._role == "client":
            for peer in self._discovered_devices:
                self.devices_list.insert(tk.END, f'{peer.get("name", "Server")} · {peer.get("ip", "Unknown")}')
            if not self._discovered_devices:
                self.devices_list.insert(tk.END, "No Mixput servers found")
        else:
            self.devices_list.insert(tk.END, f'This computer · {self.local_ip}')
            for device in self.server.connected_devices[1:]:
                self.devices_list.insert(tk.END, f'{device.get("name", "Client")} · connected')
    def _on_role_changed(self):
        if self._sharing_enabled:
            self.role_var.set(self._role)
            return
        self._role = self.role_var.get()
        self.devices_heading.configure(
            text="Computers in this session" if self._role == "server" else "Available servers"
        )
        self.start_button.configure(text="Start server" if self._role == "server" else "Connect as client")
        self.status_label.configure(
            text=("Server mode selected · this computer will share its input"
                  if self._role == "server"
                  else "Client mode selected · choose a discovered server below")
        )
        self._apply_discovered_devices(self._discovered_devices)

    def connect_selected_device(self):
        selected = self.devices_list.curselection()
        if not selected:
            messagebox.showinfo("Select a server", "Choose a discovered server from the list first.", parent=self)
            return False
        if self._role != "client":
            messagebox.showinfo("Client mode required", "Choose Client before connecting.", parent=self)
            return False
        index = selected[0]
        if index >= len(self._discovered_devices):
            return False
        peer = self._discovered_devices[index]
        return self.connect_discovered_device(
            peer.get("ip"), peer.get("port", 8080), expected_host_id=peer.get("id")
        )

    def connect_manual_device(self):
        if self._role != "client":
            messagebox.showinfo(
                "Client mode required",
                "Choose Client before adding a server manually.",
                parent=self,
            )
            return False
        host = self.manual_host_entry.get().strip()
        try:
            address = ipaddress.ip_address(host)
            if address.version != 4:
                raise ValueError
            port = int(self.manual_port_entry.get().strip())
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            messagebox.showerror(
                "Connection settings",
                "Enter a valid IPv4 address and TCP port (1–65535).",
                parent=self,
            )
            return False
        return self.connect_discovered_device(host, port)

    def _queue_server_devices(self, devices):
        try:
            self.after(0, self._apply_server_devices, devices)
        except tk.TclError:
            pass

    def _apply_server_devices(self, devices):
        self._session_devices = devices or []
        if hasattr(self, "transfer_button"):
            ready = self._sharing_enabled and len(self._session_devices) == 2
            self.transfer_button.configure(state=tk.NORMAL if ready else tk.DISABLED)
        self._refresh_authorized_devices()
        if self._sharing_enabled and self._role == "server" and self.server.running:
            self._start_deskflow_server()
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
        if hasattr(self, "transfer_button"):
            ready = self._sharing_enabled and len(devices) == 2
            self.transfer_button.configure(state=tk.NORMAL if ready else tk.DISABLED)
        if devices:
            names = [str(item.get("name", "Computer")) for item in sorted(
                devices, key=lambda item: item.get("index", 0)
            )]
            self.status_label.configure(text="Connected · " + " → ".join(names))
        self._publish_state()

    def _queue_deskflow_metadata(self, metadata):
        self._ui_events.put(("deskflow_metadata", metadata))

    def _authorized_deskflow_names(self, preferred_client_id=None):
        records = self.server.pairings.list_authorized_clients()
        records_by_id = {record.get("id"): record for record in records}
        ordered = []
        if preferred_client_id in records_by_id:
            ordered.append(records_by_id[preferred_client_id])
        connected_ids = [
            device.get("id") for device in self.server.connected_devices[1:]
            if device.get("id") in records_by_id and device.get("id") != preferred_client_id
        ]
        ordered.extend(records_by_id[device_id] for device_id in connected_ids)
        ordered.extend(
            record for record in records
            if record.get("id") != preferred_client_id and record.get("id") not in set(connected_ids)
        )
        names = [self.host_screen]
        for record in ordered[:3]:
            try:
                names.append(computer_name_for_token(record.get("token", "")))
            except ValueError:
                continue
        return tuple(names)

    def _trust_deskflow_client_fingerprint(self, client_id, fingerprint):
        # This callback runs in the Mixput socket worker. It performs no Tk calls:
        # the server topology must include this client before its fingerprint is
        # acknowledged and the client starts Deskflow.
        self.manager.trust_client_fingerprint(fingerprint)
        if self._role != "server" or not self._sharing_enabled:
            return
        names = self._authorized_deskflow_names(client_id)
        if self.manager.server_running and names == self._deskflow_server_screens:
            return
        try:
            self.manager.start_server(names, local_computer=self.host_screen)
        except (DeskflowError, OSError, ValueError) as error:
            self._ui_events.put(("deskflow_server_error", str(error)))
            raise
        self._deskflow_server_screens = names
        self._deskflow_error = None
        self._server_status = "connected"
        self._queue_log("[Mixput] Deskflow topology updated for an authenticated client.")

    def _apply_deskflow_server_error(self, message):
        self._deskflow_error = message
        self._server_status = "error"
        self._queue_log(f"[Mixput] Deskflow server error: {message}")
        self._publish_state()

    def _start_deskflow_server(self):
        computer_names = self._authorized_deskflow_names()
        if len(computer_names) < 2:
            self.manager.stop()
            self._deskflow_server_screens = ()
            self._deskflow_error = None
            return
        if self.manager.server_running and computer_names == self._deskflow_server_screens:
            return
        try:
            fingerprint = self.manager.start_server(
                computer_names, local_computer=self.host_screen
            )
            self.server.set_deskflow_fingerprint(fingerprint)
            self._deskflow_server_screens = computer_names
            self._deskflow_error = None
            self._queue_log("[Mixput] Deskflow server is active.")
        except (DeskflowError, OSError, ValueError) as error:
            self._server_status = "error"
            self._deskflow_error = str(error)
            self._queue_log(f"[Mixput] Deskflow server error: {error}")
            messagebox.showerror("Deskflow could not start", str(error), parent=self)
        self._publish_state()

    def _start_deskflow_client(self, metadata):
        fingerprint = metadata.get("tls_fingerprint")
        host = metadata.get("host")
        port = metadata.get("port", 8080)
        if not isinstance(fingerprint, str) or not host:
            return
        saved = self.client.pairings.get_host(host, port)
        if not saved or not saved.get("token"):
            self._queue_log("[Mixput] Deskflow is waiting for secure pairing credentials.")
            return
        endpoint = (host, fingerprint)
        if endpoint == self._deskflow_client_endpoint and self.manager.client_running:
            return
        try:
            local_name = computer_name_for_token(saved["token"])
            self.manager.start_client(host, local_name, fingerprint)
            self._deskflow_client_endpoint = endpoint
            self._queue_log(f"[Mixput] Deskflow client process launched for {host}.")
        except (DeskflowError, OSError, ValueError) as error:
            self._client_status = "error"
            self._queue_log(f"[Mixput] Deskflow client error: {error}")
        self._publish_state()

    def start_selected_role(self):
        return self.start_server() if self._role == "server" else self.connect_selected_device()

    def start_server(self):
        if self._sharing_enabled:
            return False
        available, reason = self.manager.availability()
        if not available:
            messagebox.showerror("Deskflow is required", reason, parent=self)
            return False
        self.refresh_network_info()
        if self.local_ip == "0.0.0.0":
            messagebox.showerror(
                "Network unavailable",
                "Connect this computer to the same local network as the other computers.",
                parent=self,
            )
            return False
        try:
            fingerprint = self.manager.ensure_certificate()
            self.server.set_deskflow_fingerprint(fingerprint)
        except (DeskflowError, OSError, ValueError) as error:
            messagebox.showerror("Deskflow setup failed", str(error), parent=self)
            return False
        self._role = "server"
        self.role_var.set("server")
        self._sharing_enabled = True
        self._is_coordinator = True
        self._server_status = "listening"
        self._deskflow_error = None
        self._deskflow_server_screens = ()
        if not self.server.start("0.0.0.0", 8080):
            self._sharing_enabled = False
            self._is_coordinator = False
            self.manager.shutdown()
            messagebox.showinfo("Mixput", "The sharing service is already starting or stopping.", parent=self)
            return False
        self.discovery.set_endpoint(tcp_port=8080, sharing=True)
        self.discovery.start()
        self.on_sharing_changed(True, 8080)
        self.start_button.configure(state=tk.DISABLED)
        self.stop_button.configure(state=tk.NORMAL)
        self._queue_log("[Mixput] Server mode active. Discovering clients on the local network.")
        self._publish_state()
        return True

    def connect_discovered_device(self, address, port=8080, expected_host_id=None):
        if self._sharing_enabled:
            return False
        available, reason = self.manager.availability()
        if not available:
            messagebox.showerror("Deskflow is required", reason, parent=self)
            return False
        host = str(address).strip()
        try:
            port = int(port)
            if not 1 <= port <= 65535:
                raise ValueError
        except (TypeError, ValueError):
            messagebox.showerror("Connection settings", "Invalid TCP port.", parent=self)
            return False
        peer = next(
            (item for item in self._discovered_devices
             if item.get("ip") == host and int(item.get("port", 8080)) == port),
            None,
        )
        if expected_host_id and (peer is None or peer.get("id") != expected_host_id):
            messagebox.showerror(
                "Computer identity changed",
                "The discovered server identity no longer matches. Refresh discovery and try again.",
                parent=self,
            )
            return False
        peer_name = peer.get("name", host) if peer else host
        saved = self.client.pairings.get_host(host, port)
        known_host_id = (
            expected_host_id or (peer.get("id") if peer else None)
            or (saved.get("host_id") if saved else None)
        )
        if saved and known_host_id and saved.get("host_id") != known_host_id:
            approved = messagebox.askyesno(
                "Computer identity changed",
                "The server identity at this address changed. Approve a new pairing?",
                parent=self.winfo_toplevel(),
            )
            if not approved:
                return False
            self.client.pairings.forget_host(host, port)
        elif not saved:
            approved = messagebox.askyesno(
                "Connect to server",
                f"Connect to {peer_name} ({host})?\n\n"
                "The server will also ask you to approve this computer.",
                parent=self.winfo_toplevel(),
            )
            if not approved:
                return False
        try:
            self.client.deskflow_fingerprint = self.manager.ensure_certificate()
        except (DeskflowError, OSError, ValueError) as error:
            messagebox.showerror("Deskflow setup failed", str(error), parent=self)
            return False
        self._role = "client"
        self.role_var.set("client")
        self._sharing_enabled = True
        self._is_coordinator = False
        self._client_status = "connecting"
        if not self.client.connect(host, port, expected_host_id=known_host_id):
            self._sharing_enabled = False
            self._client_status = "disconnected"
            return False
        self._server_status = "stopped"
        self.discovery.set_endpoint(tcp_port=8080, sharing=False)
        self.discovery.start()
        self.on_sharing_changed(False, 8080)
        self.start_button.configure(state=tk.DISABLED)
        self.stop_button.configure(state=tk.NORMAL)
        self._queue_log(f"[Mixput] Client mode connecting to {peer_name}.")
        self._publish_state()
        return True

    def stop_server(self):
        self._sharing_enabled = False
        self._is_coordinator = False
        if hasattr(self, "transfer_button"):
            self.transfer_button.configure(state=tk.DISABLED)
        self.discovery.set_endpoint(sharing=False)
        self.client.disconnect()
        self.server.stop()
        self.manager.shutdown()
        self._deskflow_client_endpoint = None
        self._deskflow_server_screens = ()
        self._server_status = "stopped"
        self._deskflow_error = None
        self._client_status = "disconnected"
        self._session_devices = []
        self.on_sharing_changed(False, self._active_port)
        self.start_button.configure(state=tk.NORMAL)
        self.stop_button.configure(state=tk.DISABLED)
        self._publish_state()
        self._queue_log("[Mixput] Session stopped.")

    def disconnect_client(self):
        self.client.disconnect()
        self.manager.stop()
        self._client_status = "disconnected"
        self._deskflow_client_endpoint = None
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
            self._deskflow_server_screens = ()
            self._start_deskflow_server()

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
        if status in ("stopped", "error") and self._sharing_enabled and self._role == "server":
            self.manager.stop()
            self._sharing_enabled = False
            self._deskflow_server_screens = ()
            self.discovery.set_endpoint(sharing=False)
            self.on_sharing_changed(False, self._active_port)
            self.start_button.configure(state=tk.NORMAL)
            self.stop_button.configure(state=tk.DISABLED)
            self._queue_log("[Mixput] Server session stopped because the Mixput listener is no longer active.")
        self._publish_state()

    def _queue_client_status(self, status):
        try:
            self.after(0, self._apply_client_status, status)
        except tk.TclError:
            pass

    def _apply_client_status(self, status):
        self._client_status = status
        if status == "disconnected" and self._role == "client":
            self.manager.stop()
            self._deskflow_client_endpoint = None
            if self._sharing_enabled:
                self._sharing_enabled = False
                self.start_button.configure(state=tk.NORMAL)
                self.stop_button.configure(state=tk.DISABLED)
        self._publish_state()

    def _publish_state(self):
        devices = self._session_devices or [
            {"id": "host", "name": socket.gethostname(), "index": 0}
        ]
        if self._deskflow_error:
            status_text = "Deskflow error · open diagnostics"
        elif self.manager.server_running:
            status_text = "Server active · this computer shares its keyboard and mouse"
        elif self.manager.client_running:
            status_text = "Client mode · Deskflow process launched"
        elif self._client_status == "connecting":
            status_text = "Connecting to the selected Mixput server…"
        elif self._server_status == "error" or self._client_status == "error":
            status_text = "Connection error · open diagnostics"
        elif self._sharing_enabled and self._role == "server":
            status_text = "Mixput server active · waiting for clients"
        elif self._sharing_enabled and self._role == "client":
            status_text = "Client active · waiting for Deskflow metadata"
        else:
            status_text = "Not sharing"
        self.status_label.configure(text=status_text)
        self.on_state_changed({
            "devices": devices, "owner": "host",
            "server_status": self._server_status if self._role == "server" else "stopped",
            "client_status": self._client_status, "port": self._active_port,
            "local_ip": self.local_ip, "role": self._role,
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
