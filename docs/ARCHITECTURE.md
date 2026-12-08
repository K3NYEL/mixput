# Mixput architecture

## Purpose

Mixput is a lightweight companion interface for Deskflow. It provides application settings, software updates, diagnostics, and optional LAN presence discovery so nearby Mixput installations can be found.

**Deskflow owns the complete KVM session.** Mixput must not implement a parallel connection, pairing, authentication, screen-layout, or input-transfer system.

## Runtime responsibilities

~~~mermaid
flowchart TD
    A["Mixput desktop UI"] --> B["LAN presence discovery"]
    A --> C["Deskflow launcher"]
    C --> D["Deskflow GUI"]
    D --> E["Deskflow server/client and TLS trust"]
    E --> F["Screen layout, edge switching, keyboard and mouse"]
~~~

### Mixput

- Render the desktop UI, theme, settings, updater, and diagnostics.
- Broadcast and display nearby Mixput installations as untrusted presence hints.
- Display the peer IP address and Deskflow's default TCP port (24800) for manual use in Deskflow.
- Locate and open the installed Deskflow GUI.
- Never claim that a discovered computer is authenticated or connected.

### Deskflow

- Server/client role selection.
- Connection establishment and lifecycle.
- TLS encryption and peer fingerprint confirmation.
- Computer names and screen topology.
- Screen placement and edge transitions.
- Keyboard, mouse, and supported clipboard transport.
- Connection status and its own logs.

Mixput does not generate Deskflow configuration files, certificates, trusted fingerprint files, or screen layouts. It does not launch or supervise deskflow-core directly. It opens Deskflow's own GUI and leaves its settings and process lifecycle to Deskflow.

## LAN presence discovery

Mixput uses UDP port **45821** only to announce that a Mixput installation is present. Announcements contain a transient discovery identifier, computer name, and Deskflow's default TCP port. They contain no pairing secret, authentication token, trusted identity, or session membership.

Discovery results are untrusted suggestions. They do not prove that Deskflow is installed, listening, or connected. A user may copy a discovered IP address and enter it in Deskflow.

Deskflow uses TCP port **24800** by default for its own KVM transport. Mixput does not open a TCP listener for device sessions and does not use port 8080.

## Legacy modules

The previous Mixput pairing, session transport, group chat, and custom input-control modules remain in the repository as legacy code while their imports, tests, and packaging references are audited. They are not instantiated by the current Sharing UI and must not be reconnected to the runtime. Remove them in a follow-up cleanup after the full reference audit.

## Validation

Automated tests cover the Deskflow GUI launcher and the unauthenticated discovery packet format. Physical end-to-end validation is still required on Windows 11 and Linux X11: open Deskflow, configure server/client roles in Deskflow, confirm its peer fingerprint prompt, arrange screens in Deskflow, and test pointer/keyboard movement in both directions.
