import tempfile
import unittest
from pathlib import Path

from app.components.core.barrier_manager import (
    BarrierManager,
    build_server_config,
    normalize_screen_name,
)


class BarrierManagerTests(unittest.TestCase):
    def test_screen_names_are_normalized(self):
        self.assertEqual(normalize_screen_name("Monte Laptop / Windows"), "monte_laptop_windows")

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

    def test_trusted_fingerprint_is_validated_and_persisted(self):
        fingerprint = "01:23:45:67:89:AB:CD:EF:01:23:45:67:89:AB:CD:EF:01:23:45:67"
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


if __name__ == "__main__":
    unittest.main()
