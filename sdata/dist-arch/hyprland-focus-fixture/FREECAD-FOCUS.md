# FreeCAD focus timing rehearsal

The installed FreeCAD skill's `scripts/desktop.py present --show` invokes the stock Hyprland `hl.dsp.focus({window="address:…"})` dispatcher after preparing placement. Its returned snapshot checks the target monitor and workspace. It does not time the dispatch or require the target to be the active window before returning verified placement. The Chief connector and origin timing hooks reviewed at `6d1e302` do not establish this action's receive, dispatch, observed-focus and return timestamps. The reported **21.109 s Go-to-verified-reply** baseline cannot locate time spent before focus. Physical first frame and message-to-focus remain unmeasured.

The private runner exercises only the existing-window focus step. It uses the installed v0.56.2 compositor, synthetic native Wayland clients, and two disposable outputs. It does not start FreeCAD or exercise its cold launch, placement, RPC, rendering, loading or application readiness.

```sh
focus_artifacts=$(mktemp -d)
PYTHONDONTWRITEBYTECODE=1 python sdata/dist-arch/hyprland-focus-fixture/run.py "$focus_artifacts" --freecad-focus
```

The event socket is opened before the checks and the one dispatch. Installed v0.56.2 emits an unprefixed hexadecimal address for `activewindowv2`, a monitor name and workspace name for `focusedmon`, and the numeric workspace ID for `focusedmonv2`. Same-output focus can produce only the active-window event. These payloads cue an authoritative read. An absent, late or old cue cannot establish focus. The no-event path uses the same bounded read. [Pinned FocusState implementation](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/desktop/state/FocusState.cpp#L188-L260)

Each snapshot gets the active window, clients, outputs, workspaces and native lock in one synchronous Hyprland batch. Verification requires a complete matching window address, PID, class, output and workspace tuple, an awake target output as the unique focused output, and its matching visible workspace. A callback rechecks the exact mapped window and enabled signal before using the stock dispatcher. Native lock, changed topology and missing or stale targets are rejected in the preparation checks or leave a sent action uncertain. Timeouts close the synchronous connection. There is no automatic redispatch or compensating focus. The fixture does not establish a hosted durable generation or authenticated passwordless lock state. [Pinned batch and socket implementation](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/debug/HyprCtl.cpp)

The scenarios cover same-output, cross-output, already-focused with no dispatch, observation without events followed by a fresh subscription, stale placement, lock and output changes after preparation, and a disappearing window after dispatch. Only a fixture request UUID and local monotonic deltas go into `freecad-focus.jsonl`. Those timings start inside the fixture and end with its local verified read. They do not measure transport, owner-visible frames or a production latency target.
