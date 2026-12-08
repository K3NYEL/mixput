import json
import unittest

from app.components.core.networking.device_discovery import (
    DESKFLOW_PORT,
    DeviceDiscovery,
    PROTOCOL_VERSION,
)


class DeviceDiscoveryTests(unittest.TestCase):
    def test_presence_packet_contains_no_session_or_authentication_data(self):
        discovery = DeviceDiscovery()
        packet = json.loads(discovery._packet())

        self.assertEqual(packet["app"], "mixput")
        self.assertEqual(packet["protocol"], PROTOCOL_VERSION)
        self.assertEqual(packet["type"], "presence")
        self.assertEqual(packet["deskflow_port"], DESKFLOW_PORT)
        self.assertEqual(set(packet), {
            "app", "protocol", "type", "device_id", "name", "deskflow_port"
        })
        self.assertNotIn("token", packet)
        self.assertNotIn("fingerprint", packet)
        self.assertNotIn("sharing", packet)

    def test_discovery_only_publishes_untrusted_presence_hints(self):
        discovery = DeviceDiscovery()
        received = []
        discovery.on_devices = received.append
        message = {
            "app": "mixput",
            "protocol": PROTOCOL_VERSION,
            "type": "presence",
            "device_id": "b" * 32,
            "name": "Linux laptop",
            "deskflow_port": DESKFLOW_PORT,
        }

        discovery._accept_packet(
            json.dumps(message).encode("utf-8"), "192.168.0.109"
        )
        discovery._publish()

        self.assertEqual(len(received), 1)
        self.assertEqual(received[0], [{
            "id": "b" * 32,
            "name": "Linux laptop",
            "ip": "192.168.0.109",
            "deskflow_port": DESKFLOW_PORT,
        }])


if __name__ == "__main__":
    unittest.main()
