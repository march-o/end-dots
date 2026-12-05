# Desktop restart evidence

The [fixture checker](lib/desktop_restart_status.py) classifies evidence after an existing restart route has returned an acceptance receipt. Nothing installs or calls it in production. It uses no files, network, credentials, timers, or command execution. The existing route owns dispatch and durable approval deduplication. Replaying a receipt in the checker leaves the original timestamp and state intact. The status has no retry or enqueue action.

- **Accepted** means the existing route acknowledged the approved request. Keep the approved request ID, exact desktop identity, pre-restart boot ID, and acceptance time together privately. The initial wait is a reporting threshold. It does not expire the request or authorize another restart.
- **New boot verified** requires a later observation through the registered host-key-verified read path, matching the expected SSH alias, hostname, and machine ID. Privately verify a different kernel boot ID and consistent boot time. A reconnect to the old boot or a response from another machine leaves the new boot unverified. Report the elapsed time to the first verified boot without emitting either identifier.
- **Graphical readiness** requires independent evidence on the observed new boot, such as the active local Wayland session and a responsive compositor. SSH reachability and enabled outputs are insufficient.
- **Physical picture verified** requires explicit owner confirmation associated with that exact boot. An on-screen greeter can supply picture evidence before the owner session is ready. A subsequent boot requires fresh display evidence.

The [tests](tests/test_desktop_restart_status.py) model acceptance at 09:49:21 UTC, an old-boot reconnect, a 120-second initial wait, and a new boot at 09:51:29 UTC. The modeled acceptance-to-boot interval is 128 seconds. Independent graphical and physical observations arrive later. The fixture uses synthetic private identifiers.

```sh
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s sdata/dist-arch/tests -p test_desktop_restart_status.py -v
```
