import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from app.infrastructure.input_engines.deskflow.manager import (
    DeskflowManager,
    build_server_config,
    computer_name_for_token,
    normalize_computer_name,
)


class DeskflowManagerTests(unittest.TestCase):
    def test_computer_names_are_normalized(self):
        self.assertEqual(
            normalize_computer_name("Monte Laptop / Windows"),
            "monte_laptop_windows",
        )

    def test_computer_name_is_derived_from_pairing_secret(self):
        token = "a" * 44
        self.assertEqual(computer_name_for_token(token), computer_name_for_token(token))
        self.assertNotEqual(computer_name_for_token(token), computer_name_for_token("b" * 44))
        self.assertTrue(computer_name_for_token(token).startswith("m_"))

    def test_server_config_creates_horizontal_links(self):
        config = build_server_config(["host", "linux", "workstation"])
        self.assertIn("right = linux", config)
        self.assertIn("left = host", config)
        self.assertIn("right = workstation", config)
        self.assertIn("left = linux", config)
        self.assertNotIn("section: screens", config)

    def test_server_config_uses_deskflow_screen_grid_positions(self):
        config = build_server_config(
            ["host", "linux", "workstation"],
            {
                "host": (1, 1),
                "linux": (0, 1),
                "workstation": (1, 0),
            },
        )
        self.assertIn("left = linux", config)
        self.assertIn("right = host", config)
        self.assertIn("up = workstation", config)
        self.assertNotIn("right = workstation", config)

    def test_manager_registers_screen_names_in_native_deskflow_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = DeskflowManager(profile_dir=Path(directory))
            manager._ensure_layout_screens(["host", "client"])
            self.assertEqual(
                manager._read_screen_layout(),
                {"host": (0, 0), "client": (1, 0)},
            )

    def test_server_config_rejects_duplicate_computer_names(self):
        with self.assertRaises(ValueError):
            build_server_config(["same", "same"])

    def test_server_config_rejects_more_than_four_computers(self):
        with self.assertRaises(ValueError):
            build_server_config(["one", "two", "three", "four", "five"])

    def test_server_config_requires_a_computer(self):
        with self.assertRaises(ValueError):
            build_server_config([])

    def test_certificate_is_created_and_fingerprinted(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = DeskflowManager(profile_dir=Path(directory))
            fingerprint = manager.ensure_certificate()
            self.assertRegex(fingerprint, r"^v2:sha256:[0-9a-f]{64}$")
            self.assertTrue((Path(directory) / "tls" / "deskflow.pem").is_file())

    def test_trusted_server_and_client_fingerprints_are_persisted(self):
        fingerprint = "v2:sha256:" + ("ab" * 32)
        with tempfile.TemporaryDirectory() as directory:
            manager = DeskflowManager(profile_dir=Path(directory))
            manager.trust_fingerprint(fingerprint, "server")
            manager.trust_fingerprint(fingerprint, "server")
            manager.trust_client_fingerprint(fingerprint)
            tls = Path(directory) / "tls"
            self.assertEqual(
                (tls / "trusted-servers").read_text(encoding="ascii").splitlines(),
                [fingerprint],
            )
            self.assertEqual(
                (tls / "trusted-clients").read_text(encoding="ascii").splitlines(),
                [fingerprint],
            )

    def test_trust_rejects_invalid_fingerprints_and_roles(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = DeskflowManager(profile_dir=Path(directory))
            with self.assertRaises(ValueError):
                manager.trust_fingerprint("not-a-fingerprint", "server")
            with self.assertRaises(ValueError):
                manager.trust_fingerprint("v2:sha256:" + ("01" * 32), "unknown")

    def test_server_settings_reference_the_external_topology(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = DeskflowManager(profile_dir=Path(directory))
            settings = manager._write_settings("server", "host", ["host", "client"])
            text = settings.read_text(encoding="utf-8")
            topology = (Path(directory) / "server-links.conf").read_text(encoding="utf-8")
            self.assertIn("coreMode=2", text)
            self.assertIn("[server]", text)
            self.assertIn("enableClipboard=false", text)
            self.assertIn("enableSwitchDelay=true", text)
            self.assertIn("externalConfig=true", text)
            self.assertIn("[computer_client]", text)
            self.assertIn("name=client", text)
            self.assertIn("right = client", topology)
            self.assertIn("left = host", topology)

    @patch("app.infrastructure.input_engines.deskflow.manager.Path.is_file", return_value=False)
    @patch("app.infrastructure.input_engines.deskflow.manager.shutil.which", return_value=None)
    def test_flatpak_gui_uses_its_own_settings_directory(self, _which, _is_file):
        manager = DeskflowManager()
        manager.find_binary = lambda: "/usr/bin/deskflow-core"
        manager._flatpak_launcher = lambda: "/usr/bin/flatpak"

        settings = manager._deskflow_settings_path()

        self.assertEqual(
            settings,
            Path.home() / ".var" / "app" / "org.deskflow.deskflow"
            / "config" / "Deskflow" / "Deskflow.conf",
        )

    @patch("app.infrastructure.input_engines.deskflow.manager.subprocess.Popen")
    @patch("app.infrastructure.input_engines.deskflow.manager.Path.is_file", return_value=False)
    @patch("app.infrastructure.input_engines.deskflow.manager.shutil.which", return_value=None)
    def test_layout_editor_falls_back_to_flatpak_when_native_core_has_no_gui(
        self, _which, _is_file, popen
    ):
        with tempfile.TemporaryDirectory() as directory:
            manager = DeskflowManager(profile_dir=Path(directory))
            manager.find_binary = lambda: "/usr/bin/deskflow-core"
            manager._flatpak_launcher = lambda: "/usr/bin/flatpak"
            manager._ensure_layout_screens = lambda _names: Path(directory)

            popen.return_value.poll.return_value = None
            self.assertTrue(manager.open_layout_editor(["host", "client"]))

            command = popen.call_args.args[0]
            self.assertEqual(
                command,
                [
                    "/usr/bin/flatpak", "run", "--command=deskflow",
                    "org.deskflow.deskflow",
                ],
            )

    @patch(
        "app.infrastructure.input_engines.deskflow.manager.shutil.which",
        side_effect=[None, "/usr/bin/flatpak"],
    )
    @patch("app.infrastructure.input_engines.deskflow.manager.subprocess.run")
    def test_availability_detects_deskflow_flatpak(self, run, _which):
        from types import SimpleNamespace

        run.side_effect = [
            SimpleNamespace(returncode=0, stdout="Deskflow Flatpak info", stderr=""),
            SimpleNamespace(
                returncode=0,
                stdout="deskflow-core v1.27.0, protocol v1.8",
                stderr="",
            ),
        ]
        with tempfile.TemporaryDirectory() as directory:
            manager = DeskflowManager(profile_dir=Path(directory))
            available, message = manager.availability()

            self.assertTrue(available)
            self.assertIn("Deskflow 1.27.0", message)
            self.assertEqual(manager._command_prefix[:2], ["/usr/bin/flatpak", "run"])
            self.assertIn(
                f"--filesystem={Path(directory).resolve()}:rw",
                manager._command_prefix,
            )
            self.assertEqual(run.call_args_list[1].args[0][-1], "--version")

    def test_client_settings_use_the_selected_server(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = DeskflowManager(profile_dir=Path(directory))
            settings = manager._write_settings(
                "client", "private-client-name", remote_host="192.168.0.100"
            )
            text = settings.read_text(encoding="utf-8")
            self.assertIn("coreMode=1", text)
            self.assertIn("computerName=private-client-name", text)
            self.assertIn("[client]", text)
            self.assertIn("remoteHost=192.168.0.100", text)
            self.assertIn("checkPeerFingerprints=true", text)


if __name__ == "__main__":
    unittest.main()
