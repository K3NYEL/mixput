import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.infrastructure.input_engines.deskflow.manager import DeskflowManager, DeskflowError


class DeskflowLauncherTests(unittest.TestCase):
    def test_native_gui_is_detected(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "deskflow"
            executable.write_text("", encoding="utf-8")
            manager = DeskflowManager()
            with patch(
                "app.infrastructure.input_engines.deskflow.manager.shutil.which",
                side_effect=lambda name: str(executable) if name == "deskflow" else None,
            ):
                available, message = manager.availability()
            self.assertTrue(available)
            self.assertIn("installed", message)
            self.assertEqual(manager._launch_command, [str(executable)])

    def test_flatpak_gui_is_detected(self):
        from types import SimpleNamespace

        manager = DeskflowManager()
        with patch(
            "app.infrastructure.input_engines.deskflow.manager.shutil.which",
            side_effect=lambda name: "/usr/bin/flatpak" if name == "flatpak" else None,
        ), patch(
            "app.infrastructure.input_engines.deskflow.manager.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout="Deskflow", stderr=""),
        ):
            available, _message = manager.availability()
        self.assertTrue(available)
        self.assertEqual(
            manager._launch_command,
            ["/usr/bin/flatpak", "run", "org.deskflow.deskflow"],
        )

    def test_open_launches_gui_without_managing_process(self):
        manager = DeskflowManager()
        manager._launch_command = ["/usr/bin/deskflow"]
        with patch.object(manager, "availability", return_value=(True, "Deskflow is installed")), patch(
            "app.infrastructure.input_engines.deskflow.manager.subprocess.Popen"
        ) as popen:
            self.assertTrue(manager.open())
        popen.assert_called_once()
        self.assertEqual(popen.call_args.args[0], ["/usr/bin/deskflow"])
        self.assertIsNone(manager.shutdown())

    def test_open_reports_missing_deskflow(self):
        manager = DeskflowManager()
        with patch.object(manager, "availability", return_value=(False, "not installed")):
            with self.assertRaises(DeskflowError):
                manager.open()


if __name__ == "__main__":
    unittest.main()
