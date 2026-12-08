"""Deskflow 1.27+ process integration for Mixput keyboard/mouse sharing."""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID


DESKFLOW_PORT = 24800
MIN_DESKFLOW_VERSION = (1, 27, 0)
FLATPAK_APP_ID = "org.deskflow.deskflow"
_MAX_COMPUTERS = 4
_NAME = re.compile(r"[^a-zA-Z0-9_.-]+")


class DeskflowError(RuntimeError):
    """Raised when Deskflow cannot be located, configured, or started."""


def _config_directory() -> Path:
    if os.name == "nt":
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif platform.system() == "Darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = root / "Mixput" / "deskflow"
    path.mkdir(parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:
        pass
    return path


def normalize_computer_name(value: str) -> str:
    name = _NAME.sub("_", str(value).strip()).strip("._-").lower()
    if not name:
        raise ValueError("A computer needs a non-empty Deskflow name.")
    return name[:64]


def computer_name_for_token(token: str) -> str:
    import hashlib

    if not isinstance(token, str) or len(token) < 32:
        raise ValueError("A valid paired-device secret is required.")
    try:
        encoded = token.encode("ascii")
    except UnicodeEncodeError as error:
        raise ValueError("The paired-device secret must be ASCII.") from error
    return "m_" + hashlib.sha256(encoded).hexdigest()[:24]


def build_server_config(computer_names: Iterable[str]) -> str:
    """Build Deskflow's default horizontal screen links for the session."""
    names = [normalize_computer_name(name) for name in computer_names]
    if not names:
        raise ValueError("At least one computer is required.")
    if len(names) > _MAX_COMPUTERS:
        raise ValueError("A Mixput session can contain at most four computers.")
    if len(set(names)) != len(names):
        raise ValueError("Each computer must have a unique Deskflow name.")

    lines = ["section: links"]
    for index, name in enumerate(names):
        lines.append(f"    {name}:")
        if index > 0:
            lines.append(f"        left = {names[index - 1]}")
        if index + 1 < len(names):
            lines.append(f"        right = {names[index + 1]}")
    lines.extend(["end", ""])
    return "\n".join(lines)


def _safe_path(path: Path) -> str:
    return str(path.resolve()).replace("\\", "/")


class DeskflowManager:
    """Own exactly one Deskflow core process in either server or client mode."""

    def __init__(self, profile_dir: str | Path | None = None, logger=None):
        self._custom_profile_dir = profile_dir is not None
        self.profile_dir = Path(profile_dir) if profile_dir else _config_directory()
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.logger = logger or (lambda _message: None)
        self._lock = threading.RLock()
        self._process: subprocess.Popen | None = None
        self._role: str | None = None
        self._log_stream = None
        self._binary: str | None = None
        self._command_prefix: list[str] | None = None

    def _flatpak_launcher(self) -> str | None:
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
        return flatpak if result.returncode == 0 else None

    def _write_settings(
        self, role: str, local_name: str, computer_names: Iterable[str] = (),
        remote_host: str | None = None,
    ) -> Path:
        if role not in ("server", "client"):
            raise ValueError("Deskflow role must be server or client.")
        local = normalize_computer_name(local_name)
        certificate = self.profile_dir / "tls" / "deskflow.pem"
        lines = [
            "[core]",
            f"coreMode={'2' if role == 'server' else '1'}",
            f"computerName={local}",
            f"port={DESKFLOW_PORT}",
            "",
            "[security]",
            "tlsEnabled=true",
            "checkPeerFingerprints=true",
            f"certificate={_safe_path(certificate)}",
            "",
            "[log]",
            f"file={_safe_path(self.profile_dir / (role + '.log'))}",
            "level=INFO",
            "toFile=false",
            "",
        ]
        if role == "server":
            names = [normalize_computer_name(name) for name in computer_names]
            if local not in names:
                names.insert(0, local)
            if len(names) > _MAX_COMPUTERS or len(set(names)) != len(names):
                raise ValueError("Invalid Deskflow computer topology.")
            config_path = self.profile_dir / "server-links.conf"
            config_path.write_text(build_server_config(names), encoding="utf-8")
            lines.extend([
                "[server]",
                "externalConfig=true",
                f"externalConfigFile={_safe_path(config_path)}",
                "enableClipboard=false",
                "enableSwitchDelay=true",
                "switchDelay=250",
                "",
            ])
            for name in names:
                lines.extend([f"[computer_{name}]", f"name={name}", ""])
        else:
            if not remote_host or any(char.isspace() for char in remote_host) or remote_host.startswith("-"):
                raise ValueError("A valid Deskflow server address is required.")
            lines.extend(["[client]", f"remoteHost={remote_host}", ""])
        settings = self.profile_dir / f"{role}-settings.conf"
        settings.write_text("\n".join(lines), encoding="utf-8")
        try:
            settings.chmod(0o600)
        except OSError:
            pass
        return settings

    def _log_file(self, role: str):
        if self._log_stream:
            self._log_stream.close()
        self._log_stream = (self.profile_dir / f"{role}.log").open("a", encoding="utf-8")
        return self._log_stream

    def _start(self, role: str, command: list[str]) -> None:
        available, reason = self.availability()
        if not available:
            raise DeskflowError(reason)
        with self._lock:
            self.stop()
            self._log_file(role)
            self._process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=self._log_stream,
                stderr=subprocess.STDOUT, cwd=str(self.profile_dir),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self._role = role
            time.sleep(0.35)
            if self._process.poll() is not None:
                self._process = None
                self._role = None
                raise DeskflowError(
                    f"Deskflow {role} exited during startup. Check {role}.log."
                )
        self.logger(f"Deskflow {role} process started.")

    def start_server(self, computer_names: Iterable[str], local_computer: str) -> str:
        with self._lock:
            available, reason = self.availability()
            if not available:
                raise DeskflowError(reason)
            fingerprint = self.ensure_certificate()
            settings = self._write_settings("server", local_computer, computer_names)
            self._start("server", [*self._command_prefix, "server", "-s", str(settings)])
            return fingerprint

    def start_client(
        self, server_address: str, local_computer: str, server_fingerprint: str
    ) -> str:
        with self._lock:
            available, reason = self.availability()
            if not available:
                raise DeskflowError(reason)
            self.trust_fingerprint(server_fingerprint, "server")
            fingerprint = self.ensure_certificate()
            settings = self._write_settings(
                "client", local_computer, remote_host=server_address
            )
            self._start(
                "client", [*self._command_prefix, "client", server_address, "-s", str(settings)]
            )
            return fingerprint

    def trust_client_fingerprint(self, fingerprint: str) -> None:
        self.trust_fingerprint(fingerprint, "client")

    def stop(self) -> None:
        with self._lock:
            process, self._process = self._process, None
            self._role = None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        if self._log_stream:
            self._log_stream.close()
            self._log_stream = None

    @property
    def server_running(self) -> bool:
        return self._role == "server" and self._process is not None and self._process.poll() is None

    @property
    def client_running(self) -> bool:
        return self._role == "client" and self._process is not None and self._process.poll() is None

    def shutdown(self) -> None:
        self.stop()
