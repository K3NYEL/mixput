"""Small launcher UI for the independently managed Deskflow application."""
import tkinter as tk
from tkinter import messagebox
from app.components import theme
from app.infrastructure.input_engines.deskflow import DeskflowError, DeskflowManager
from app.components.core.diagnostics import log_path, open_log_directory

class ServerPreferences(tk.Frame):
    """Display Deskflow availability and control only Mixput-owned launches."""
    def __init__(self, parent):
        self.colors = theme.CURRENT_THEME
        super().__init__(parent, bg=self.colors["bg_secondary"])
        self.manager = DeskflowManager(logger=self._log)
        self.on_activity = lambda _message: None
        self._build()
        self.refresh_status()

    def _build(self):
        c = self.colors
        self.configure(bg=c["bg_secondary"], highlightbackground=c["border"], highlightthickness=1)
        tk.Label(self, text="Deskflow", font=("Arial", 15, "bold"),
            bg=c["bg_secondary"], fg=c["text_primary"]).pack(anchor=tk.W, padx=16, pady=(16, 4))
        tk.Label(self, text=("Deskflow manages computer discovery, server/client setup, "
            "pairing, authentication, network ports, screen arrangement and keyboard/mouse "
            "sharing. Mixput only launches or stops the application."),
            font=("Arial", 9), justify=tk.LEFT, wraplength=680,
            bg=c["bg_secondary"], fg=c["text_secondary"]).pack(anchor=tk.W, padx=16, pady=(0, 14))
        self.status_label = tk.Label(self, text="Checking Deskflow…", anchor=tk.W,
            font=("Arial", 10, "bold"), padx=12, pady=11,
            bg=c["bg_main"], fg=c["text_secondary"])
        self.status_label.pack(fill=tk.X, padx=12, pady=(0, 12))
        actions = tk.Frame(self, bg=c["bg_secondary"])
        actions.pack(fill=tk.X, padx=12, pady=(0, 12))
        self.open_button = self._button(actions, "Open Deskflow", self.open_deskflow)
        self.open_button.pack(side=tk.LEFT)
        self.stop_button = self._button(actions, "Stop Deskflow", self.stop_deskflow)
        self.stop_button.pack(side=tk.LEFT, padx=(8, 0))
        self.refresh_button = self._button(actions, "Refresh status", self.refresh_status)
        self.refresh_button.pack(side=tk.LEFT, padx=(8, 0))
        self.diagnostics_button = self._button(actions, "Open Mixput diagnostics", self.open_diagnostics)
        self.diagnostics_button.pack(side=tk.RIGHT)

    def _button(self, parent, label, command):
        return tk.Button(parent, text=label, command=command, relief=tk.FLAT, cursor="hand2",
            padx=12, pady=8, bg=self.colors["bg_main"], fg=self.colors["text_primary"],
            activebackground=self.colors["border"], activeforeground=self.colors["text_primary"])

    def _log(self, message):
        self.on_activity("[Mixput] " + str(message))

    def refresh_status(self):
        available, reason = self.manager.availability()
        if not available:
            self.status_label.configure(text=reason, fg=self.colors["text_secondary"])
            self.open_button.configure(state=tk.DISABLED)
        else:
            text = "Deskflow is running (started by Mixput)." if self.manager.running else reason
            self.status_label.configure(text=text, fg=self.colors["text_primary"])
            self.open_button.configure(state=tk.NORMAL)
        self.stop_button.configure(state=tk.NORMAL if self.manager.running else tk.DISABLED)
        return available

    def open_deskflow(self):
        try:
            self.manager.launch()
            self.refresh_status()
        except DeskflowError as error:
            messagebox.showerror("Deskflow could not start", str(error), parent=self)
            self._log(f"Launch failed: {error}")

    def stop_deskflow(self):
        self.manager.stop()
        self.refresh_status()

    def open_diagnostics(self):
        try:
            path = open_log_directory()
            self._log(f"Diagnostics folder: {path}")
        except (OSError, RuntimeError) as error:
            messagebox.showerror("Mixput diagnostics",
                f"Could not open diagnostics.\n\nLog: {log_path()}\n\n{error}", parent=self)

    def apply_theme(self, colors):
        self.colors = colors
        self.configure(bg=colors["bg_secondary"], highlightbackground=colors["border"])
        self._apply_tree_theme(self, colors)

    def _apply_tree_theme(self, parent, colors):
        for child in parent.winfo_children():
            try:
                if isinstance(child, tk.Button):
                    child.configure(bg=colors["bg_main"], fg=colors["text_primary"],
                        activebackground=colors["border"], activeforeground=colors["text_primary"])
                elif isinstance(child, tk.Label):
                    child.configure(bg=child.master.cget("bg"),
                        fg=colors["text_secondary"] if child is not self.status_label else colors["text_primary"])
                elif isinstance(child, tk.Frame):
                    child.configure(bg=colors["bg_secondary"])
                self._apply_tree_theme(child, colors)
            except tk.TclError:
                continue

    def shutdown(self):
        self.manager.shutdown()

    def destroy(self):
        self.shutdown()
        super().destroy()

def create_server_preferences(parent):
    panel = ServerPreferences(parent)
    panel.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
    return panel
