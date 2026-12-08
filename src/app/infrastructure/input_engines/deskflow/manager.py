"""Launch and supervise the Deskflow desktop application.

Mixput does not configure Deskflow or participate in its network sessions.
Deskflow owns discovery, pairing, authentication, ports and topology.
"""
from __future__ import annotations
import os
import platform
import shutil
import subprocess
import threading
from pathlib import Path

FLATPAK_APP_ID = "org.deskflow.deskflow"

class DeskflowError(RuntimeError):
    """Raised when Deskflow cannot be located or launched."""

class DeskflowManager:
    """Launch only the Deskflow GUI process started by this Mixput instance."""
    def __init__(self, logger=None):
        self.logger = logger or (lambda _message: None)
        self._process = None
        self._lock = threading.RLock()
        self._command = None

    @staticmethod
    def _native_candidates():
        if os.name == "nt":
            roots = (
                Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Deskflow",
                Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Deskflow",
                Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs" / "Deskflow",
            )
            return [root / "deskflow.exe" for root in roots]
        if platform.system() == "Darwin":
            return [Path("/Applications/Deskflow.app/Contents/MacOS/Deskflow")]
        return [Path("/usr/bin/deskflow"), Path("/usr/local/bin/deskflow")]

    @classmethod
    def _find_native(cls):
        for name in ("deskflow", "deskflow.exe"):
            found = shutil.which(name)
            if found:
                return found
        return next((str(path) for path in cls._native_candidates() if path.is_file()), None)

    @staticmethod
    def _find_flatpak():
        flatpak = shutil.which("flatpak")
        if not flatpak:
            return None
        try:
            result = subprocess.run([flatpak, "info", FLATPAK_APP_ID],
                capture_output=True, text=True, timeout=6, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return flatpak if result.returncode == 0 else None

    def resolve_command(self):
        native = self._find_native()
        if native:
            return [native]
        flatpak = self._find_flatpak()
        if flatpak:
            return [flatpak, "run", FLATPAK_APP_ID]
        return None

    def availability(self):
        command = self.resolve_command()
        if not command:
            return False, "Deskflow was not found. Install the Deskflow desktop application."
        self._command = command
        return True, "Deskflow is installed and ready."

    @property
    def running(self):
        return self._process is not None and self._process.poll() is None

    def launch(self):
        with self._lock:
            if self.running:
                return True
            available, reason = self.availability()
            if not available:
                raise DeskflowError(reason)
            options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, close_fds=True)
            if os.name == "nt":
                options["creationflags"] = (getattr(subprocess, "DETACHED_PROCESS", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            else:
                options["start_new_session"] = True
            try:
                self._process = subprocess.Popen(self._command, **options)
            except OSError as error:
                self._process = None
                raise DeskflowError(f"Could not launch Deskflow: {error}") from error
        self.logger("Deskflow launched by Mixput.")
        return True

    def stop(self):
        with self._lock:
            process, self._process = self._process, None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
        self.logger("Deskflow process launched by Mixput was stopped.")

    def shutdown(self):
        self.stop()
