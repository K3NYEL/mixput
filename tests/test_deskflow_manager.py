import unittest
from unittest.mock import patch, MagicMock
from app.infrastructure.input_engines.deskflow.manager import DeskflowManager, DeskflowError

class DeskflowManagerTests(unittest.TestCase):
    @patch.object(DeskflowManager, "_find_native", return_value="/usr/bin/deskflow")
    def test_native_gui_resolution(self, _native):
        manager = DeskflowManager()
        self.assertTrue(manager.availability()[0])
        self.assertEqual(manager._command, ["/usr/bin/deskflow"])

    @patch.object(DeskflowManager, "_find_native", return_value=None)
    @patch.object(DeskflowManager, "_find_flatpak", return_value="/usr/bin/flatpak")
    def test_flatpak_gui_resolution(self, _flatpak, _native):
        manager = DeskflowManager()
        self.assertTrue(manager.availability()[0])
        self.assertEqual(manager._command, ["/usr/bin/flatpak", "run", "org.deskflow.deskflow"])

    @patch.object(DeskflowManager, "_find_native", return_value=None)
    @patch.object(DeskflowManager, "_find_flatpak", return_value=None)
    def test_missing_deskflow(self, _flatpak, _native):
        available, reason = DeskflowManager().availability()
        self.assertFalse(available)
        self.assertIn("not found", reason)

    @patch("app.infrastructure.input_engines.deskflow.manager.subprocess.Popen")
    @patch.object(DeskflowManager, "availability", return_value=(True, "ready"))
    def test_stop_only_terminates_owned_process(self, _availability, popen):
        process = MagicMock()
        process.poll.return_value = None
        popen.return_value = process
        manager = DeskflowManager()
        manager.launch()
        process.terminate.assert_not_called()
        manager.stop()
        process.terminate.assert_called_once_with()
        process.wait.assert_called_once_with(timeout=4)

    @patch.object(DeskflowManager, "availability", return_value=(False, "missing"))
    def test_launch_requires_installed_deskflow(self, _availability):
        with self.assertRaises(DeskflowError):
            DeskflowManager().launch()

if __name__ == "__main__":
    unittest.main()
