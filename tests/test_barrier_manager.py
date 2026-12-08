import tempfile
import unittest
from pathlib import Path

from app.infrastructure.input_engines.barrier.manager import (
    BarrierManager,
    build_server_config,
    normalize_screen_name,
    screen_name_for_token,
)


class BarrierManagerTests(unittest.TestCase):
    def test_screen_names_are_normalized(self):
        self.assertEqual(normalize_screen_name("Monte Laptop / Windows"), "monte_laptop_windows")

    def test_screen_name_is_derived_from_pairing_secret(self):
        token = "a" * 44
        self.assertEqual(screen_name_for_token(token), screen_name_for_token(token))
        self.assertNotEqual(screen_name_for_token(token), screen_name_for_token("b" * 44))
        self.assertTrue(screen_name_for_token(token).startswith("m_"))

    def test_server_config_creates_horizontal_links(self):
        config = build_server_config(["host", "linux", "workstation"])
        self.assertIn("right = linux", config)
        self.assertIn("left = host", config)
        self.assertIn("right = workstation", config)
        self.assertIn("left = linux", config)
        self.assertIn("clipboardSharing = false", config)

    def test_server_config_rejects_duplicate_screen_names(self):
        with self.assertRaises(ValueError):
            build_server_config(["same", "same"])

    def test_server_config_rejects_more_than_four_screens(self):
        with self.assertRaises(ValueError):
            build_server_config(["one", "two", "three", "four", "five"])

    def test_server_config_requires_a_screen(self):
        with self.assertRaises(ValueError):
            build_server_config([])

    def test_trusted_fingerprint_is_validated_and_persisted(self):
        fingerprint = "v2:sha256:" + ":".join(["01"] * 32)
        with tempfile.TemporaryDirectory() as directory:
            manager = BarrierManager(profile_dir=Path(directory))
            manager.trust_server_fingerprint(fingerprint)
            manager.trust_server_fingerprint(fingerprint)
            trusted = (
                Path(directory) / "SSL" / "Fingerprints" / "TrustedServers.txt"
            ).read_text(encoding="ascii").splitlines()
            self.assertEqual(trusted, [fingerprint])

    def test_trusted_fingerprint_rejects_invalid_input(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = BarrierManager(profile_dir=Path(directory))
            with self.assertRaises(ValueError):
                manager.trust_server_fingerprint("not-a-fingerprint")


    def test_server_start_detects_occupied_port(self):
        import socket

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            with self.assertRaisesRegex(Exception, "already in use"):
                BarrierManager._assert_port_available("127.0.0.1", listener.getsockname()[1])

    
    def test_legacy_manager_import_remains_compatible(self):
        from app.components.core.barrier_manager import BarrierManager as LegacyManager

        self.assertIs(LegacyManager, BarrierManager)


if __name__ == "__main__":
    unittest.main()
