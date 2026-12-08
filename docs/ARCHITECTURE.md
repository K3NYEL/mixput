# Mixput architecture

## Purpose

Mixput is the control plane for a trusted-LAN desktop session. It discovers computers, establishes paired identities, authorizes membership, coordinates the session, and provides chat and diagnostics. A dedicated input engine owns keyboard/mouse capture, pointer movement, and screen-edge switching.

Only one input engine may run per session. Mixput must not run a second capture/injection implementation alongside Barrier or Deskflow.

## Runtime architecture today

~~~mermaid
flowchart TD
    A["MainWindow · src/mixput"] --> B["App · components.py"]
    B --> C["ServerPreferences · Tk UI/controller"]
    C --> D["DeviceDiscovery"]
    C --> E["NetworkServer / NetworkClient"]
    E --> F["Pairing handshake + secure transport"]
    C --> G["BarrierManager"]
    G --> H["barriers / barrierc processes"]
    E --> I["Group chat + session metadata"]
~~~

- **MainWindow** creates the Tk root window, configures diagnostics, and shuts the application down.
- **App** builds the main window, pages, navigation, and dashboard. It also owns UI event dispatch and presentation state.
- **ServerPreferences** is currently both a Tk view and the session coordinator. It connects discovery, secure networking, pairing approvals, coordinator election, and the external input-engine lifecycle.
- **DeviceDiscovery** announces device metadata over UDP and maintains the peer list.
- **NetworkServer / NetworkClient** implement the authenticated Mixput control channel, pairing, membership, session metadata, and group chat.
- **BarrierManager** locates and supervises external Barrier processes, builds the screen layout, and manages the local TLS profile.

## Module boundaries

### Presentation

Current location: **src/app/components/components.py** and **src/app/components/ui/**.

Presentation code owns Tk widgets, page layout, dialogs, and rendering. It may call application services and receive state updates through callbacks or a UI event queue. It should not create sockets, derive pairing credentials, manage TLS files, or start external processes directly.

Current debt: **components.py** contains the application shell and most page construction. **ServerPreferences** also contains substantial orchestration logic. These are the next extraction targets.

### Application orchestration

Current location: primarily **ServerPreferences**.

The application layer coordinates use cases: start/stop sharing, elect the coordinator, pair and approve computers, reconcile authorized members, start/stop/restart the input engine, and publish session state to the UI.

Target: extract this behavior into a Tk-independent **SessionCoordinator** or **SharingService**. It should receive dependencies through its constructor and expose state/events without importing Tkinter.

### Domain and session logic

Current location: **src/app/components/core/**.

This layer currently contains device identity, pairing rules, session membership, protocol validation, and secure-channel behavior. It should remain independent of Tk widgets and external KVM process details.

Pairing credentials and private screen identifiers must stay out of UDP discovery announcements. Discovery is only a locator; authenticated pairing is the trust boundary.

### Infrastructure and external input engines

Location: **src/app/infrastructure/input_engines/**.

External programs, process arguments, profile files, certificates, and platform-specific integration belong here rather than in the domain/core package.

The Barrier implementation now lives in:

~~~text
src/app/infrastructure/
└── input_engines/
    └── barrier/
        ├── __init__.py
        └── manager.py
~~~

New code should import from **app.infrastructure.input_engines.barrier**. The old **app.components.core.barrier_manager** module is a temporary compatibility re-export; do not add new imports from it.

Deskflow may become another adapter in this directory after its Windows/Linux behavior, command-line interface, TLS model, and unattended process lifecycle have been validated. It is not assumed to be a drop-in replacement for Barrier.

## Current core organization

The existing core modules are grouped by responsibility as follows:

~~~text
src/app/components/core/
├── devices/
│   └── device_info.py
├── networking/
│   ├── device_discovery.py
│   ├── network.py
│   ├── network_client.py
│   ├── network_server.py
│   └── secure_transport.py
├── pairing/
│   ├── pairing_handshake.py
│   └── pairing_store.py
├── input/
│   ├── input_backend.py
│   ├── input_ownership.py
│   ├── input_protocol.py
│   └── x11_input_capture.py
├── updates/
│   ├── updater.py
│   └── version.py
├── diagnostics.py
└── barrier_manager.py  # temporary compatibility re-export
~~~

The categories above are organizational boundaries, not a redesign of their behavior. The legacy input package is intentionally kept separate from the active Barrier integration until its remaining call sites and tests can be audited and removed safely. Diagnostics stays at the core root for now because it is a small cross-cutting utility used by multiple categories.

## Target project structure

This is the intended destination, not a claim that every directory already exists:

~~~text
src/
├── mixput/
│   └── __init__.py                 # executable entry point
└── app/
    ├── domain/
    │   ├── devices/                # device identity and membership
    │   ├── pairing/                # pairing rules and credentials
    │   └── sessions/               # session state and coordinator rules
    ├── application/
    │   ├── services/               # use cases and orchestration
    │   └── ports/                  # interfaces required by services
    ├── infrastructure/
    │   ├── networking/             # UDP discovery and TCP transport
    │   ├── security/               # crypto and persistent stores
    │   └── input_engines/
    │       ├── barrier/
    │       └── deskflow/           # only after validation
    └── presentation/
        └── tk/
            ├── app.py              # window and composition root
            ├── pages/
            └── components/
~~~

Dependency direction:

~~~text
Presentation → Application → Domain
                    ↑
             Infrastructure
~~~

Infrastructure implements ports required by the application. Domain code must not import Tkinter, process managers, or a concrete input engine.

## Input ownership rule

| Responsibility | Owner |
| --- | --- |
| LAN discovery | Mixput |
| Pairing and authorization | Mixput |
| Coordinator election and membership | Mixput |
| Group chat | Mixput |
| Input-engine lifecycle and configuration | Mixput application service |
| Mouse capture and movement | Barrier / Deskflow |
| Edge detection and screen switching | Barrier / Deskflow |
| Mouse buttons, scrolling, and keyboard transfer | Barrier / Deskflow |

Legacy custom input-capture and ownership code still exists in the current network modules and tests. The current UI composition does not pass an input backend into **NetworkServer** or **NetworkClient**, so that path is not part of the intended Barrier integration. Remove it only in a separate, call-site-audited change; do not delete it opportunistically while changing the engine adapter.

## Session lifecycle

The application service should own one explicit lifecycle:

~~~text
STOPPED
  → DISCOVERING
  → PAIRING / AUTHORIZING
  → STARTING_ENGINE
  → ACTIVE
  → DEGRADED (peer or engine lost)
  → STOPPING
  → STOPPED
~~~

Invariants:

1. A discovered device is not an authorized device.
2. Only paired and approved devices may enter the engine's screen topology.
3. The coordinator starts one server process; each other authorized member starts one client process.
4. A session transition must not silently transfer keyboard/mouse ownership. The input engine decides screen switching from the configured topology.
5. Engine failure or disconnection must be reflected as a degraded session, not reported as successful sharing.
6. Stop/restart operations must be idempotent and terminate only processes owned by the current Mixput profile.

## Incremental refactoring plan

1. **Separate the external engine integration** — completed for Barrier by moving its process/configuration manager under **infrastructure/input_engines/barrier**, while temporarily preserving the old import path.
2. **Extract session orchestration** from **ServerPreferences** into a Tk-independent application service. Keep the current UI and callbacks working during this step.
3. **Separate presentation pages** from the large **components.py** module. Keep one composition root responsible for constructing services and pages.
4. **Define an input-engine port** only after Deskflow evaluation establishes common operations and security requirements.
5. **Remove the legacy Mixput input-capture path** after all call sites and protocol messages are migrated. Then remove unused dependencies and obsolete tests.
6. **Add lifecycle and integration tests** for coordinator changes, engine start/stop, unexpected disconnects, restart, and mixed Windows/Linux sessions.

Each step should be small and reviewable. Pairing, saved credentials, chat, discovery ports, and the release workflow must remain unchanged unless a separate task explicitly requires otherwise.

## Validation

Automated tests should cover pure session rules, pairing and secure transport, engine configuration, fingerprint trust, process ownership, and lifecycle transitions. Mock external processes in unit tests.

Physical end-to-end validation is still required for Windows 11 and Linux X11: first-time pairing, reconnect, cursor handoff in both directions, keyboard modifiers/layouts, mouse buttons and scrolling, engine crash/restart, coordinator loss, and clean shutdown.
