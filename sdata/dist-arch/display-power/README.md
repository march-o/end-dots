# Display power fixture

This Arch staging source provides an OFF-only CLI, a stdio MCP server, and an opt-in Quickshell button for the connector hosting its bar. The existing lock and screen-off button retains its lock behavior. The staging build takes an explicit destination and is independent of Arch setup and MCP registration.

```sh
python -m unittest discover -s sdata/dist-arch/display-power -p 'test_*.py'
sdata/dist-arch/bin/quickshell-ci
```

The native tests compile an independent Wayland server and client and use a temporary runtime socket and a simulated DRM tree. They audit every `set_mode` write. The Quickshell check routes the real button handler to a stub CLI in its private sandbox. It gives the bar a fixture connector and checks that a headless output is excluded.

## Command contract

| Surface | One exact connector | Active physical output set |
| --- | --- | --- |
| CLI | `display-power off DP-2` | `display-power off-all-physical` |
| MCP using `display-power mcp` over stdio | `display_power_off` with `{"connector":"DP-2"}` | `display_power_off_all_physical` with `{}` |
| Quickshell utility bar | Opt-in `bar.utilButtons.showDisplayPowerOff` under the bar's verbose controls | |

On later installation the two executables must be siblings. The Quickshell source resolves the launcher at `~/.local/bin/display-power`. The client inherits the intended Hyprland session's Wayland connection from its environment.

The client binds a particular `wl_output` by its exact v4 name. A supported local physical connector must have a unique connected DRM sysfs entry on a recognized local GPU driver. Virtual and remote connector types and drivers are excluded. A physical-looking connector with insufficient local evidence is unavailable and cannot make an all-physical receipt complete. The supported names and drivers are in [client.c](client.c). The Wayland protocol does not independently attest to the underlying driver or physical monitor identity. A receipt applies to the matched instances from this request's Wayland registry snapshot and reports changes observed during the transaction.

The only mutation is `zwlr_output_power_v1.set_mode(OFF)` on a selected output with initial mode ON. An initially OFF output requires no write. A disappearing, ambiguous, or failed output is never substituted. The command does not replay a sent request.

| Receipt status | Meaning |
| --- | --- |
| `off` | All selected outputs were observed OFF, with at least one request sent |
| `already_off` | Every selected output was already OFF and was still observed OFF at completion |
| `partial` | At least one output was observed OFF and at least one could not be confirmed |
| `unavailable` | No output was confirmed and no mutation was known sent |
| `unconfirmed` | An attempted mutation lacked an OFF confirmation or the response became uncertain |

The CLI emits a JSON receipt and exits successfully for `off` and `already_off`. MCP returns the same receipt and reports incomplete results as tool errors. Hyprland 0.56.2 emits its logical DPMS state before the fade completes and the output commit is attempted. The receipt verifies compositor mode only. It does not measure panel power, an electrical transition, or how long the mode persisted. [OutputPower.cpp](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/protocols/OutputPower.cpp#L13-L32) · [Monitor.cpp](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/output/Monitor.cpp#L2310-L2349)

Live activation requires an independently verified recovery path. In v0.56.2, the output-power callback changes per-monitor state directly. The stock keyboard wake handler checks the compositor-global DPMS flag that the stock dispatcher updates. A Wayland OFF request can therefore leave keyboard wake inactive, including after all selected outputs report OFF. [OutputPower.cpp](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/protocols/OutputPower.cpp#L13-L20) · [DPMS dispatcher](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/config/shared/actions/ConfigActions.cpp#L1236-L1260) · [Keyboard wake](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/managers/input/InputManager.cpp#L1156-L1177)

## Aggregate keyboard observer fixture

`OutputPowerObserver` consumes ordered events from a trusted fixture provider. Established snapshots carry a strictly increasing topology generation and the complete enabled-output set, including enabled virtual outputs. Each per-output mode observation carries that generation. A fresh, nonempty, fully observed OFF snapshot emits `confirmed_off(cycle)` once. The first subsequent ON or an observer failure, incomplete topology, or replacement topology emits `wake_or_cancel(cycle)` for that pending or confirmed cycle. After cancellation the provider must supply a new complete generation, even when the names stayed the same. A one-shot physical output receipt is independent of this stream. The reducer has no compositor or keyboard adapter.

## Focused-app guard assessment

Hyprland v0.56.2 exposes its compositor lock state in a separate `locked` IPC request. Its stock focus action can change workspace and warp the pointer, and the general focus path may substitute a fullscreen target. Keyboard-grab checks belong to the compositor's seat state. Separate read and focus calls cannot bind the same-seat lock and the exact application, monitor, workspace, and target surface together at the point of mutation. A native, narrow compositor operation with those checks and an exact-target focus action is the missing dependency. This staging contains no focus endpoint. [Lock IPC](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/debug/HyprCtl.cpp#L1967-L1977) · [Focus action](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/config/shared/actions/ConfigActions.cpp#L457-L474) · [Compositor focus and seat rules](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/desktop/state/FocusState.cpp#L73-L112)
