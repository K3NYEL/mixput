"""Launch Deskflow's own GUI without managing its connection configuration."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
from pathlib import Path

FLATPAK_APP_ID = "org.deskflow.deskflow"


class DeskflowError(RuntimeError):
    """Raised when Deskflow cannot be found or launched."""


class DeskflowManager:
    """Locate and open Deskflow; never configure or supervise its sessions."""

    def __init__(self, logger=None):
        self.logger = logger or (lambda _message: None)
        self._launch_command: list[str] | None = None

    @staticmethod
    def _native_candidates() -> list[Path]:
        if os.name == "nt":
            roots = (
                Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Deskflow",
                Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Deskflow",
                Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs" / "Deskflow",
            )
            names = ("deskflow.exe", "Deskflow.exe")
            return [root / name for root in roots for name in names]
        if platform.system() == "Darwin":
            return [
                Path("/Applications/Deskflow.app/Contents/MacOS/Deskflow"),
                Path("/Applications/Deskflow.app/Contents/MacOS/deskflow"),
            ]
        return [Path("/usr/bin/deskflow"), Path("/usr/local/bin/deskflow")]

    @staticmethod
    def _flatpak_command() -> list[str] | None:
        flatpak = shutil.which("flatpak")
        if not flatpak:
            return None
        try:
            result = subprocess.run(
                [flatpak, "info", FLATPAK_APP_ID],
                capture_output=True, text=True, timeout=5, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode == 0:
            return [flatpak, "run", FLATPAK_APP_ID]
        return None

    def availability(self) -> tuple[bool, str]:
        for command in ("deskflow", "deskflow.exe", "Deskflow.exe"):
            located = shutil.which(command)
            if located:
                self._launch_command = [located]
                return True, "Deskflow is installed"
        native = next((path for path in self._native_candidates() if path.is_file()), None)
        if native:
            self._launch_command = [str(native)]
            return True, "Deskflow is installed"
        flatpak = self._flatpak_command()
        if flatpak:
            self._launch_command = flatpak
            return True, "Deskflow Flatpak is installed"
        self._launch_command = None
        return False, (
            "Deskflow was not found. Install Deskflow on this computer "
            "and then reopen it from Mixput."
        )

    def open(self) -> bool:
        available, reason = self.availability()
        if not available or not self._launch_command:
            raise DeskflowError(reason)
        try:
            options = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "close_fds": True,
            }
            if os.name == "nt":
                options["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            else:
                options["start_new_session"] = True
            subprocess.Popen(self._launch_command, **options)
        except OSError as error:
            raise DeskflowError(f"Could not open Deskflow: {error}") from error
        self.logger("[Mixput] Opened Deskflow. Connection setup remains in Deskflow.")
        return True

    def shutdown(self) -> None:
        """Mixput does not own Deskflow's process or session lifecycle."""
        return None
