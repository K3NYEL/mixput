# Mixput networking architecture

## Overview

Mixput delegates keyboard and mouse capture, screen-edge switching, and remote input delivery to Deskflow 1.27.0 or newer. Mixput retains local-network discovery, authenticated device pairing, explicit role selection, saved authorization, revocation, and group chat.

A user explicitly selects one role on the Sharing page:

- **Server:** Mixput starts its authenticated TCP pairing/session listener and Deskflow's server process. The server shares its local keyboard and mouse with up to three approved clients.
- **Client:** Mixput discovers available servers, connects to the selected server through the authenticated Mixput channel, and starts Deskflow's client process after receiving the server's TLS identity.

A computer cannot run both roles in the same Mixput session. A client advertises itself through discovery with sharing disabled, so it does not appear as a host for other clients.

A session contains at most four computers: one server and up to three clients.

## Services and ports

| Service | Port | Purpose |
| --- | ---: | --- |
| Mixput discovery | UDP 45821 | Announces device identity, name, and whether sharing is enabled |
| Mixput secure session | TCP 8080 | Pairing, authorization, and group chat |
| Deskflow | TCP 24800 | Keyboard and mouse transport |

The discovery packet contains no pairing credential, Deskflow computer name, or TLS fingerprint. Discovery is a locator only; it is not proof of identity.

Keep these services limited to a trusted private LAN. Do not expose them to the public internet. Wi-Fi client isolation, guest networks, or firewall policy can prevent devices from discovering or reaching each other.

## Pairing and Deskflow identity

1. The client selects a discovered server and connects over Mixput TCP.
2. The client confirms the selected server, and the server requests explicit approval for the joining device.
3. Pairing uses ephemeral X25519 keys and HKDF-SHA256 to derive a wrapping key.
4. The server transfers a generated session token inside an AES-256-GCM authenticated-encryption message.
5. Both computers store the session credential locally. The existing secure channel uses that credential for authenticated encrypted frames.
6. Each computer creates a local Deskflow TLS certificate and computes its SHA-256 fingerprint.
7. The client sends its fingerprint inside the authenticated Mixput hello message. The server stores it in Deskflow's trusted-client list only after Mixput pairing succeeds.
8. The server sends its fingerprint to the paired client through the authenticated Mixput channel. The client stores it in Deskflow's trusted-server list before starting Deskflow.
9. Each client computer name is derived from its shared pairing token. The server configuration includes only the local computer and authorized client names.

Deskflow fingerprints are not sent in UDP discovery packets. A discovered device cannot join the input-sharing session merely by copying a public device ID or hostname.

Revoking a device removes its stored Mixput credential and removes its private computer name from the generated Deskflow topology.

## Deskflow process lifecycle

Mixput locates the separately installed deskflow-core executable and requires version 1.27.0 or newer. It creates a per-user profile under the Mixput configuration directory, generates a local PEM certificate using the installed Python cryptography dependency, and writes Deskflow's settings and horizontal link configuration.

The server starts Deskflow with its current computer layout and the external configuration path. When authorized clients join or are revoked, Mixput updates the layout and restarts the Deskflow server process.

A client starts Deskflow with the selected server address, its private paired computer name, its own TLS certificate, and the server fingerprint already trusted. Deskflow uses TLS peer verification; Mixput does not disable fingerprint checks.

Deskflow is not bundled with Mixput. Every participating computer must have Deskflow 1.27.0 or newer installed. Mixput uses the same deskflow-core executable for both roles.

## Group chat and session coordination

Group chat remains on Mixput's authenticated encrypted session. Keyboard and mouse events are not captured or forwarded by Mixput's legacy input backend; Deskflow owns that part of the session.

The server manages pairing and group membership. If the server stops or disconnects, clients lose the session and must connect to another available server after it is started.

## Linux desktop requirements

Linux X11/Xorg is the primary Mixput integration target. Deskflow has platform-specific Wayland support, but that path is not covered by Mixput's current validation. Do not run Mixput with sudo and do not loosen permissions on raw input devices.

## Diagnostics

Mixput writes application diagnostics under the per-user state directory. Deskflow process output is written to the Mixput Deskflow profile as server.log and client.log.

If a process fails to start:
- Confirm Deskflow 1.27.0 or newer is installed on every participating computer.
- Confirm deskflow-core is discoverable by Mixput.
- Check the local Mixput log and the corresponding Deskflow process log.
- Confirm the firewall permits UDP 45821 and TCP 8080 and 24800 on the private LAN.
- If a peer fingerprint changes after reinstalling Deskflow or regenerating its certificate, remove the stale peer trust entry only after verifying the new fingerprint through a fresh Mixput pairing.

## Validation status

Automated tests cover the Deskflow configuration builder, computer-name derivation, certificate generation, and fingerprint trust storage, alongside Mixput pairing/session behavior. They do not prove physical cursor handoff, mixed-platform compatibility, or end-to-end latency.

Before a release, test on physical Windows 11 and Linux X11 computers:
- Keyboard layouts, modifiers, function keys, mouse buttons, movement, and scrolling.
- Two-, three-, and four-computer horizontal layouts.
- First-time pairing, saved reconnects, revocation, and explicit server/client role selection.
- Deskflow process restart, network interruption, server shutdown, and firewall restrictions.
- Different display sizes, scaling, and multi-monitor configurations.
