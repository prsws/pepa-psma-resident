# Scenarios

Each `.txt` file here is a script for the simulator. `TIMELINES.md` shows what PSMA does in each.
After changing a script or a rule, read the difference it makes in that file:

```
python3 -m tests.simulator tests/scenarios/01-one-repair-works.txt
python3 -m tests.simulator --write && git diff tests/scenarios/TIMELINES.md
```

The first `#` line is the title. The first event is `PSMA starts` or `mm2010 boots`, the last is
`end`. Each line starts with a time; `29 Dec 14:05` moves to another day.

| Event | Example |
| --- | --- |
| Stops answering, with an optional reply | `10:42 nut and peanut stop answering (connection refused)` |
| Answers again | `11:00 nut answers again` |
| Replies, but the time it reports is stuck | `10:42 llmfm keeps replying but its time stops` |
| What a restart does (at first, none helps) | `10:30 from now on a restart of ha03 works in 25s` |
| | `11:00 from now on a restart of ha03 does not help` |
| How long restart commands take (20 s at first) | `10:30 restart commands take 90s` |
| Hands-off | `10:40 hands-off on ha03 for 2h: matter update` |
| | `11:15 hands-off on ha03 ended early: finished early` |
| PSMA cannot save | `disk is full`, `disk is read-only`, `disk is fine` |
| | `postgres rejects the login`, `postgres accepts the login` |
| Repairs switched off, or on again | `repairs are switched off for ha03 and nut, and PSMA restarts` |
| | `repairs are switched off for everything, and PSMA restarts` |
| | `repairs are switched on for everything, and PSMA restarts` |
| The repair helper | `the repair helper is stopped`, `the repair helper is started` |
| PSMA or the machine restarts | `PSMA restarts`, `mm2010 boots` |

`ha03` and `ha03-matter` stop separately. `everything` means all of them. A reply of `starting up`
from Postgres means it is replaying its log.
