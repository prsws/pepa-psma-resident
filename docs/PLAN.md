# PSMA resident half: implementation plan

Status: phase 1 done, its gate passed on 28 Dec 2026. Phase 2 built on 29 Dec 2026, waiting for its
gate.
Read [DESIGN.md](DESIGN.md) first.

The order is chosen so that PSMA can watch before it can email, and email before it can restart
anything. Each phase ends at a gate. Nothing moves past a gate without José.

## Before phase 4: things only José can do

| # | Step | Needed by |
| --- | --- | --- |
| J1 | Set up email through José's mail server as the cloud Kuma's notification channel | Phase 4 |
| J2 | Create the PSMA push monitor on the cloud Kuma and attach that channel to it only. The other 33 monitors stay as they are | Phase 4 |
| J3 | Create the PSMA mailbox and choose the address that receives alerts | Phase 5 |
| J4 | Run the root steps on mm2010: user, folders, database role and access rule, units. I write them; José runs or approves them | Phase 4 |

## Phase 1: the rules, with no I/O

Build `decide`, the data model and the settings reader. No network, files or database.

- Tests come first, one per rule, using a fake clock.
- A simulator plays a script ("ha03 stops answering at 10:42") and prints the timeline of status,
  handling, repairs and emails, for José to read and correct.

**Gate:** every row of the check table below that is marked 1 passes, and José has read the
simulator's timelines for the main scenarios.

**Passed 28 Dec 2026.** 116 tests on Python 3.13 and 3.15, and José approved the
[15 timelines](../tests/scenarios/TIMELINES.md). Reading them changed one rule (§10.41). The settings
reader takes text; opening the file is phase 2.

## Phase 2: the edges

Probes, local copy, records with the JSONL failover, mail, heartbeat, the `psma` command and the
root repair helper. All run on the Mac against stand-ins: fake HTTP and NUT servers, a throwaway
Postgres 18 container, a local mail catcher.

Failure tests that matter most:

- Kill the process between saving state and acting; no repair or email is lost or doubled.
- Stop, freeze and refuse Postgres in turn; the loop's pass time does not change.
- Cut a write in half; the next start still reads the file.
- Send the repair helper anything other than a listed name; it refuses.

**Gate:** full test run is green, including on Python 3.13.

**Built 29 Dec 2026, not yet approved.** 211 tests on Python 3.11, 3.13 and 3.15. The units, the helper
and the loop were also tried under a real systemd in a throwaway Debian 13 container, with the Python
and `psycopg2` versions of mm2010. Choices the design did not settle are in DESIGN.md, section 12.

| Failure test | Where |
| --- | --- |
| Killed between saving and acting | `tests/test_failures.py`, `KilledBetweenSavingAndActing`: SIGKILL at eight points |
| Postgres stopped, frozen, refusing | `PostgresInTrouble`: time between passes, and work in each pass |
| A write cut in half | `WriteCutInHalf`, and `CutInHalf` in `tests/test_edges.py` at every byte of the records file |
| Anything but a listed name | `HelperRefuses`: 25 requests, and no command run |

## Phase 3: the UPS logger's heartbeat

A small change in `prsws/pepa-psma-ups-logger`, as its own pull request. The logger touches
`/run/psma-ups-logger/heartbeat` on every turn of its loop, including while NUT has no UPS.
Today its `state.json` moves only when a UPS is read, so it has been still since 13 Dec 2026.

**Gate:** deployed on mm2010, and the file keeps moving with no UPS connected.

## Phase 4: watch only, on mm2010

First answer Q5 and build the switch for repairs; phase 2 left it out for that reason. Check the names
in the repair helper's list against mm2010. Write the install steps: user, operators group,
`/var/lib/psma-hands-off` (writable by root and that group), and a `psma` command that runs
`python3 -m psma_resident.cli`.

Install the loop with repairs and email off. It checks, records, and sends its heartbeat. What it
would have repaired or emailed is written to its log.

Runs for at least 7 days and must include one planned reboot. Measure:

- false silences (target: none)
- time from boot to each component's first answer, to confirm the 10 min grace. After the boot
  of 22 Dec 2026, ha03 took 8 minutes to report itself fully started; its web page may answer
  much earlier, and that is what the probe asks
- time from restart to first answer, to set each settling time
- the loop's own CPU and memory

Then stop the loop on purpose. **Gate:** the outside watcher reaches José within about 4 minutes.

## Phase 5: email on

Repairs stay off, so every silence ends in an email.

Drills, each under José's eye: freeze one component; freeze three at once; put a hands-off on one
and freeze it; block outgoing mail, then unblock it. `docker pause` is the right tool: the
container is up and does not answer, which is the case §10.33 is about.

**Gate:** each drill produced exactly the emails the design says, and no others.

## Phase 6: repairs on, one component at a time

From least to most consequence, each with one drill before the next is enabled:

1. PeaNUT
2. Uptime Kuma
3. llmfm
4. UPS logger
5. NUT
6. Postgres
7. ha03 with ha03-matter

Then three combined drills: Postgres down with a hands-off on Postgres; a component that never
comes back; a component that fails and recovers five times.

To check in the first drill: whether `docker restart` works on a paused container, or needs an
unpause first.

**Gate:** all seven enabled, and 7 quiet days.

**Undo, at any point:** stop `psma-repair.socket` to end repairs, or the loop to end everything.
No component depends on PSMA to run.

## Phase 7: hand over

README and install steps in the style of the UPS logger; a one-page runbook ("PSMA emailed me,
now what?"); the measured numbers back into §10.30; the composition page moved from PLANNED to
BUILT.

## Repository layout

```
psma_resident/   decide.py  wording.py  model.py  config.py  probes.py  state.py
                 records.py  mail.py  heartbeat.py  handsoff.py  loop.py  cli.py
repair/          psma_repair.py          (root helper, stands alone)
sql/             schema.sql
systemd/         psma-resident.service  psma-repair.socket  psma-repair@.service
examples/        resident.toml.example  resident.env.example
tests/           test_decide.py  test_config.py  test_scenarios.py  test_edges.py
                 test_postgres.py  test_failures.py
                 world.py  simulator.py  scenarios/  stand_ins.py  killable_loop.py
docs/            DESIGN.md  PLAN.md
```

One pull request per phase or smaller. Nothing goes straight to `main`, except possibly a first
commit to create it, since the GitHub repo is empty.

## Check table: every rule in the design, and where it is proved

| Design | Rule | Phase that proves it |
| --- | --- | --- |
| §2 | Seven components, each asked something it answers alone | 2, 4 |
| §2 | ha03 and ha03-matter are one component, ha03 first | 1, 6 |
| §3 | Every status change recorded, nothing edited | 2 |
| §3 | Postgres fails: records go to JSONL, starting with the one that failed | 2, 6 |
| §3 | Postgres returns: copied in order, no duplicates, file emptied | 2, 6 |
| §3 | Hands-offs, counts and handling survive without Postgres | 2, 6 |
| §3 | Checks, repairs, alerts and heartbeat never wait for Postgres | 2 |
| §4 | Three statuses and four handlings, with only the listed ways out | 1 |
| §5 | One silent is repaired, several are not | 1, 5, 6 |
| §5 | Attempt limit, waits, attempts restored after healthy time | 1, 6 |
| §5 | Repairs kept apart from exceptions | 2 |
| §5 | Outlets cannot be switched | 2 (no token, fixed command list) |
| §6 | Four reasons for an alert (§10.40), and only those | 1, 2, 5 |
| §6 | Daily reminder, "it's back", "silent again" | 1, 5 |
| §6 | Late components join the "several at once" email (§10.41) | 1, 5 |
| §6 | Alerted or hands-off does not count toward "several" | 1 |
| §7 | Reason and end required; status still recorded; rules resume | 1, 5 |
| §7 | A newer entry ends or extends a hands-off (§10.42) | 1, 5 |
| §8 | Heartbeat goes outside mm2010, and silence raises an alarm | 4 |
| §10.28 | The CyberPower entry in NUT is left alone | 2, 6 |

## Not in this plan

Watching anything outside PSMA, the tasked half, the Head, the learned baseline, and stored
planned-maintenance schedules. Also seen, and separate work: Postgres on mm2010 has no backup,
so PSMA's records would have none either.

## Decisions for José

| # | Question | Default if not answered |
| --- | --- | --- |
| Q2 | Which address receives PSMA's email? | None. Needed for phase 5 |
| Q5 | With repairs switched off (phases 4 and 5, and per component in phase 6), what should PSMA do with a silent component? Today the rules would count attempts nobody made, and the email would say "5 repairs tried" | None. Needed before phase 4 |

Answered in the rule review of 28 Dec 2026: Q1, the cloud Kuma uses José's own mail server; Q3,
systemd restarts a hung loop after 2 min; Q4, the rules are now marked **[R]** in DESIGN.md.
