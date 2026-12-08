import tempfile
import threading
import unittest
from pathlib import Path

from app.components.core.networking.network_client import NetworkClient
from app.components.core.networking.network_server import NetworkServer
from app.components.core.networking.device_discovery import DeviceDiscovery
from app.components.core.pairing.pairing_store import PairingStore


class FakePairings:
    device_id = "a" * 32


class FakeInputBackend:
    def __init__(self):
        self.released = 0
        self.events = []
        self.capture_enabled = False
        self.exclusive = False
        self.relative = False
        self.edge_warps = []
        self.stopped = False

    def release_all(self):
        self.released += 1

    def set_capture_enabled(self, enabled):
        self.capture_enabled = bool(enabled)

    def set_exclusive_capture(self, enabled):
        self.exclusive = bool(enabled)
        return True

    def set_relative_mode(self, enabled):
        self.relative = bool(enabled)

    def warp_to_edge(self, side):
        self.edge_warps.append(side)
        return True

    def stop_capture(self):
        self.stopped = True

    def apply_event(self, event):
        self.events.append(event)
        return True


class FakeChannel:
    def __init__(self):
        self.messages = []

    def send(self, message):
        self.messages.append(message)
        return True


class FakeThread:
    def is_alive(self):
        return True


class NetworkLifecycleTests(unittest.TestCase):

    def test_device_identity_is_persisted_and_shared_by_components(self):
        with tempfile.TemporaryDirectory() as directory:
            pairing_path = Path(directory) / "pairing.json"
            pairings = PairingStore(path=pairing_path)
            reloaded_pairings = PairingStore(path=pairing_path)
            discovery = DeviceDiscovery()
            server = NetworkServer(pairing_store=pairings)
            client = NetworkClient(pairing_store=pairings)

            self.assertEqual(pairings.device_id, reloaded_pairings.device_id)
            self.assertEqual(server.pairings.device_id, pairings.device_id)
            self.assertEqual(client.pairings.device_id, pairings.device_id)
            self.assertRegex(discovery.device_id, r"^[0-9a-f]{32}$")
            self.assertNotEqual(discovery.device_id, pairings.device_id)
            self.assertTrue(pairing_path.is_file())

    def test_deskflow_fingerprint_is_sent_only_through_peer_channel(self):
        server = NetworkServer.__new__(NetworkServer)
        server._lock = threading.RLock()
        channel = FakeChannel()
        server._peers = {"peer-a": {"channel": channel}}
        fingerprint = "v2:sha256:" + ("01" * 32)

        server.set_deskflow_fingerprint(fingerprint)

        self.assertEqual(channel.messages[-1], {
            "version": 4,
            "kind": "deskflow_metadata",
            "tls_fingerprint": fingerprint,
        })

    def test_deskflow_fingerprint_rejects_invalid_values(self):
        server = NetworkServer.__new__(NetworkServer)
        server._lock = threading.RLock()
        server._peers = {}
        with self.assertRaises(ValueError):
            server.set_deskflow_fingerprint("invalid")

    def test_client_local_mode_is_sent_to_host(self):
        backend = FakeInputBackend()
        client = NetworkClient(input_backend=backend, pairing_store=FakePairings())
        channel = FakeChannel()
        client._channel = channel
        client._ownership_epoch = 12

        self.assertTrue(client.set_local_mode(True))
        self.assertEqual(backend.released, 1)
        self.assertEqual(
            channel.messages[-1],
            {
                "version": 4,
                "kind": "local_mode",
                "enabled": True,
                "ownership_epoch": 12,
            },
        )

        self.assertTrue(client.set_local_mode(False))
        self.assertFalse(channel.messages[-1]["enabled"])

    def test_client_forwards_local_input_to_active_screen(self):
        client = NetworkClient(pairing_store=FakePairings())
        channel = FakeChannel()
        client._channel = channel
        client._control_owner = "remote-device"
        client._ownership_epoch = 7

        self.assertTrue(client._send_input({"type": "key_down", "key": "a"}))
        packet = channel.messages[-1]
        self.assertEqual(packet["kind"], "input")
        self.assertEqual(packet["target_id"], "remote-device")
        self.assertEqual(packet["ownership_epoch"], 7)
        self.assertEqual(packet["sequence"], 1)
        self.assertEqual(packet["event"]["key"], "a")

    def test_parked_source_cursor_cannot_trigger_edge_handoff(self):
        from app.components.core.input.input_backend import InputBackend

        backend = InputBackend()
        backend.configure_edge_switch(("left", "right"), (100, 80))
        self.assertEqual(backend._edge_for_position((99, 40)), "right")

        parked = InputBackend()
        parked.configure_edge_switch(("left", "right"), (100, 80))
        parked.set_relative_mode(True)
        self.assertIsNone(parked._edge_for_position((99, 40)))
        self.assertIsNone(parked._edge_for_position((0, 40)))

    def test_client_keeps_edge_detection_without_suppressing_active_local_input(self):
        backend = FakeInputBackend()
        client = NetworkClient(input_backend=backend, pairing_store=FakePairings())
        own_id = client._device_id
        devices = [
            {"id": "host", "index": 0},
            {"id": own_id, "index": 1},
        ]
        self.assertTrue(client._apply_session_state({
            "devices": devices, "owner": own_id, "ownership_epoch": 1,
        }))
        self.assertTrue(backend.capture_enabled)
        self.assertFalse(backend.exclusive)

        self.assertTrue(client._apply_session_state({
            "devices": devices, "owner": "host", "ownership_epoch": 2,
        }))
        self.assertTrue(backend.capture_enabled)
        self.assertTrue(backend.exclusive)
        self.assertTrue(backend.relative)

    def test_active_peer_disconnect_restores_host_pointer_and_advances_epoch(self):
        from app.components.core.input.input_ownership import InputOwnership

        backend = FakeInputBackend()
        server = NetworkServer.__new__(NetworkServer)
        server._lock = threading.RLock()
        server._ownership = InputOwnership("peer-a")
        server._local_mode = False
        server._host_name = "Host"
        server.pairings = FakePairings()
        server._capture = backend
        server.on_devices = lambda _devices: None
        server.on_log = lambda _message: None
        departing = FakeChannel()
        remaining = FakeChannel()
        server._peers = {
            "peer-a": {"id": "peer-a", "name": "A", "index": 1, "channel": departing},
            "peer-b": {"id": "peer-b", "name": "B", "index": 2, "channel": remaining},
        }

        self.assertTrue(server._remove_peer("peer-a", departing))

        self.assertEqual(server._control_owner, "host")
        self.assertEqual(server._ownership_epoch, 1)
        self.assertEqual(backend.edge_warps, ["right"])
        self.assertFalse(backend.relative)
        self.assertFalse(backend.exclusive)
        state = remaining.messages[-1]
        self.assertEqual(state["kind"], "session_state")
        self.assertEqual(state["owner"], "host")
        self.assertEqual(state["ownership_epoch"], 1)

    def test_server_routes_peer_input_to_host(self):
        from app.components.core.input.input_ownership import InputOwnership

        backend = FakeInputBackend()
        server = NetworkServer.__new__(NetworkServer)
        server._lock = threading.RLock()
        server._ownership = InputOwnership("host")
        source = {"id": "peer-a", "local_mode": False, "input_sequence": 0}
        server._peers = {"peer-a": source}
        server._capture = backend

        accepted = server._route_peer_input(source, {
            "target_id": "host", "ownership_epoch": 0, "sequence": 1,
            "event": {"type": "key_down", "key": "a"},
        })
        self.assertTrue(accepted)
        self.assertEqual(backend.events, [{"type": "key_down", "key": "a"}])

    def test_server_routes_peer_input_to_another_peer(self):
        from app.components.core.input.input_ownership import InputOwnership

        server = NetworkServer.__new__(NetworkServer)
        server._lock = threading.RLock()
        server._ownership = InputOwnership("peer-b")
        source = {"id": "peer-a", "local_mode": False, "input_sequence": 0}
        target_channel = FakeChannel()
        target = {"id": "peer-b", "local_mode": False, "channel": target_channel}
        server._peers = {"peer-a": source, "peer-b": target}
        server._capture = None

        accepted = server._route_peer_input(source, {
            "target_id": "peer-b", "ownership_epoch": 0, "sequence": 1,
            "event": {"type": "mouse_move", "dx": 4, "dy": -2},
        })
        self.assertTrue(accepted)
        self.assertEqual(target_channel.messages[-1]["source_id"], "peer-a")
        self.assertEqual(target_channel.messages[-1]["target_id"], "peer-b")

    def test_linux_edge_callback_does_not_require_exclusive_capture(self):
        from app.components.core.input.input_backend import InputBackend

        backend = InputBackend()
        detected = []
        backend.on_edge = detected.append
        backend._capture_enabled = True
        backend._exclusive_enabled = False
        backend._relative_mode = False

        backend._on_x11_edge("right")
        self.assertEqual(detected, ["right"])

    def test_windows_filter_allows_injected_cursor_recenter_events(self):
        from types import SimpleNamespace
        from app.components.core.input.input_backend import InputBackend

        class Listener:
            def __init__(self):
                self.suppressed = 0

            def suppress_event(self):
                self.suppressed += 1

        backend = InputBackend()
        backend._capture_enabled = True
        backend._exclusive_enabled = True
        listener = Listener()

        # LLMHF_INJECTED is bit 0x01. Our cursor warp must reach Windows.
        self.assertTrue(backend._windows_event_filter(listener, SimpleNamespace(flags=0x01), 0x03))
        self.assertEqual(listener.suppressed, 0)

        # A real physical movement is still captured while another desktop owns input.
        self.assertTrue(backend._windows_event_filter(listener, SimpleNamespace(flags=0), 0x03))
        self.assertEqual(listener.suppressed, 1)

    def test_windows_filter_does_not_suppress_when_capture_is_inactive(self):
        from types import SimpleNamespace
        from app.components.core.input.input_backend import InputBackend

        class Listener:
            suppressed = 0

            def suppress_event(self):
                self.suppressed += 1

        backend = InputBackend()
        listener = Listener()
        self.assertTrue(backend._windows_event_filter(listener, SimpleNamespace(flags=0), 0x03))
        self.assertEqual(listener.suppressed, 0)

    def test_edge_detection_rearms_after_leaving_an_unavailable_edge(self):
        from app.components.core.input.input_backend import InputBackend

        backend = InputBackend()
        backend.configure_edge_switch(("left", "right"), (100, 80))
        self.assertEqual(backend._edge_for_position((99, 40)), "right")
        # Remaining at the same edge is latched; moving away rearms detection.
        self.assertIsNone(backend._edge_for_position((99, 41)))
        self.assertIsNone(backend._edge_for_position((50, 40)))
        self.assertEqual(backend._edge_for_position((0, 40)), "left")

    def test_client_two_device_handoff_works_from_either_edge(self):
        client = NetworkClient(pairing_store=FakePairings())
        channel = FakeChannel()
        client._channel = channel
        client._control_owner = client._device_id
        client._ownership_epoch = 9
        client._index = 1
        client._devices = [
            {"id": "host", "index": 0},
            {"id": client._device_id, "index": 1},
        ]

        self.assertTrue(client._on_local_edge("left"))
        self.assertEqual(channel.messages[-1]["kind"], "control_switch")
        self.assertEqual(channel.messages[-1]["side"], "left")
        self.assertTrue(client._on_local_edge("right"))
        self.assertEqual(channel.messages[-1]["side"], "right")

    def test_server_two_device_handoff_works_from_either_edge(self):
        from app.components.core.input.input_ownership import InputOwnership

        server = NetworkServer.__new__(NetworkServer)
        server._lock = threading.RLock()
        server._ownership = InputOwnership("host")
        server._local_mode = False
        peer_channel = FakeChannel()
        server._peers = {
            "peer-a": {
                "id": "peer-a", "name": "Peer", "index": 1,
                "channel": peer_channel, "local_mode": False,
            }
        }
        server._capture = None
        server.on_devices = lambda _devices: None
        server.on_log = lambda _message: None
        server._host_name = "Host"
        server.pairings = FakePairings()

        # The ownership implementation is exercised with a fake successful
        # transfer to avoid requiring a real OS input backend.
        server._set_owner = lambda device_id, enter_edge=None: (
            device_id == "peer-a" and enter_edge in ("left", "right")
        )
        self.assertTrue(server._on_local_edge("left"))
        self.assertTrue(server._on_local_edge("right"))

    def test_client_refuses_overlapping_reconnect_threads(self):
        client = NetworkClient(pairing_store=FakePairings())
        client._thread = FakeThread()
        self.assertFalse(client.connect("127.0.0.1", 8080))

    def test_server_refuses_restart_while_previous_thread_is_alive(self):
        server = NetworkServer.__new__(NetworkServer)
        server._lock = threading.RLock()
        server.running = False
        server._thread = FakeThread()
        self.assertFalse(server.start("127.0.0.1", 0))


    def test_host_local_mode_releases_remote_held_input(self):
        class FakeCapture:
            def release_all(self):
                pass

            def set_exclusive_capture(self, _enabled):
                return True

            def set_relative_mode(self, _enabled):
                return None

            def park_cursor(self):
                return True

        from app.components.core.input.input_ownership import InputOwnership

        server = NetworkServer.__new__(NetworkServer)
        server._lock = threading.RLock()
        server._ownership = InputOwnership("peer-device")
        server._local_mode = False
        server._peers = {"peer-device": {"channel": FakeChannel()}}
        server._capture = FakeCapture()
        server.on_log = lambda _message: None

        self.assertTrue(server.set_local_mode(True))
        self.assertEqual(
            server._peers["peer-device"]["channel"].messages[-1],
            {"version": 4, "kind": "release_inputs"},
        )


    def test_linux_has_x11_input_dependency(self):
        import sys
        if sys.platform.startswith("linux"):
            import Xlib  # noqa: F401


if __name__ == "__main__":
    unittest.main()
