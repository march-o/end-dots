# Guarded focus fixture

This prototype builds and runs a Hyprland v0.56.2 plugin in a private, nested compositor. Its only operation changes focus to one already-matching native Wayland window on the current keyboard seat, output, and numbered workspace. It uses two inherited, nonblocking pipes for fixed-size requests and receipts. The plugin binds no public protocol or command. The only Lua used by the fixture declares the private plugin at compositor startup.

```sh
focus_artifacts=$(mktemp -d)
python sdata/dist-arch/hyprland-focus-fixture/run.py "$focus_artifacts"
```

The runner requires the matching Arch Hyprland binary and headers, GCC, Wayland development tools and protocol descriptions, libxkbcommon, bubblewrap, D-Bus, and KWin with its virtual backend. The plugin checks upstream commit `efb50993780079460b0cbed1363e2166a2de1d9f`, the runtime commit, and the plugin ABI. The sandbox starts a private bus and virtual KWin, then nests Hyprland under it. The fixture shares no host display or input sockets. It provisions the virtual seat with a keymap and uses native xdg-toplevel windows and the ext-session-lock protocol. It sends no synthetic key or pointer events.

## Request and receipt

The fixture channel carries the two records in [protocol.hpp](protocol.hpp). The controller passes the published Hyprland seat name, exact output name, positive workspace ID, and case-sensitive app ID. The app ID is the compositor's current native xdg-toplevel class. It is an application-provided identifier.

1. `prepare` checks current conditions and issues a single-use ticket with a two-second lifetime. The ticket captures the actual monitor, workspace, window, keyboard surface, and freshness generation.
2. `focus` consumes that ticket. In one compositor callback it checks the authoritative session lock, keyboard seat, generation and expiry. It resolves the tuple again and verifies the exact object identities. Output, workspace, lock, keyboard-focus and relevant window changes invalidate the generation.
3. For an eligible target, the plugin calls the native raw focus routine once. A target already holding focus uses the no-op path. The receipt reflects the exact seat keyboard surface and active window, unchanged visible monitor and workspace, unchanged pointer position and surface, unlocked session, and exactly one seat-focus transition for a focus attempt or zero for a no-op.

The callback rejects missing and ambiguous matches, disabled or asleep outputs, another current monitor or workspace, active special workspaces, fullscreen, grouped or pinned targets, XWayland, modal children, keyboard grabs, pointer constraints, held keys, and incompatible focus policy. In particular, Hyprland v0.56.2's raw focus path sends explicit pointer motion when `input:follow_mouse` is zero, so this configuration is out of scope. Checks use compositor state rather than a user-space lock marker or application title. [Stock dispatcher](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/config/shared/actions/ConfigActions.cpp#L457-L474) · [Native focus path](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/desktop/state/FocusState.cpp#L73-L270) · [Authoritative lock state](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/managers/SessionLockManager.cpp#L143-L145)

The controller bounds the wait for each receipt to one second. A timeout or `POSTCONDITION_FAILED` is an uncertain outcome. Avoid replay or a compensating focus action. This fixture establishes behavior for the pinned compositor with its fixture configuration and sole plugin. It does not validate interoperability with arbitrary focus hooks or XWayland.

The desktop's passwordless Quickshell lock starts as shell state and uses an exclusive layer once mapped. The compositor can reject a mapped exclusive layer. The earlier shell-only transition has no compositor lock state for this plugin to check. Hosted activation with that lock UI requires an authoritative compositor transition synchronized with the lock request. [Quickshell lock source](../../../dots/.config/quickshell/ii/modules/common/panels/lock/LockScreen.qml)

## Evidence and rollback

`receipts.log` records nested pipe round-trip times, result generations and postcondition flags. The harness independently checks the active address, workspace, monitor, and cursor before and after the allowed focus and verifies the rejected and no-op cases. Test cases include active lock, a lock/unlock between preparation and execution, multiple matching windows, an existing off-monitor workspace, output hotplug, a fullscreen window, and expired or consumed tickets. Hosted desktop timing requires separate authorization and evidence.

Stop the fixture controller and destroy the private compositor to retire the channel and all staged objects. Plugin exit unregisters the compositor event source and closes its pipe endpoints. The only generated artifacts live under the supplied evidence directory. Delete that directory to remove the fixture build. In any future reviewed host rollout, stop request intake, remove the fixture load declaration, and restore the stock session through its approved restart procedure. This branch has no host install or registration step.
