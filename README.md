# Mixput

Mixput is a cross-platform software KVM for sharing one keyboard and mouse across up to **four computers** on the same trusted local network. It uses [Deskflow](https://github.com/deskflow/deskflow) as the keyboard/mouse engine and keeps Mixput's interface, device discovery, encrypted pairing, authorization, and session coordination.

## Architecture

See [the architecture guide](docs/ARCHITECTURE.md) for module responsibilities, dependency boundaries, and the incremental refactoring plan.

## How sharing works

1. Install Deskflow 1.27.0 or newer on every computer that will participate.
2. Open Mixput and choose the role for this computer on the Sharing page.
3. On the computer whose keyboard and mouse will be shared, choose Server and click Start server.
4. On each other computer, choose Client, then select a discovered server or enter its IPv4 address and TCP port manually.
5. Both sides approve a first-time Mixput pairing. Mixput then exchanges the Deskflow TLS fingerprints over the authenticated pairing channel.
6. On the server computer, open Configure screen layout in Mixput. Mixput registers the paired screen names in Deskflow and opens Deskflow's own layout editor. Arrange the screens there and save.
7. Return to Mixput and click Apply saved layout. Mixput reads Deskflow's saved grid positions and exports the corresponding native links for deskflow-core. Move the pointer across the configured screen edge to switch computers.

Only one role can be active on a computer at a time. Stop the current session before changing between Server and Client. A session supports one server and up to three clients.

Mixput continues to manage discovery, pairing, authorization, revocation, and group chat. Deskflow handles keyboard and mouse transport. Each approved client gets a private Deskflow computer name derived from its paired session secret; that name is not included in LAN discovery messages. Mixput does not implement a second screen-layout editor: it reads the screen grid saved by Deskflow.

## Deskflow dependency

Deskflow is a separate system dependency and is not bundled inside Mixput. Install Deskflow 1.27.0 or newer on every participating computer and make sure deskflow-core is available in the system PATH or a standard installation directory. The Deskflow Flatpak is also supported. Mixput launches deskflow-core in either server or client mode and opens the installed Deskflow GUI for native screen layout editing.

Deskflow is licensed under GPL-2.0. Keeping it as a separately installed dependency avoids copying its binaries or source into Mixput's application packages. See the Deskflow repository and its license.

## Network and security

Mixput uses three local-network services:

- UDP **45821** for device discovery. Announcements contain device metadata only.
- TCP **8080** for Mixput's authenticated pairing, session coordination, and group chat.
- TCP **24800** for Deskflow keyboard/mouse transport.

Allow these ports through the firewall on the trusted private LAN. Do not expose them to the public internet.

New devices require explicit approval. Pairing uses ephemeral X25519 key agreement, HKDF-SHA256, and AES-GCM to transfer a persistent session credential. Deskflow TLS fingerprints are delivered only over that authenticated session and added to Deskflow's trusted peer lists only after Mixput pairing succeeds. Client computer names are derived from the shared pairing secret, so a discovered device cannot join merely by copying a public device ID or hostname.

Deskflow clipboard sharing is disabled in Mixput's server settings. Mixput's group chat continues to use the authenticated Mixput channel.

## Platform notes

- Windows and Linux X11 are the primary supported targets.
- Linux X11/Xorg is the primary Mixput integration target. Deskflow also has platform-specific Wayland support, but that path is not covered by Mixput's current validation.
- All computers must be on the same reachable LAN. Wi-Fi client isolation, guest networks, or firewall rules may block discovery or connections.
- Mixput does not create a VPN or change operating-system network interfaces.

## Validation

The automated tests cover Mixput's secure pairing/session code and the Deskflow configuration builder, private computer-name derivation, and TLS fingerprint handling. They do not replace end-to-end testing on physical Windows and Linux computers.

Before a release, test:
- Windows to Windows, Linux X11 to Linux X11, and mixed Windows/Linux sessions.
- Keyboard layouts, modifiers, function keys, mouse buttons, movement, and scrolling.
- Pairing approval, saved reconnects, revocation, and server/client role changes.
- Disconnect/reconnect, Deskflow process shutdown, firewall restrictions, and different display sizes.

## Automatic updates

The updater displays download progress and reports the current phase: download, archive verification, extraction, installation, and restart. If an update fails, the current installation is left in place when possible and the next app launch displays the previous updater error.

Detailed updater logs are saved at:

- Windows: %LOCALAPPDATA%/Mixput/logs/update.log
- Linux: ~/.local/state/mixput/logs/update.log (or $XDG_STATE_HOME/mixput/logs/update.log when configured)

Windows installations in protected locations may request administrator approval through UAC. Linux installations in protected locations may request authorization through pkexec; per-user installations do not need elevation. If a restart does not happen, open the log above and check the last ERROR entry.
