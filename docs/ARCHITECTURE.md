# Mixput architecture

## Purpose

Mixput is a lightweight graphical launcher and lifecycle wrapper for the independently installed Deskflow desktop application.

## Responsibility boundary

Deskflow owns the complete KVM/sharing system: computer discovery, server/client configuration, session management, pairing, authentication, trust, network connections, listeners, port selection, screen topology, edge switching, keyboard/mouse capture and input transport.

Mixput owns only its desktop UI, theme and application preferences; locating and launching Deskflow; stopping only the Deskflow process launched by the current Mixput instance; and Mixput's own diagnostics and update workflow.

Mixput must not create sockets, announce devices, reserve ports, exchange credentials, modify Deskflow settings, generate certificates, maintain peer trust, or launch deskflow-core in a manually configured server/client mode.

## Runtime

~~~mermaid
flowchart TD
    A[Mixput UI] --> B[Deskflow launcher]
    B --> C[Deskflow desktop application]
    C --> D[Discovery and networking]
    C --> E[Pairing and authentication]
    C --> F[Screen topology and input transport]
~~~

The UI communicates with a small process manager. The process manager locates the native Deskflow GUI executable or installed Flatpak application, launches it, and tracks only the process handle it created.

## Process ownership

1. Opening Deskflow when it is already running from this Mixput instance is idempotent.
2. Stop affects only the process handle created by this Mixput instance.
3. A Deskflow process launched independently by the user is never terminated by Mixput.
4. Mixput never writes to Deskflow's configuration directory or TLS files.
5. Mixput never assumes a particular Deskflow port or network role.

## Module layout

~~~text
src/app/
├── components/
│   ├── components.py
│   └── ui/
│       ├── mixput_frame.py
│       └── sharing_preferences.py
└── infrastructure/
    └── input_engines/
        └── deskflow/
            ├── __init__.py
            └── manager.py
~~~

Legacy networking, pairing and input modules may remain in the repository temporarily while their remaining imports, tests and packaging references are audited. They are not part of the active Mixput runtime and must not be reconnected to the UI.

## Validation

Unit tests mock process creation and verify native/Flatpak command resolution, missing-install behavior, and ownership-safe stop behavior. Manual testing is still required on Windows and Linux to verify Deskflow launches correctly through its native installer and Flatpak packaging.
