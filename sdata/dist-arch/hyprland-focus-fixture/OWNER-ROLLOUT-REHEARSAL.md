# Owner-session launch and withdrawal rehearsal

This rehearsal exercises the installed Arch `start-hyprland` binary, its Hyprland v0.56.2 child, and the installed Quickshell named `ii` entry point inside virtual KWin and bubblewrap. It uses the stock Quickshell supervisor script and private recovery marker. The rehearsal's launcher requires the private mount layout and refuses to run in the owner desktop namespace.

```sh
focus_rehearsal=$(mktemp -d)
withdraw_rehearsal=$(mktemp -d)
fallback_rehearsal=$(mktemp -d)
python sdata/dist-arch/hyprland-focus-fixture/run.py "$focus_rehearsal" --owner-rollout
python sdata/dist-arch/hyprland-focus-fixture/run.py "$withdraw_rehearsal" --owner-rollout --channel-loss
python sdata/dist-arch/hyprland-focus-fixture/run.py "$fallback_rehearsal" --owner-rollout --stock-fallback
```

## Launch contract

The private controller starts the installed watchdog with a fixed child entry point and the stock private profile. The watchdog inherits only an unnamed one-shot rendezvous. The controller checks the child's kernel credentials and parent PID before handing it the four typed descriptors. The child checks the controller's kernel PID and UID, consumes exactly one handoff, and shuts down the rendezvous for every holder. Only then does the child execute the installed Hyprland with the opt-in profile. The dedicated Quickshell process executes the installed `qs -c ii` entry point with its matching publisher endpoint. The compositor checks that publisher's PID, UID, and pidfd. The watchdog retains no focus receipt writer. [Bootstrap code](owner_bootstrap.py) · [Fixture launcher](run.py)

An unavailable handoff leaves startup on the stock private profile. Watchdog recovery arguments for safe mode or a locked crash also keep the child on the stock profile. The candidate uses the stock lock UI and its independent native lock check. The recovery marker follows the stock shell policy. The fixture authenticates the compositor and Quickshell process identities without exposing an addressable listener or adding privileges.

## Independent withdrawal

A separate process can close the publisher endpoint while the shell and compositor remain alive. Its fixed action deactivates the publisher capability, so guarded focus stays unavailable through ordinary stock lock and unlock. The withdrawal run restores the stock QML with the same shell PID, removes the plugin declaration, checks receipt-pipe EOF, and verifies focus, workspace, cursor, and output power across rollback. The stock idle hook and ordinary unlock are then exercised again.

The crash run checks the other recovery path. Quickshell's overlay disappears with the shell, the compositor remains unlocked, and loss of the authenticated publisher disables guarded focus. The stock supervisor retains the locked recovery marker and does not respawn the shell during the observation window. The controller can restore stock source and remove the compositor plugin with the publisher absent, leaving that marker in place. The missing-handoff run independently checks stock boot, idle lock, and unlock with no focus channel.

## Remaining host gate

The installed binaries and owner-style process layout were exercised in isolation. No host configuration or session was changed. The private fixture does not establish a production SDDM/PAM entry, real seat attachment, or a separately admitted withdrawal handle accessible from outside the live desktop. A future rollout needs an owner-specific opt-in launch profile tied to those paths and an independent revocation/rollback route. It needs a reviewed fallback to the current stock entry if startup fails. Keep the existing desktop and catalogue untouched until that bundle is reviewed. [Host readiness review](HOST-READINESS.md)

The [SDDM profile rehearsal](SDDM-PROFILE.md) keeps the existing session entry and exercises the installed login script, a one-shot owner hook, and an independent pidfd withdrawal command. It adds a fifth descriptor for fail-closed withdrawal-process liveness and tests both graceful withdrawal and abrupt death with the ordinary lock path. Real login-time seat admission remains open.
