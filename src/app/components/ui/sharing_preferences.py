"""Sharing page: discover nearby Mixput instances and delegate KVM to Deskflow."""
import queue
import tkinter as tk
from tkinter import messagebox

from app.components import theme
from app.infrastructure.input_engines.deskflow import DeskflowError, DeskflowManager
from app.components.core.diagnostics import log_path, open_log_directory
from app.components.core.networking.device_discovery import DeviceDiscovery
from app.components.core.networking.network import get_active_network_info


class ServerPreferences(tk.Frame):
    """A lightweight launcher and LAN presence view; Deskflow owns all sessions."""

    def __init__(self, parent, discovery=None):
        self.colors = theme.CURRENT_THEME
        super().__init__(parent, bg=self.colors["bg_secondary"])
        self._events = queue.Queue()
        self._poll_id = None
        self.manager = DeskflowManager(logger=self._queue_log)
        self._owns_discovery = discovery is None
        self.discovery = discovery or DeviceDiscovery(on_devices=self._queue_discovered_devices)
        if discovery is not None:
            previous_callback = getattr(discovery, "on_devices", None)

            def notify_both(devices):
                if previous_callback:
                    previous_callback(devices)
                self._queue_discovered_devices(devices)

            self.discovery.on_devices = notify_both

        self._discovered_devices = []
        self.local_ip = "0.0.0.0"
        self.on_activity = lambda message: None
        self._build()
        self._poll_id = self.after(80, self._drain_events)
        self.refresh_network_info()
        self._queue_log(f"[Mixput] Diagnostic log: {log_path()}")
        self.discovery.start()
        self.after(300, self._check_deskflow)

    def _build(self):
        c = self.colors
        self.configure(
            bg=c["bg_secondary"],
            highlightbackground=c["border"],
            highlightthickness=1,
        )
        tk.Label(
            self, text="Keyboard and mouse sharing",
            font=("Arial", 14, "bold"), bg=c["bg_secondary"],
            fg=c["text_primary"],
        ).pack(anchor=tk.W, padx=16, pady=(16, 4))
        tk.Label(
            self,
            text=(
                "Mixput discovers nearby computers. Deskflow handles connections, "
                "peer trust, screen layout, edge switching, keyboard and mouse."
            ),
            font=("Arial", 9), bg=c["bg_secondary"], fg=c["text_secondary"],
            justify=tk.LEFT, wraplength=680,
        ).pack(anchor=tk.W, padx=16, pady=(0, 14))

        self.status_label = tk.Label(
            self, text="Checking Deskflow…", font=("Arial", 10, "bold"),
            anchor=tk.W, bg=c["bg_main"], fg=c["text_secondary"],
            padx=12, pady=11,
        )
        self.status_label.pack(fill=tk.X, padx=12, pady=(0, 10))

        actions = tk.Frame(self, bg=c["bg_secondary"])
        actions.pack(fill=tk.X, padx=12, pady=(0, 12))
        self.open_button = self._button(actions, "Open Deskflow", self.open_deskflow)
        self.open_button.pack(side=tk.LEFT)
        self.refresh_button = self._button(actions, "Refresh devices", self.refresh_devices)
        self.refresh_button.pack(side=tk.LEFT, padx=(8, 0))
        self.diagnostics_button = self._button(actions, "Open diagnostics", self.open_diagnostics)
        self.diagnostics_button.pack(side=tk.RIGHT)

        tk.Label(
            self, text="Nearby computers", font=("Arial", 10, "bold"),
            bg=c["bg_secondary"], fg=c["text_primary"],
        ).pack(anchor=tk.W, padx=14, pady=(4, 6))
        self.devices_list = tk.Listbox(
            self, height=8, relief=tk.FLAT, borderwidth=0,
            bg=c["bg_main"], fg=c["text_primary"],
            selectbackground=c["border"], activestyle="none",
        )
        self.devices_list.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 8))

        footer = tk.Frame(self, bg=c["bg_secondary"])
        footer.pack(fill=tk.X, padx=12, pady=(0, 12))
        self.local_address_label = tk.Label(
            footer, text="This computer: checking network…",
            font=("Arial", 9), bg=c["bg_secondary"], fg=c["text_secondary"],
        )
        self.local_address_label.pack(side=tk.LEFT)
        self.copy_button = self._button(footer, "Copy selected IP", self.copy_selected_ip)
        self.copy_button.pack(side=tk.RIGHT)

    def _button(self, parent, text, command):
        return tk.Button(
            parent, text=text, command=command, relief=tk.FLAT,
            cursor="hand2", padx=12, pady=8,
            bg=self.colors["bg_main"], fg=self.colors["text_primary"],
            activebackground=self.colors["border"],
            activeforeground=self.colors["text_primary"],
        )

    def _queue_log(self, message):
        self._events.put(("log", str(message)))

    def _queue_discovered_devices(self, devices):
        self._events.put(("devices", devices))

    def _drain_events(self):
        try:
            while True:
                try:
                    event, payload = self._events.get_nowait()
                except queue.Empty:
                    break
                if event == "log":
                    self.on_activity(payload)
                elif event == "devices":
                    self._apply_discovered_devices(payload)
        except tk.TclError:
            return
        if self.winfo_exists():
            self._poll_id = self.after(80, self._drain_events)

    def _check_deskflow(self):
        available, reason = self.manager.availability()
        self.status_label.configure(
            text=reason if available else "Deskflow unavailable · install Deskflow"
        )
        self.open_button.configure(state=tk.NORMAL if available else tk.DISABLED)
        if not available:
            self._queue_log(f"[Mixput] {reason}")

    def open_deskflow(self):
        try:
            self.manager.open()
            self.status_label.configure(
                text="Deskflow opened · configure and connect computers there"
            )
            self._queue_log(
                "[Mixput] Deskflow owns role selection, peer trust, connection and screen layout."
            )
            return True
        except (DeskflowError, OSError) as error:
            self.status_label.configure(text="Could not open Deskflow")
            messagebox.showerror("Deskflow could not open", str(error), parent=self)
            return False

    def _apply_discovered_devices(self, devices):
        self._discovered_devices = [
            item for item in (devices or [])
            if isinstance(item, dict)
            and isinstance(item.get("ip"), str)
            and isinstance(item.get("name"), str)
        ]
        self.devices_list.delete(0, tk.END)
        for device in self._discovered_devices:
            self.devices_list.insert(
                tk.END, f'{device["name"]}  ·  {device["ip"]}:24800'
            )
        if not self._discovered_devices:
            self.devices_list.insert(tk.END, "No nearby Mixput computers found")
        self._queue_log(
            f"[Mixput] Nearby computers detected: {len(self._discovered_devices)}"
        )

    def refresh_devices(self):
        self.discovery.refresh()
        self.refresh_network_info()

    def copy_selected_ip(self):
        selected = self.devices_list.curselection()
        if not selected or selected[0] >= len(self._discovered_devices):
            messagebox.showinfo(
                "Select a computer", "Select a nearby computer first.", parent=self
            )
            return
        address = self._discovered_devices[selected[0]]["ip"]
        self.clipboard_clear()
        self.clipboard_append(address)
        self.status_label.configure(
            text=f"Copied {address} · paste it into Deskflow's client settings"
        )

    def refresh_network_info(self):
        _interface, self.local_ip = get_active_network_info()
        self.local_address_label.configure(text=f"This computer: {self.local_ip}")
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
        if self._poll_id is not None:
            try:
                self.after_cancel(self._poll_id)
            except tk.TclError:
                pass
            self._poll_id = None
        if self._owns_discovery:
            self.discovery.stop()
        self.manager.shutdown()

    def destroy(self):
        self.shutdown()
        super().destroy()


def create_server_preferences(parent, discovery=None):
    panel = ServerPreferences(parent, discovery=discovery)
    panel.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
    return panel
