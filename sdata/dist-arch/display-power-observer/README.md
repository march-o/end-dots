# Passive Wayland output-power observer

This staging source observes the output-power state produced by the stock Hyprland controls. The observer has a snapshot mode and a streaming mode. Both use a Wayland power object's initial and subsequent mode events. The observer sends registry, synchronization, subscription, and cleanup requests. Control stays with the existing Hyprland DPMS dispatcher.

```sh
python -m unittest discover -s sdata/dist-arch/display-power-observer -p 'test_observer.py'
sdata/dist-arch/bin/quickshell-ci --observe-stock-dpms
```

The first command compiles a private Wayland client and server. The server audits all power-object writes, simulates exclusivity, and exercises unknown modes, missing protocol, duplicate or unidentifiable outputs, hotplug, power-object failure, and disconnect. The second runs the existing Quickshell suite with an extra nested Hyprland v0.56.2 compositor behind virtual KWin. Real `hyprctl` runs the DPMS timeout and resume commands from the Arch hypridle configuration against that nested instance. A test probe activates the production Quickshell bar button and routes its exact stock DPMS request into the same isolated compositor. The report includes the mode receipts from both observers and a fresh OFF snapshot. The extra check requires installed Hyprland v0.56.2, virtual KWin, and Wayland development tools. It has no installation or registration step.

## Receipts

The `build` script writes `display-power-observe` to an explicit staging directory. The binary uses the inherited Wayland connection. It prints one line of JSON per event.

- `snapshot` reports a generation and each `wl_output` global with its exact v4 name and initial mode. A `complete` snapshot requires a nonempty output set with unique names and a received mode for every member. A known output without usable mode evidence is `unknown`. `incomplete` and `unavailable` carry a reason.
- `readback` reports a changed mode delivered by the compositor for an output in the current generation. It can follow an incomplete snapshot and does not upgrade that snapshot's completeness.
- `invalidated` closes the current generation on topology change, object failure, or disconnect. A topology refresh retires prior subscriptions and reads fresh modes. After a denied or failed power object, the client leaves recovery to a topology refresh or a new observer session.
- `--once` returns after the initial snapshot and succeeds only when it is complete. Compare repeated snapshots only within their own process generations. A generation counter restarts with each new observer process.

The reported output set comes from the compositor's Wayland globals and can include virtual outputs. Hyprland updates the logical mode before attempting the hardware commit, so these receipts cover compositor state. Kernel state and physical panel power require separate evidence. [Output-power handler](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/protocols/OutputPower.cpp#L13-L32) · [DPMS commit](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/output/Monitor.cpp#L2310-L2349)

A compositor may grant a power object exclusively even when the client intends only to observe. Hyprland v0.56.2 creates a power object per request without an exclusivity check. The nested test requires both observers to receive the same changes while the stock dispatcher controls the output. The private server separately checks that denial on an exclusive compositor yields incomplete evidence without disturbing an existing observer. [Protocol failure event](https://github.com/hyprwm/Hyprland/blob/v0.56.2/protocols/wlr-output-power-management-unstable-v1.xml) · [Hyprland power-object binding](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/protocols/OutputPower.cpp#L59-L76)
