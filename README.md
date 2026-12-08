# Mixput

Mixput is a lightweight desktop companion for [Deskflow](https://github.com/deskflow/deskflow), the keyboard and mouse sharing engine.

## Responsibilities

Mixput provides:
- A desktop interface, theme, settings, diagnostics, and software updates.
- Optional LAN presence discovery for nearby Mixput installations.
- A shortcut to open the installed Deskflow application.

Deskflow provides the complete sharing experience:
- Server/client roles and network connections.
- TLS encryption and peer fingerprint confirmation.
- Screen configuration and layout.
- Edge switching and keyboard/mouse transfer.
- Connection status and its own diagnostic logs.

Mixput does not implement pairing, authentication, session membership, chat transport, screen topology, or keyboard/mouse transport. It does not generate Deskflow configuration or trust files and does not supervise Deskflow's core process.

## Getting started

1. Install Deskflow on every computer that will participate.
2. Open Mixput and select **Open Deskflow**.
3. Configure server/client roles, the remote computer address, peer trust, and screen layout inside Deskflow.
4. Use Deskflow's own status and logs to verify that the computers are connected.

Mixput can display nearby Mixput installations on the LAN. These are unauthenticated presence hints only. Select a computer and copy its IP address if you want to enter it in Deskflow manually. Discovery does not mean that Deskflow is installed or that a KVM connection is active.

## Network

- UDP **45821**: Mixput presence announcements only.
- TCP **24800**: Deskflow's default KVM connection port.

Mixput no longer opens TCP port 8080 for device sessions. Keep Deskflow's port restricted to the trusted local network; do not expose it to the public internet.

## Deskflow dependency

Deskflow is a separate system dependency and is not bundled inside Mixput. Install Deskflow using its official distribution for your operating system. The Deskflow Flatpak is supported on Linux.

Deskflow is licensed under GPL-2.0. Keeping it as a separately installed dependency avoids copying its binaries or source into Mixput's application packages.

## Platform notes

- Windows and Linux X11 are the primary Mixput integration targets.
- Deskflow has its own platform-specific support and configuration.
- All participating computers must be able to reach one another on the local network. Firewall rules, Wi-Fi client isolation, or guest networks may block connections.

## Validation

The launcher and discovery tests do not replace physical testing. Verify server/client setup, TLS peer confirmation, screen layout, pointer handoff in both directions, keyboard modifiers, mouse buttons, scrolling, reconnects, and clean Deskflow shutdown on the target computers.

## Automatic updates

The updater displays download progress and reports the current phase: download, archive verification, extraction, installation, and restart. If an update fails, the current installation is left in place when possible and the next app launch displays the previous updater error.

Detailed updater logs are saved at:

- Windows: %LOCALAPPDATA%/Mixput/logs/update.log
- Linux: ~/.local/state/mixput/logs/update.log (or $XDG_STATE_HOME/mixput/logs/update.log when configured)
