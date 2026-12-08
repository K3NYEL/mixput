"""Deskflow 1.27+ process integration for Mixput keyboard/mouse sharing."""
from __future__ import annotations

import configparser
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


def build_server_config(
    computer_names: Iterable[str],
    screen_layout: dict[str, tuple[int, int]] | None = None,
) -> str:
    """Export Deskflow's saved screen-grid positions to its native links format."""
    names = [normalize_computer_name(name) for name in computer_names]
    if not names:
        raise ValueError("At least one computer is required.")
    if len(names) > _MAX_COMPUTERS:
        raise ValueError("A Mixput session can contain at most four computers.")
    if len(set(names)) != len(names):
        raise ValueError("Each computer must have a unique Deskflow name.")

    positions = {
        normalize_computer_name(name): (int(position[0]), int(position[1]))
        for name, position in (screen_layout or {}).items()
    }
    if not all(name in positions for name in names):
        positions = {name: (index, 0) for index, name in enumerate(names)}

    directions = {
        "left": (-1, 0), "right": (1, 0),
        "up": (0, -1), "down": (0, 1),
    }
    lines = ["section: links"]
    for name in names:
        x, y = positions[name]
        lines.append(f"    {name}:")
        for direction, (dx, dy) in directions.items():
            candidates = []
            for other in names:
                if other == name:
                    continue
                ox, oy = positions[other]
                if dx and oy == y and (ox - x) * dx > 0:
                    candidates.append((abs(ox - x), other))
                elif dy and ox == x and (oy - y) * dy > 0:
                    candidates.append((abs(oy - y), other))
            if candidates:
                lines.append(f"        {direction} = {min(candidates)[1]}")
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

    def _deskflow_settings_path(self) -> Path:
        if self._custom_profile_dir:
            return self.profile_dir / "Deskflow.conf"
        if os.name == "nt":
            roots = (
                Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Deskflow" / "settings",
                Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Deskflow" / "settings",
                Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming")) / "Deskflow",
            )
            candidates = [root / "Deskflow.conf" for root in roots]
        elif platform.system() == "Darwin":
            candidates = [Path.home() / "Library" / "Deskflow" / "Deskflow.conf"]
        else:
            config_home = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
            flatpak_settings = (
                Path.home() / ".var" / "app" / FLATPAK_APP_ID
                / "config" / "Deskflow" / "Deskflow.conf"
            )
            native_settings = config_home / "Deskflow" / "Deskflow.conf"
            native_gui_candidates = []
            native_core = self.find_binary()
            if native_core:
                native_gui_candidates.append(Path(native_core).with_name("deskflow"))
            located_gui = shutil.which("deskflow")
            if located_gui:
                native_gui_candidates.append(Path(located_gui))
            native_gui_available = any(
                candidate.is_file() for candidate in native_gui_candidates
            )
            if native_gui_available:
                candidates = [native_settings, Path("/etc/Deskflow/Deskflow.conf")]
            elif self._flatpak_launcher():
                # The Flatpak GUI reads its own sandboxed config directory,
                # even when deskflow-core is also installed on the host.
                return flatpak_settings
            elif native_core:
                candidates = [native_settings, Path("/etc/Deskflow/Deskflow.conf")]
            else:
                candidates = [native_settings, flatpak_settings, Path("/etc/Deskflow/Deskflow.conf")]
        return next((candidate for candidate in candidates if candidate.is_file()), candidates[0])

    def _read_screen_layout(self) -> dict[str, tuple[int, int]]:
        path = self._deskflow_settings_path()
        if not path.is_file():
            return {}
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        parser.optionxform = str
        try:
            parser.read(path, encoding="utf-8")
            section = parser["internalConfig"]
            columns = max(1, section.getint("numColumns", fallback=5))
            size = section.getint(r"screens\size", fallback=columns * 3)
            layout = {}
            for index in range(1, min(size, 100) + 1):
                name = section.get(rf"screens\{index}\name", "").strip()
                if name and name.lower() != "null":
                    layout[name] = ((index - 1) % columns, (index - 1) // columns)
            return layout
        except (OSError, configparser.Error, KeyError, ValueError):
            return {}

    def _ensure_layout_screens(self, computer_names: Iterable[str]) -> Path:
        names = [normalize_computer_name(name) for name in computer_names]
        path = self._deskflow_settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        parser.optionxform = str
        if path.is_file():
            try:
                parser.read(path, encoding="utf-8")
            except (OSError, configparser.Error):
                parser = configparser.ConfigParser(interpolation=None, strict=False)
                parser.optionxform = str
        if not parser.has_section("core"):
            parser.add_section("core")
        parser["core"]["coreMode"] = "2"
        if names:
            parser["core"]["computerName"] = names[0]
        if not parser.has_section("internalConfig"):
            parser.add_section("internalConfig")
        section = parser["internalConfig"]
        columns = max(1, section.getint("numColumns", fallback=5))
        rows = max(1, section.getint("numRows", fallback=3))
        size = max(15, columns * rows, section.getint(r"screens\size", fallback=0))
        occupied = set()
        for index in range(1, min(size, 100) + 1):
            current = section.get(rf"screens\{index}\name", "").strip()
            if current:
                occupied.add(current)
        next_slot = 1
        for name in names:
            if name in occupied:
                continue
            while next_slot <= size and section.get(rf"screens\{next_slot}\name", "").strip():
                next_slot += 1
            if next_slot > size:
                size = next_slot
            section[rf"screens\{next_slot}\name"] = name
            occupied.add(name)
            next_slot += 1
        section["numColumns"] = str(columns)
        section["numRows"] = str(max(rows, (size + columns - 1) // columns))
        section[r"screens\size"] = str(size)
        for name in names:
            computer_section = f"computer_{name}"
            if not parser.has_section(computer_section):
                parser.add_section(computer_section)
            parser[computer_section]["name"] = name
        with path.open("w", encoding="utf-8") as stream:
            parser.write(stream)
        return path

    def open_layout_editor(self, computer_names: Iterable[str]) -> bool:
        """Open Deskflow's native GUI after registering Mixput's screen identities."""
        settings_path = self._ensure_layout_screens(computer_names)
        candidates = []
        native_core = self.find_binary()
        if native_core:
            candidates.extend([
                Path(native_core).with_name("deskflow.exe"),
                Path(native_core).with_name("deskflow"),
            ])
        located = shutil.which("deskflow")
        if located:
            candidates.append(Path(located))
        if os.name == "nt":
            candidates.extend([
                Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Deskflow" / "deskflow.exe",
                Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Deskflow" / "deskflow.exe",
            ])
        elif platform.system() == "Darwin":
            candidates.append(Path("/Applications/Deskflow.app/Contents/MacOS/deskflow"))

        gui = next((candidate for candidate in candidates if candidate.is_file()), None)
        if gui is not None:
            command = [str(gui)]
        else:
            # A native deskflow-core may be installed without the GUI. In that
            # case still try the Flatpak GUI instead of failing prematurely.
            flatpak = self._flatpak_launcher()
            if not flatpak:
                raise DeskflowError(
                    "Deskflow's graphical application was not found. "
                    "Install the Deskflow desktop app or its Flatpak."
                )
            command = [flatpak, "run", FLATPAK_APP_ID]

        if command[0].endswith("flatpak"):
            command = [
                command[0], "run", "--command=deskflow", FLATPAK_APP_ID
            ]

        log_path = self.profile_dir / "deskflow-gui.log"
        try:
            with log_path.open("a", encoding="utf-8") as log_stream:
                process = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=log_stream,
                    stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    start_new_session=(os.name != "nt"),
                )
            time.sleep(0.25)
            return_code = process.poll()
            if return_code not in (None, 0):
                detail = ""
                try:
                    detail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
                except OSError:
                    pass
                raise DeskflowError(
                    "Deskflow's graphical application exited immediately "
                    f"(code {return_code}). See {log_path}. {detail}".strip()
                )
        except OSError as error:
            raise DeskflowError(
                f"Could not launch Deskflow's layout editor: {error}"
            ) from error
        self.logger(
            f"Deskflow GUI launch requested: {' '.join(command)}. "
            f"Launcher output: {log_path}"
        )
        return True

    @staticmethod
    def _binary_candidates() -> list[Path]:
        if os.name == "nt":
            roots = (
                Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Deskflow",
                Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Deskflow",
                Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs" / "Deskflow",
            )
            return [root / "deskflow-core.exe" for root in roots]
        if platform.system() == "Darwin":
            return [Path("/Applications/Deskflow.app/Contents/MacOS/deskflow-core")]
        return [Path("/usr/bin/deskflow-core"), Path("/usr/local/bin/deskflow-core")]

    @classmethod
    def find_binary(cls) -> str | None:
        located = shutil.which("deskflow-core")
        if located:
            return located
        return next((str(path) for path in cls._binary_candidates() if path.is_file()), None)

    def availability(self) -> tuple[bool, str]:
        binary = self.find_binary()
        command_prefix = [binary] if binary else None
        if not command_prefix:
            flatpak = self._flatpak_launcher()
            if flatpak:
                command_prefix = [
                    flatpak, "run", f"--filesystem={_safe_path(self.profile_dir)}:rw",
                    "--command=deskflow-core", FLATPAK_APP_ID,
                ]
        if not command_prefix:
            return False, (
                "Deskflow 1.27.0 or newer was not found. Install deskflow-core "
                "or the org.deskflow.deskflow Flatpak."
            )
        try:
            result = subprocess.run(
                [*command_prefix, "--version"],
                capture_output=True, text=True, timeout=8, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return False, f"Could not run deskflow-core: {error}"
        output = (result.stdout or "") + "\n" + (result.stderr or "")
        match = re.search(r"(\d+)\.(\d+)\.(\d+)", output)
        if result.returncode != 0 or not match:
            return False, "Could not determine the installed Deskflow version."
        version = tuple(int(part) for part in match.groups())
        if version < MIN_DESKFLOW_VERSION:
            return False, "Mixput requires Deskflow 1.27.0 or newer."
        self._command_prefix = command_prefix
        self._binary = command_prefix[0]
        return True, f"Deskflow {'.'.join(map(str, version))} is ready"

    def ensure_certificate(self) -> str:
        """Create a Deskflow-compatible PEM identity and return its SHA-256 fingerprint."""
        tls_dir = self.profile_dir / "tls"
        tls_dir.mkdir(parents=True, exist_ok=True)
        certificate_path = tls_dir / "deskflow.pem"
        if not certificate_path.is_file():
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            subject = x509.Name([
                x509.NameAttribute(NameOID.COMMON_NAME, "Mixput-Deskflow"),
            ])
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            certificate = (
                x509.CertificateBuilder()
                .subject_name(subject)
                .issuer_name(subject)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5))
                .not_valid_after(now + timedelta(days=3650))
                .sign(key, hashes.SHA256())
            )
            private_pem = key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.TraditionalOpenSSL,
                encryption_algorithm=serialization.NoEncryption(),
            )
            certificate_path.write_bytes(
                private_pem + certificate.public_bytes(serialization.Encoding.PEM)
            )
            try:
                certificate_path.chmod(0o600)
            except OSError:
                pass
        try:
            certificate = x509.load_pem_x509_certificate(certificate_path.read_bytes())
        except (OSError, ValueError) as error:
            raise DeskflowError("Could not read Mixput's Deskflow TLS certificate.") from error
        return "v2:sha256:" + certificate.fingerprint(hashes.SHA256()).hex()

    def trust_fingerprint(self, fingerprint: str, peer_role: str) -> None:
        """Persist a peer fingerprint only after Mixput's authenticated pairing succeeds."""
        raw = str(fingerprint).strip().lower()
        if not re.fullmatch(r"v2:sha256:[0-9a-f]{64}", raw):
            raise ValueError("Invalid Deskflow SHA-256 fingerprint.")
        if peer_role not in ("server", "client"):
            raise ValueError("Peer role must be server or client.")
        path = self.profile_dir / "tls" / (
            "trusted-servers" if peer_role == "server" else "trusted-clients"
        )
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            existing = {
                line.strip().lower()
                for line in path.read_text(encoding="ascii").splitlines()
            } if path.is_file() else set()
            if raw not in existing:
                with path.open("a", encoding="ascii") as stream:
                    stream.write(raw + "\n")
            try:
                path.chmod(0o600)
            except OSError:
                pass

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
            self._ensure_layout_screens(names)
            config_path.write_text(
                build_server_config(names, self._read_screen_layout()), encoding="utf-8"
            )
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
