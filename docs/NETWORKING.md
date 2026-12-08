# Mixput networking architecture

## Overview

Mixput delegates keyboard and mouse capture, screen-edge switching, and remote input delivery to [Barrier](https://github.com/debauchee/barrier). Mixput retains local-network discovery, authenticated device pairing, coordinator election, saved authorization, revocation, and group chat.

When Barrier is installed, Mixput automatically starts its TCP pairing listener and UDP discovery after launch. All participating devices see the same discovery set and independently elect the same coordinator: the device with the lexicographically smallest persistent Mixput identity. The coordinator runs the Barrier server; the other approved computers run Barrier clients. This keeps the normal connection workflow free of manual host/client selection and IP entry. The user can stop sharing from the Server page or start it manually later if Barrier was installed after Mixput launched.

A session contains at most four computers: one coordinator and up to three clients.

## Services and ports

| Service | Port | Purpose |
| --- | ---: | --- |
| Mixput discovery | UDP 45821 | Announces device identity, name, and whether sharing is enabled |
| Mixput secure session | TCP 8080 | Pairing, authorization, coordinator state, and group chat |
| Barrier | TCP 24800 | Keyboard and mouse transport |

The discovery packet contains no pairing credential, Barrier screen secret, or TLS fingerprint. Discovery is a locator only; it is not proof of identity.

Keep these services limited to a trusted private LAN. Do not expose them to the public internet. Wi-Fi client isolation, guest networks, and firewall policy can prevent devices from discovering or reaching each other.

## Pairing and Barrier identity

1. A new device connects to the elected coordinator over Mixput TCP.
2. The joining computer confirms the discovered coordinator, and the coordinator requests explicit approval for the joining device.
3. Pairing uses ephemeral X25519 keys and HKDF-SHA256 to derive a wrapping key.
4. The coordinator transfers a generated session token inside an AES-256-GCM authenticated-encryption message.
5. Both computers store the session credential locally. The existing secure channel uses that credential for authenticated encrypted frames.
6. The coordinator generates a local Barrier TLS certificate and fingerprint.
7. The fingerprint is sent to already paired clients only inside the authenticated Mixput channel.
8. A Barrier client trusts that fingerprint and uses a screen identifier derived from the shared pairing token.

The Barrier client screen identifier is not announced over UDP. The coordinator's generated Barrier configuration lists only the local screen and screen identifiers derived from authorized client credentials. A discovered device cannot join by copying a public device ID or hostname.

Revoking a device removes its stored credential and removes its private screen identifier from the generated Barrier configuration.

## Barrier process lifecycle

Mixput locates the separately installed `barriers` and `barrierc` command-line programs. It generates a per-user profile under the Mixput configuration directory, creates a local TLS certificate with OpenSSL, and writes a horizontal screen layout.

The coordinator starts `barriers` with:
- A generated configuration file
- A private profile directory
- TLS enabled
- Automatic process restart enabled
- Clipboard sharing disabled

Approved clients start `barrierc` with:
- The coordinator's LAN address
- Their private paired screen identifier
- TLS enabled
- The coordinator fingerprint added to Barrier's trusted-server fingerprint file
- Automatic process restart enabled

The layout is horizontal and supports up to four computers. The order follows the order in which client credentials were authorized. Mixput restarts the Barrier server when the authorized screen layout changes.

Barrier is not bundled with Mixput. Every computer must have Barrier installed and both command-line programs available. OpenSSL is required for certificate creation. Barrier is GPL-2.0; see the upstream [license](https://github.com/debauchee/barrier/blob/master/LICENSE).

## Group chat and session coordination

Group chat remains on Mixput's authenticated encrypted session. Keyboard and mouse events are no longer captured or forwarded by Mixput's custom input backend; Barrier owns that part of the session.

The Mixput coordinator still manages pairing and group membership. If it disappears, discovery expires the peer and the remaining devices elect a replacement. The new coordinator may need to receive approval for devices that have not yet been paired with it.

## Linux desktop requirements

Linux input sharing requires a desktop session compatible with Barrier's X11 input integration. Mixput's supported Linux target is X11/Xorg. Do not run Mixput with `sudo` and do not loosen permissions on raw input devices. Wayland-only sessions are not supported by this integration.

## Diagnostics

Mixput writes its application diagnostics under the per-user state directory. Barrier process output is written to the Mixput Barrier profile as `server.log` and `client.log`.

If a process fails to start:
- Confirm Barrier is installed on every participating computer.
- Confirm `barriers` and `barrierc` are discoverable by Mixput.
- Confirm OpenSSL is installed or available in the Barrier installation directory.
- Check the local Mixput log and the corresponding Barrier process log.
- Confirm the firewall permits UDP 45821 and TCP 8080 and 24800 on the private LAN.

## Validation status

The automated suite covers secure Mixput pairing/session behavior and the Barrier configuration builder, private screen-name derivation, and TLS fingerprint file handling. It does not prove physical cursor handoff, mixed-platform compatibility, or end-to-end latency.

Before a release, test on physical Windows and Linux X11 computers:
- Keyboard layouts, modifiers, function keys, mouse buttons, movement, and scrolling.
- Two-, three-, and four-computer horizontal layouts.
- First-time pairing, saved reconnects, revocation, and coordinator changes.
- Barrier process restart, network interruption, host shutdown, and firewall restrictions.
- Different display sizes, scaling, and multi-monitor configurations.
