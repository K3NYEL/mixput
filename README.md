# Mixput

Mixput is a lightweight desktop interface for launching and managing the Deskflow application.

## Responsibility boundary

Mixput does not implement a KVM network stack. It does not discover computers, assign or reserve ports, establish connections, pair devices, authenticate peers, coordinate sessions, configure screen layouts, or transport keyboard and mouse input.

Deskflow owns all of those responsibilities, including its own configuration and user interface. Use Deskflow directly to configure computers and sharing sessions.

Mixput provides:
- A small interface to open Deskflow.
- A stop action for the Deskflow process launched by that Mixput instance.
- Deskflow availability status.
- Mixput application diagnostics and update management.

Mixput does not terminate a Deskflow instance that was started independently by the user.

## Install Deskflow

Install the Deskflow desktop application on each computer. On Linux, the org.deskflow.deskflow Flatpak is supported when installed. On Windows, install the official Deskflow desktop package.

Open Deskflow from Mixput or launch it independently. Configure server/client behavior, computer names, screen edges, pairing/security and network settings inside Deskflow.

## Network and security

Mixput opens no network listeners and sends no discovery announcements. It does not select, reserve, or configure any network port. Deskflow manages its own network activity and security settings.

Use Deskflow's own documentation for firewall requirements, trusted devices, TLS configuration and network troubleshooting. Do not expose a sharing service to an untrusted public network.

## Diagnostics

Mixput diagnostics are available from the Sharing page. Deskflow's session logs and settings remain managed by Deskflow.

## Automatic updates

The updater displays download progress and reports the current phase: download, archive verification, extraction, installation, and restart. If an update fails, the current installation is left in place when possible and the next app launch displays the previous updater error.

Detailed updater logs are saved at:

- Windows: %LOCALAPPDATA%/Mixput/logs/update.log
- Linux: ~/.local/state/mixput/logs/update.log (or $XDG_STATE_HOME/mixput/logs/update.log when configured)
