# Guarded focus fixture

This prototype builds and runs a Hyprland v0.56.2 plugin in a private, nested compositor. Its only operation changes focus to one already-matching native Wayland window on the current keyboard seat, output, and numbered workspace. It uses two inherited, nonblocking pipes for fixed-size requests and receipts. The plugin binds no public protocol or command. The only Lua used by the fixture declares the private plugin at compositor startup.

```sh
focus_artifacts=$(mktemp -d)
python sdata/dist-arch/hyprland-focus-fixture/run.py "$focus_artifacts"
channel_loss_artifacts=$(mktemp -d)
python sdata/dist-arch/hyprland-focus-fixture/run.py "$channel_loss_artifacts" --channel-loss
```

The runner requires the matching Arch Hyprland binary and headers, Quickshell with the tracked shell and its submodule, GCC, Qt 6 Core and QML development tools, Wayland development tools and protocol descriptions, libxkbcommon, bubblewrap, D-Bus, and KWin with its virtual backend. The plugin checks upstream commit `efb50993780079460b0cbed1363e2166a2de1d9f`, the runtime commit, and the plugin ABI. The sandbox starts a private bus and virtual KWin, then nests Hyprland under it. The fixture shares no host display or input sockets. It provisions the virtual seat with a keymap and uses native xdg-toplevel windows and the ext-session-lock protocol. It sends no synthetic key or pointer events.

## Request and receipt

The fixture channel carries the two records in [protocol.hpp](protocol.hpp). The controller passes the published Hyprland seat name, exact output name, positive workspace ID, and case-sensitive app ID. The app ID is the compositor's current native xdg-toplevel class. It is an application-provided identifier.

1. `prepare` checks current conditions and issues a single-use ticket with a two-second lifetime. The ticket captures the actual monitor, workspace, window, keyboard surface, and freshness generation.
2. `focus` consumes that ticket. In one compositor callback it checks the authoritative session lock, keyboard seat, generation and expiry. It resolves the tuple again and verifies the exact object identities. Output, workspace, lock, keyboard-focus and relevant window changes invalidate the generation.
3. For an eligible target, the plugin calls the native raw focus routine once. A target already holding focus uses the no-op path. The receipt reflects the exact seat keyboard surface and active window, unchanged visible monitor and workspace, unchanged pointer position and surface, unlocked session, and exactly one seat-focus transition for a focus attempt or zero for a no-op.

The callback rejects missing and ambiguous matches, disabled or asleep outputs, another current monitor or workspace, active special workspaces, fullscreen, grouped or pinned targets, XWayland, modal children, keyboard grabs, pointer constraints, held keys, and incompatible focus policy. In particular, Hyprland v0.56.2's raw focus path sends explicit pointer motion when `input:follow_mouse` is zero, so this configuration is out of scope. Checks use compositor state rather than a user-space lock marker or application title. [Stock dispatcher](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/config/shared/actions/ConfigActions.cpp#L457-L474) · [Native focus path](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/desktop/state/FocusState.cpp#L73-L270) · [Authoritative lock state](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/managers/SessionLockManager.cpp#L143-L145)

The controller bounds the wait for each receipt to one second. A timeout or `POSTCONDITION_FAILED` is an uncertain outcome. Avoid replay or a compensating focus action. This fixture establishes behavior for the pinned compositor with its fixture configuration and sole plugin. It does not validate interoperability with arbitrary focus hooks or XWayland.

The [host readiness review](HOST-READINESS.md) records the current activation blocker and the in-place rollback rehearsal. The `--channel-loss` run also restores stock Quickshell source, unloads the nested plugin, and repeats the stock idle/unlock path.

## Authenticated passwordless pending state

The preceding fixture established that Hyprland cannot see the stock passwordless overlay's pending interval and that standard session lock persists on lock-owner death. The new fixture adds a typed publisher only to a temporary copy of the stock Quickshell lock screen. It invokes the existing Arch desktop idle lock command and the existing passwordless unlock handler. A fixture switch can hold the passwordless layer's mapping while the controller tests focus admission. [Quickshell lock source](../../../dots/.config/quickshell/ii/modules/common/panels/lock/LockScreen.qml) · [Desktop idle hook](../config/hypridle-pc.conf) · [Native lock acceptance and unlock](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/protocols/SessionLock.cpp#L110-L203)

The launcher passes the compositor and Quickshell opposite ends of one anonymous local sequenced-packet pair. The pair has no address, listener, or public entry point. The compositor ties the expected shell PID to a launcher-supplied pidfd and checks kernel-supplied PID and UID on every update. The only wire operations are `Hello`, `Begin`, and `End`. The compositor validates strictly increasing accepted serials and advancing lock cycles. An end can release only its matching cycle. The publisher does not authenticate the user or unlock a compositor session. Its authority covers the pending flag for this focus guard. [Wire format](lock-wire.hpp)

The copied lock path sends `Begin` before updating the stock lock state. On acknowledgement the compositor already denies focus. The controller checks again immediately before an eligible focus attempt and drains queued publisher updates regardless of event callback order. The existing native lock check takes precedence. The overlay's normal exclusive keyboard behavior supplies a separate guard while it is mapped. A stock passwordless unlock publishes the matching `End` after the shell's state is cleared. The publisher's wait for an acknowledgement is bounded at 40 ms. If it loses the channel or acknowledgement it shuts down its endpoint and follows the stock UI path. The focus guard then stays unavailable for that fixture session.

| Nested case | Required result |
| --- | --- |
| Startup before authenticated publisher initialization | Focus is unavailable. A forged same-UID hello leaves it unavailable. |
| Stock idle lock pending with layer mapping held | A previously prepared focus is rejected and the cursor and active window stay in place. |
| Stock exclusive layer mapped, then ordinary unlock | Focus stays blocked until the matching unlock and the compositor's exclusive layer checks permit it. |
| Forged same-UID end, replayed end, or fresh serial for an older cycle | The current cycle stays pending. The genuine end still succeeds. |
| Shell crashes while pending | The stock overlay disappears and the compositor stays unlocked. The dead pidfd disables guarded focus even if a duplicate of the socket survives. |
| Channel is lost while the shell lives | The stock lock and unlock still work. Guarded focus stays unavailable. |
| Native lock after publisher loss | The compositor blocks focus before the lock surface exists and while it is mapped. Native unlock leaves the absent publisher untrusted. |

This tests the pinned nested compositor and the isolated Quickshell configuration. It does not establish a hosted launch or restart integration. A future hosted implementation would need a reviewed way for the launcher to hand the capability to the right shell process again after a restart. The plaintext process environment only identifies inherited descriptors in this fixture. There are no passwords or tokens in these records.

## Evidence and rollback

`receipts.log` records nested pipe round-trip times, result generations and postcondition flags. The harness independently checks the active address, workspace, monitor, and cursor before and after the allowed focus and verifies the rejected and no-op cases. Test cases include active lock, a lock/unlock between preparation and execution, multiple matching windows, an existing off-monitor workspace, output hotplug, a fullscreen window, and expired or consumed tickets. Hosted desktop timing requires separate authorization and evidence.

Stop the fixture controller and destroy the private compositor to retire its state. Plugin exit unregisters its event sources and closes the inherited endpoints. The shell copy is removed with its private runtime. The generated builds and logs live under the supplied evidence directories. Remove those directories to discard the fixture builds. The branch has no host install or registration step.
