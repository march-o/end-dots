# One-shot owner profile rehearsal

The least-change candidate keeps the existing Hyprland session entry and uses an owner-only Zsh login hook before its normal process launch. The current SDDM setting remembers the selected session. Using the existing entry avoids changing that selection. The fixture uses the installed SDDM `0.21.0-7` Wayland session script, Zsh `5.9.2-1`, Hyprland `0.56.2-4`, and the installed Quickshell build.

The host runs the stock `/usr/share/wayland-sessions/hyprland.desktop` with `Exec=/usr/bin/start-hyprland`, through `/usr/share/sddm/scripts/wayland-session`. The latter runs a Zsh login shell for Martins, UID 1000. No user `~/.zprofile`, `~/.zshenv`, or `~/.zlogin` was present in the read-only review.

## Files and permissions

| Scope | Path and mode | Role |
| --- | --- | --- |
| Existing system files | `/usr/share/wayland-sessions/hyprland.desktop` and `/etc/pam.d/sddm`, root-owned `0644`. `/usr/share/sddm/scripts/wayland-session` and `/usr/bin/start-hyprland`, root-owned `0755`. | Stock session, login authentication, and watchdog. The profile uses these existing files. |
| Staged login hook | Fixture home `~/.zprofile`, owner `0600`. | The reviewed production analogue would be a single owner hook at this location. It only admits the exact SDDM Zsh argv. |
| Staged private profile | `$XDG_RUNTIME_DIR/focus-owner` and its `bin` directory, owner `0700`. The fixture's `bin/Hyprland` points to the fixture launcher, whose executable mode is `0755`. | The armed login briefly scopes PATH for the child lookup. The real compositor gets the original PATH. A production launcher and modules require an owner-controlled installation root and integrity review. |
| Transient arm and withdrawal records | `$XDG_RUNTIME_DIR/focus-owner/arm` and `withdraw.json`, owner regular files `0600`. | The arm is short-lived and consumed once by rename. The withdrawal record names one verified lease process. Symlink records and stale PID identities are rejected. |
| Rollback inputs | The recorded Quickshell Git release and hashes, the stock Hyprland entry, and the fixture receipt pipe. | Retain these independently of the compositor. The rehearsal restores from stock source and makes no live backup copies. |

An unarmed or unrelated login keeps the stock executable lookup. An armed fixture login goes through the same SDDM script and watchdog. Watchdog version probes pass directly to the stock binary without taking the handoff. The authenticated watchdog child receives the four private descriptors once, then executes the installed compositor. Only the opt-in profile gives the extra coordinator and withdrawal process capabilities. The named `ii` shell remains the authenticated QML publisher. The profile introduces no public listener, privileged process, PAM edit, or new session menu entry.

An independent command with neither Wayland nor session environment verifies the withdrawal record's owner and permissions, process start time, and exact role before sending a fixed signal through a pidfd. The signal shuts down the publisher's endpoint. The same-process stock rollback then restores QML, removes the Hyprland plugin, and repeats idle lock and unlock. A stale record cannot signal the lease. The owner-style crash rehearsal still covers rollback with the shell absent. [Owner rollout rehearsal](OWNER-ROLLOUT-REHEARSAL.md)

## Reproduce in isolation

```sh
sddm_launch=$(mktemp -d)
sddm_withdraw=$(mktemp -d)
sddm_stock=$(mktemp -d)
python sdata/dist-arch/hyprland-focus-fixture/run.py "$sddm_launch" --owner-rollout --sddm-profile
python sdata/dist-arch/hyprland-focus-fixture/run.py "$sddm_withdraw" --owner-rollout --sddm-profile --channel-loss
python sdata/dist-arch/hyprland-focus-fixture/run.py "$sddm_stock" --owner-rollout --sddm-profile --stock-fallback
```

## Readiness boundary

The staged code deliberately requires the nested mount layout and a synthetic session identifier. It verifies the installed session script and its process chain inside the sandbox. It has no production logind seat and session validator, no integrated production compositor and shell profile, and no validated production withdrawal lease lifecycle. In particular, graceful independent revocation has fixture evidence. A production design must also account for a dead withdrawal process before it can advertise readiness. No host files, permissions, authentication, catalogue, or session state were changed.
