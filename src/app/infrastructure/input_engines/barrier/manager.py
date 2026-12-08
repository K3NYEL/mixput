"""Lifecycle manager for the external Barrier KVM engine.

Barrier is intentionally detected as a system dependency instead of being bundled
inside Mixput. This keeps the GPL-2.0 engine separate from the Mixput application.
"""
from __future__ import annotations

import hashlib
import os
import platform
import psutil
import re
import shutil
import socket
import subprocess
import threading
from pathlib import Path
from typing import Iterable


BARRIER_PORT = 24800
_MAX_SCREENS = 4
_SCREEN_NAME = re.compile(r"[^a-zA-Z0-9_.-]+")


class BarrierError(RuntimeError):
    """Raised when Barrier cannot be located, configured, or started."""


def _config_directory() -> Path:
    if os.name == "nt":
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif platform.system() == "Darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = root / "Mixput" / "barrier"
    path.mkdir(parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:
        pass
    return path


def normalize_screen_name(value: str) -> str:
    """Return a stable Barrier-compatible screen identifier."""
    name = _SCREEN_NAME.sub("_", str(value).strip()).strip("._-").lower()
    if not name:
        raise ValueError("A device needs a non-empty screen name.")
    return name[:64]


def screen_name_for_token(token: str) -> str:
    """Derive a non-discoverable Barrier screen name from a paired session secret."""
    if not isinstance(token, str) or len(token) < 32:
        raise ValueError("A valid paired-device secret is required.")
    try:
        encoded = token.encode("ascii")
    except UnicodeEncodeError as error:
        raise ValueError("The paired-device secret must be ASCII.") from error
    return "m_" + hashlib.sha256(encoded).hexdigest()[:24]


def build_server_config(screen_names: Iterable[str]) -> str:
    """Build a horizontal left-to-right Barrier layout for at most four screens."""
    names = [normalize_screen_name(name) for name in screen_names]
    if not names:
        raise ValueError("At least one screen is required.")
    if len(names) > _MAX_SCREENS:
        raise ValueError("Barrier supports at most four computers in this Mixput session.")
    if len(set(names)) != len(names):
        raise ValueError("Each connected computer must have a unique screen name.")

    lines = ["section: screens"]
    lines.extend(f"    {name}:" for name in names)
    lines.extend(["end", "", "section: links"])
    for index, name in enumerate(names):
        lines.append(f"    {name}:")
        if index > 0:
            lines.append(f"        left = {names[index - 1]}")
        if index < len(names) - 1:
            lines.append(f"        right = {names[index + 1]}")
    lines.extend(["end", "", "section: options", "    heartbeat = 5000",
                  "    switchCorners = none", "    clipboardSharing = false", "end", ""])
    return "\n".join(lines)


class BarrierManager:
    """Start and stop Barrier's server/client processes for a Mixput session."""

    def __init__(self, profile_dir: str | Path | None = None, logger=None):
        self.profile_dir = Path(profile_dir) if profile_dir else _config_directory()
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.logger = logger or (lambda _message: None)
        self._lock = threading.RLock()
        self._server: subprocess.Popen | None = None
        self._client: subprocess.Popen | None = None
        self._log_streams = {"server": None, "client": None}

    @staticmethod
    def _binary_candidates(name: str) -> list[Path]:
        candidates = []
        if os.name == "nt":
            for root in (
                Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Barrier",
                Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Barrier",
                Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs" / "Barrier",
            ):
                candidates.append(root / f"{name}.exe")
        elif platform.system() == "Darwin":
            candidates.append(Path("/Applications/Barrier.app/Contents/MacOS") / name)
        else:
            candidates.extend((Path("/usr/bin") / name, Path("/usr/local/bin") / name))
        return candidates

    @classmethod
    def find_binary(cls, name: str) -> str | None:
        located = shutil.which(name)
        if located:
            return located
        for candidate in cls._binary_candidates(name):
            if candidate.is_file():
                return str(candidate)
        return None

    def availability(self) -> tuple[bool, str]:
        missing = [name for name in ("barriers", "barrierc") if not self.find_binary(name)]
        if missing:
            return False, (
                "Barrier is not installed or its command-line tools are not in PATH. "
                "Install Barrier on every computer, then restart Mixput. Missing: "
                + ", ".join(missing)
            )
        return True, "Barrier is ready"

    def _openssl(self) -> str:
        binary = shutil.which("openssl")
        if binary:
            return binary
        if os.name == "nt":
            for root in (
                Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Barrier",
                Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Barrier",
            ):
                candidate = root / "openssl.exe"
                if candidate.is_file():
                    return str(candidate)
        raise BarrierError(
            "OpenSSL is required to create Barrier's encrypted session certificate."
        )

    def ensure_server_certificate(self) -> str:
        """Create a local TLS certificate and return its SHA-1 fingerprint."""
        ssl_dir = self.profile_dir / "SSL"
        fingerprint_dir = ssl_dir / "Fingerprints"
        ssl_dir.mkdir(parents=True, exist_ok=True)
        fingerprint_dir.mkdir(parents=True, exist_ok=True)
        certificate = ssl_dir / "Barrier.pem"
        if not certificate.is_file():
            command = [
                self._openssl(), "req", "-x509", "-nodes", "-days", "3650",
                "-subj", "/CN=Mixput-Barrier", "-newkey", "rsa:2048",
                "-keyout", str(certificate), "-out", str(certificate),
            ]
            result = subprocess.run(command, capture_output=True, text=True, timeout=45, check=False)
            if result.returncode:
                raise BarrierError("Could not create Barrier's TLS certificate: " + (result.stderr or "").strip())
            try:
                certificate.chmod(0o600)
            except OSError:
                pass

        sha1_result = subprocess.run(
            [self._openssl(), "x509", "-fingerprint", "-sha1", "-noout", "-in", str(certificate)],
            capture_output=True, text=True, timeout=15, check=False,
        )
        if sha1_result.returncode:
            raise BarrierError("Could not read the Barrier TLS certificate SHA-1 fingerprint.")
        sha1_match = re.search(r"=([0-9A-Fa-f:]{20,})", sha1_result.stdout)
        if not sha1_match:
            raise BarrierError("OpenSSL returned an invalid Barrier SHA-1 fingerprint.")

        sha256_result = subprocess.run(
            [self._openssl(), "x509", "-fingerprint", "-sha256", "-noout", "-in", str(certificate)],
            capture_output=True, text=True, timeout=15, check=False,
        )
        if sha256_result.returncode:
            raise BarrierError("Could not read the Barrier TLS certificate SHA-256 fingerprint.")
        sha256_match = re.search(r"=([0-9A-Fa-f:]{20,})", sha256_result.stdout)
        if not sha256_match:
            raise BarrierError("OpenSSL returned an invalid Barrier SHA-256 fingerprint.")

        (fingerprint_dir / "Local.txt").write_text(
            sha1_match.group(1).upper() + "\n", encoding="ascii"
        )
        return "v2:sha256:" + sha256_match.group(1).upper()

    def trust_server_fingerprint(self, fingerprint: str) -> None:
        """Trust a fingerprint only after the UI has obtained explicit user approval."""
        raw = str(fingerprint).strip()
        match = re.fullmatch(
            r"v2:sha256:((?:[0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2})", raw,
            re.IGNORECASE,
        )
        if not match:
            raise ValueError("Invalid Barrier SHA-256 certificate fingerprint.")
        normalized = "v2:sha256:" + match.group(1).upper()
        path = self.profile_dir / "SSL" / "Fingerprints" / "TrustedServers.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = set()
        if path.is_file():
            existing = {line.strip().lower() for line in path.read_text(encoding="ascii").splitlines() if line.strip()}
        if normalized.lower() not in existing:
            with path.open("a", encoding="ascii") as stream:
                stream.write(normalized + "\n")
        try:
            path.chmod(0o600)
        except OSError:
            pass

    def _log_file(self, role: str):
        path = self.profile_dir / f"{role}.log"
        previous = self._log_streams.get(role)
        if previous:
            try:
                previous.close()
            except OSError:
                pass
        stream = path.open("a", encoding="utf-8")
        self._log_streams[role] = stream
        return stream

    @staticmethod
    def _assert_port_available(host: str = "0.0.0.0", port: int = BARRIER_PORT) -> None:
        """Fail early rather than spawning a server that cannot bind its port."""
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind((host, int(port)))
        except OSError as error:
            raise BarrierError(
                f"Barrier TCP port {port} is already in use. "
                "Mixput will not launch a duplicate Barrier server."
            ) from error
        finally:
            probe.close()

    def _stop_orphaned_profile_servers(self) -> None:
        """Stop only Barrier servers launched with this exact Mixput profile."""
        expected_profile = os.path.normcase(os.path.abspath(str(self.profile_dir)))
        for process in psutil.process_iter(["name", "cmdline"]):
            try:
                process_name = Path(process.info.get("name") or "").stem.lower()
                if process_name != "barriers":
                    continue
                command = process.info.get("cmdline") or []
                profile_argument = None
                for index, argument in enumerate(command):
                    if argument == "--profile-dir" and index + 1 < len(command):
                        profile_argument = command[index + 1]
                        break
                    if argument.startswith("--profile-dir="):
                        profile_argument = argument.split("=", 1)[1]
                        break
                if not profile_argument:
                    continue
                actual_profile = os.path.normcase(os.path.abspath(profile_argument))
                if actual_profile != expected_profile:
                    continue

                # Do not interrupt a Barrier server owned by another live
                # Mixput process; only reap processes whose launcher has exited.
                parent = process.parent()
                if parent and Path(parent.name()).stem.lower() in {
                    "python", "pythonw", "python3", "mixput",
                }:
                    continue

                process.terminate()
                try:
                    process.wait(timeout=3)
                except psutil.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
                self.logger(
                    f"Stopped an orphaned Barrier server for profile {self.profile_dir}."
                )
            except (psutil.NoSuchProcess, psutil.ZombieProcess):
                continue
            except psutil.AccessDenied as error:
                raise BarrierError(
                    "Mixput found an old Barrier server for this profile but cannot stop it. "
                    "Close that Mixput/Barrier session and try again."
                ) from error

    def start_server(self, screen_names: Iterable[str], local_screen: str | None = None) -> str:
        available, reason = self.availability()
        if not available:
            raise BarrierError(reason)
        names = [normalize_screen_name(name) for name in screen_names]
        if not names and not local_screen:
            raise ValueError("At least one screen is required.")
        local = normalize_screen_name(local_screen or names[0])
        if local not in names:
            names.insert(0, local)
        if len(names) > _MAX_SCREENS:
            raise ValueError("A Mixput session can contain at most four computers.")

        fingerprint = self.ensure_server_certificate()
        config = self.profile_dir / "barrier.conf"
        config.write_text(build_server_config(names), encoding="utf-8")
        try:
            config.chmod(0o600)
        except OSError:
            pass

        with self._lock:
            self.stop_server()
            self._stop_orphaned_profile_servers()
            self._assert_port_available()
            command = [
                self.find_binary("barriers"), "--no-daemon", "--restart", "--enable-crypto",
                "--profile-dir", str(self.profile_dir), "--config", str(config),
                "--name", local, "--debug", "INFO",
            ]
            self._server = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=self._log_file("server"),
                stderr=subprocess.STDOUT, cwd=str(self.profile_dir),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if self._server.poll() is not None:
                raise BarrierError("Barrier server exited during startup. Check server.log.")
        self.logger("Barrier server started.")
        return fingerprint

    def start_client(self, server_address: str, local_screen: str, fingerprint: str) -> None:
        available, reason = self.availability()
        if not available:
            raise BarrierError(reason)
        address = str(server_address).strip()
        if not address or any(char.isspace() for char in address) or address.startswith("-"):
            raise ValueError("Invalid Barrier server address.")
        local = normalize_screen_name(local_screen)
        self.trust_server_fingerprint(fingerprint)

        with self._lock:
            self.stop_client()
            command = [
                self.find_binary("barrierc"), "--no-daemon", "--restart", "--enable-crypto",
                "--profile-dir", str(self.profile_dir), "--name", local,
                "--debug", "INFO", address,
            ]
            self._client = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=self._log_file("client"),
                stderr=subprocess.STDOUT, cwd=str(self.profile_dir),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if self._client.poll() is not None:
                raise BarrierError("Barrier client exited during startup. Check client.log.")
        self.logger(f"Barrier client connecting to {address}.")

    def stop_server(self) -> None:
        with self._lock:
            process, self._server = self._server, None
        self._stop_process(process)
        stream = self._log_streams.get("server")
        if stream:
            stream.close()
            self._log_streams["server"] = None

    def stop_client(self) -> None:
        with self._lock:
            process, self._client = self._client, None
        self._stop_process(process)
        stream = self._log_streams.get("client")
        if stream:
            stream.close()
            self._log_streams["client"] = None

    @staticmethod
    def _stop_process(process) -> None:
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)

    @property
    def server_running(self) -> bool:
        return self._server is not None and self._server.poll() is None

    @property
    def client_running(self) -> bool:
        return self._client is not None and self._client.poll() is None

    def shutdown(self) -> None:
        self.stop_client()
        self.stop_server()
        for role, stream in self._log_streams.items():
            if stream:
                try:
                    stream.close()
                except OSError:
                    pass
                self._log_streams[role] = None
