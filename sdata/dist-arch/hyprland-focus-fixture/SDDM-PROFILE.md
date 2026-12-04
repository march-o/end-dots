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

An unarmed or unrelated login keeps the stock executable lookup. An armed fixture login goes through the same SDDM script and watchdog. Watchdog version probes pass directly to the stock binary without taking the handoff. The authenticated watchdog child receives five private descriptors once, then executes the installed compositor. The fifth is a pidfd for the independent withdrawal process. The named `ii` shell remains the authenticated QML publisher. The profile introduces no public listener, privileged process, PAM edit, or new session menu entry.

An independent command with neither Wayland nor session environment verifies the withdrawal record's owner and permissions, process start time, and exact role before sending a fixed signal through a pidfd. The signal shuts down the publisher's endpoint. The same-process stock rollback then restores QML, removes the Hyprland plugin, and repeats idle lock and unlock. A stale record cannot signal the lease. The owner-style crash rehearsal still covers rollback with the shell absent. [Owner rollout rehearsal](OWNER-ROLLOUT-REHEARSAL.md)

The compositor checks both the publisher and withdrawal pidfds during focus admission and immediately before committing an activation. An abrupt withdrawal-process death invalidates the channel even when the shell and controller still hold the publisher endpoint. The graceful and abrupt cases run the same publisher hooks on the stock lock and unlock path, with ordinary layer visibility and without the fixture's test IPC hooks. They verify the lock blocks focus before withdrawal, a previously prepared activation returns `LOCK_UNKNOWN` without changing focus, and stock lock and unlock still work before and after the same-process rollback.

## Reproduce in isolation

```sh
sddm_launch=$(mktemp -d)
sddm_withdraw=$(mktemp -d)
sddm_lease_death=$(mktemp -d)
sddm_stock=$(mktemp -d)
python sdata/dist-arch/hyprland-focus-fixture/run.py "$sddm_launch" --owner-rollout --sddm-profile
python sdata/dist-arch/hyprland-focus-fixture/run.py "$sddm_withdraw" --owner-rollout --sddm-profile --channel-loss
python sdata/dist-arch/hyprland-focus-fixture/run.py "$sddm_lease_death" --owner-rollout --sddm-profile --lease-death
python sdata/dist-arch/hyprland-focus-fixture/run.py "$sddm_stock" --owner-rollout --sddm-profile --stock-fallback
```

## Readiness boundary

The integrated compositor and shell, graceful withdrawal, and abrupt lease death are verified with the installed builds in the nested mount layout. Admission there uses a synthetic session identifier. The rehearsal is still missing a reviewed production admission and installation path and real login-time evidence.

The running host already proves registration after login. On systemd `262.1-1`, `sd_pid_get_session()` maps the SDDM helper, watchdog, Hyprland, shell supervisor, and Quickshell to session `2`. The unseated read-only probe has no logind session. Session `2` belongs to UID `1000`, service `sddm`, local `seat0`, type `wayland` and class `user`, and is active. The tracked lock QML matches the installed source by SHA-256. These read-only checks require no owner action. [systemd session queries](https://www.freedesktop.org/software/systemd/man/latest/sd_session_is_active.html)

Real host admission requires a newly authenticated owner SDDM login observed at the launch hook. That observation must correlate the kernel-derived session of the launcher and its SDDM parent chain with the PAM session ID, owner, service, local seat, Wayland type, and user class. It must establish when seat activity becomes visible relative to the hook and verify the unarmed stock path. PAM registers the session and supplies its environment during login. Reading the running process tree cannot reconstruct that moment, and a disposable VM can verify the general sequence only on its own seat. The owner would need to authorize the host login exercise and supply the normal SDDM authentication. No host files, permissions, authentication, catalogue, or session state were changed. [pam_systemd session environment](https://www.freedesktop.org/software/systemd/man/latest/pam_systemd.html)

The [offline-reviewed stock login observer](STOCK-LOGIN-OBSERVER.md) defines the one-shot observation, stock behavior, and cleanup.
