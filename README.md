# Mixput

Mixput is a cross-platform software KVM for sharing one keyboard and mouse across up to **four computers** on the same trusted local network. It uses [Barrier](https://github.com/debauchee/barrier) as the keyboard/mouse engine and keeps Mixput's interface, device discovery, encrypted pairing, authorization, and session coordination.

## Architecture

See [the architecture guide](docs/ARCHITECTURE.md) for module responsibilities, dependency boundaries, and the incremental refactoring plan.

## How sharing works

1. Install Barrier on every computer that will participate.
2. Open Mixput on each computer. When Barrier is detected, sharing starts automatically.
3. Mixput discovers the other computers on the LAN and elects one session coordinator automatically.
4. Both sides confirm a first-time connection: the joining computer approves the coordinator, and the coordinator approves the joining computer. Approved devices are remembered until access is revoked.
5. Mixput starts Barrier's server and clients in the background. Move the pointer across the screen edge to switch computers.

Use **Stop sharing** on the Server page whenever you want to leave the session. If Barrier was installed after Mixput was opened, select **Start sharing** there.

There is no manual host selection, IP entry, or per-device Barrier configuration in the normal workflow. The coordinator is selected deterministically from the discovered Mixput identities. A session supports one coordinator and up to three other computers.

The existing Mixput encrypted session remains responsible for pairing and group chat. Barrier handles keyboard/mouse sharing. Each approved client gets a private Barrier screen identifier derived from its paired session secret; that identifier is not included in LAN discovery messages.

## Barrier dependency

Barrier is a separate system dependency and is **not bundled** inside Mixput. Install Barrier on every participating computer and make sure its command-line programs, `barriers` and `barrierc`, are available. Mixput looks for the standard installation locations and the system PATH.

- Windows: install Barrier using the official project distribution.
- Linux: install the Barrier package provided by your distribution.
- OpenSSL is also required to create the local Barrier TLS certificate. Mixput checks PATH and the standard Windows Barrier installation directory.

Barrier is licensed under GPL-2.0. Keeping it as a separately installed dependency avoids copying its binaries or source into Mixput's application packages. See the [Barrier repository](https://github.com/debauchee/barrier) and its [license](https://github.com/debauchee/barrier/blob/master/LICENSE).

## Network and security

Mixput uses three local-network services:

- UDP **45821** for device discovery. Announcements contain device metadata only.
- TCP **8080** for Mixput's authenticated pairing, session coordination, and group chat.
- TCP **24800** for Barrier keyboard/mouse transport.

Allow these ports through the firewall on the trusted private LAN. Do not expose them to the public internet.

New devices require explicit approval. Pairing uses ephemeral X25519 key agreement, HKDF-SHA256, and AES-GCM to transfer a persistent session credential. The Barrier TLS certificate fingerprint is delivered only over that authenticated session. Client screen names are derived from the shared pairing secret, so a discovered device cannot join merely by copying a public device ID or hostname.

Barrier's clipboard sharing is disabled in the generated server configuration. Mixput's group chat continues to use the authenticated Mixput channel.

## Platform notes

- Windows and Linux X11 are the primary supported targets.
- Linux requires an active X11/Xorg desktop session for Barrier's input integration. Wayland-only sessions are not supported by this integration.
- All computers must be on the same reachable LAN. Wi-Fi client isolation, guest networks, or firewall rules may block discovery or connections.
- Mixput does not create a VPN or change operating-system network interfaces.

## Validation

The automated tests cover Mixput's secure pairing/session code and the Barrier configuration builder, screen-name derivation, and certificate fingerprint handling. They do not replace end-to-end testing on physical Windows and Linux computers.

Before a release, test:
- Windows to Windows, Linux X11 to Linux X11, and mixed Windows/Linux sessions.
- Keyboard layouts, modifiers, function keys, mouse buttons, movement, and scrolling.
- Pairing approval, saved reconnects, revocation, and coordinator changes.
- Disconnect/reconnect, Barrier process shutdown, firewall restrictions, and different display sizes.

## Automatic updates

The updater displays download progress and reports the current phase: download, archive verification, extraction, installation, and restart. If an update fails, the current installation is left in place when possible and the next app launch displays the previous updater error.

Detailed updater logs are saved at:

- Windows: %LOCALAPPDATA%/Mixput/logs/update.log
- Linux: ~/.local/state/mixput/logs/update.log (or $XDG_STATE_HOME/mixput/logs/update.log when configured)

Windows installations in protected locations may request administrator approval through UAC. Linux installations in protected locations may request authorization through pkexec; per-user installations do not need elevation. If a restart does not happen, open the log above and check the last ERROR entry.
