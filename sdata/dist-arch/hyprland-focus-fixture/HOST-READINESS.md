# Guarded focus staging and activation decision

The staged binary sources are at `b85acbb5eb825467ed52571678d0097a96abdeec`. The two modules are suitable for the isolated v0.56.2 fixture. The running desktop has no supported descriptor handoff for these modules, so the activation gate is closed.

## Installed baseline

| Component | Read-only verification |
| --- | --- |
| Hyprland | Arch package `0.56.2-4`, upstream commit `efb50993780079460b0cbed1363e2166a2de1d9f`, running executable matches `/usr/bin/Hyprland` |
| Quickshell | Arch package `illogical-impulse-quickshell-git 0.1.0.r1-9`, binary reports `0.2.1` revision `7511545ee20664e3b8b8d3322c0ffe7567c56f7a`, running executable matches `/usr/bin/quickshell` and passes its Qt compatibility check |
| Quickshell policy | Passwordless overlay enabled, Hyprlock disabled for this path, keyring unlock disabled. Installed `LockScreen.qml` matches the staged stock source. |
| Rollback record | `2d51ab0006225d0be4b802cb41eb63de97e55929`. All 135 managed hashes and both recorded customizations match. The live `shell.qml` customization is already recorded. |

Hyprland runs under `start-hyprland`. The running Quickshell is `qs -c ii` under `quickshell-supervise`. Neither process has a fixture module loaded or the inherited handoff in its launch environment. The installed supervisor and guarded reload script match their tracked sources. The supported Quickshell reload calls `Quickshell.reload(false)` in the same process. Hyprland configuration reload reads its current configuration without supplying new process descriptors. [Quickshell reload entry point](../../../dots/.config/quickshell/ii/services/ShellControl.qml) · [Quickshell supervisor](../bin/quickshell-supervise) · [Hyprland v0.56.2 reload entry point](https://github.com/hyprwm/Hyprland/blob/v0.56.2/src/debug/HyprCtl.cpp#L1260-L1278)

## Activation requirement

The existing fixture launcher passes two focus pipes, an endpoint of an anonymous pair, and a pidfd for the designated publisher to Hyprland. It passes the other endpoint to the exact Quickshell process. The Hyprland module refuses initialization without its inherited descriptors. The Quickshell publisher has no capability to send lock updates without its endpoint. Reload can replace source or load a module, but cannot supply this fixture's missing launch-time descriptors to the two running processes. [Compositor entry point](plugin.cpp) · [Publisher entry point](lock-publisher.cpp) · [Fixture launcher](run.py)

Activation in this running session requires a supported, authenticated opt-in handoff to both existing processes, including identification of the exact publisher and proof that its capability can be withdrawn in place. The handoff and withdrawal must pass first in an isolated session with the installed builds, including pending and unknown states, a publisher crash, and an unchanged stock lock and unlock path. The current launch-time handoff would instead require launching both processes with those descriptors. The current approval excludes that option. Keep the public catalogue absent while this gate is closed.

## Checked rollback and staged files

The private rollback check first withdraws the publisher channel and confirms that stock lock and unlock still work. It then restores byte-identical stock QML in the same Quickshell process, removes the plugin declaration from the private compositor config, and verifies that the compositor unloads the plugin and closes the focus receipt pipe. Both processes stay up. The focused window, workspace, cursor, and output power match across the rehearsal. The stock idle hook and ordinary unlock pass again after removal. [Fixture instructions](README.md)

The staged archive contains the compiled fixture modules, pinned prototype source, validation evidence, and SHA-256 manifest. It has no installation entry point. Production rollback uses the existing Git release reference and managed hashes. The read-only review and staging did not write any live file or create backup copies.

The [owner-session rehearsal](OWNER-ROLLOUT-REHEARSAL.md) exercises the installed watchdog and named shell entry point with a one-shot handoff, independent withdrawal, and stock fallback. It remains nested and leaves the production SDDM/PAM entry and external withdrawal route open.
