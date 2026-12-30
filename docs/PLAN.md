# PSMA resident half: implementation plan

Status: phase 1 done, its gate passed on 28 Dec 2026. Phase 2 done, its gate passed on
30 Dec 2026. Phase 3 done, its gate passed the same day. Phase 4 running since 30 Dec 2026.
Read [DESIGN.md](DESIGN.md) first.

The order is chosen so that PSMA can watch before it can email, and email before it can restart
anything. Each phase ends at a gate. Nothing moves past a gate without José.

## Before phase 4: things only José can do

| # | Step | Needed by |
| --- | --- | --- |
| J1 (done 30 Dec 2026) | Set up email through José's mail server as the cloud Kuma's notification channel | Phase 4 |
| J2 (done 30 Dec 2026) | Create the PSMA push monitor on the cloud Kuma and attach that channel to it only. The other 33 monitors stay as they are | Phase 4 |
| J3 | Create the PSMA mailbox and choose the address that receives alerts | Phase 5 |
| J4 (done 30 Dec 2026) | Run the root steps on mm2010: user, folders, database role and access rule, units. I write them; José runs or approves them | Phase 4 |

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

**Built 29 Dec 2026.** 211 tests on Python 3.11, 3.13 and 3.15. The units, the helper
and the loop were also tried under a real systemd in a throwaway Debian 13 container, with the Python
and `psycopg2` versions of mm2010. Choices the design did not settle are in DESIGN.md, section 12.

| Failure test | Where |
| --- | --- |
| Killed between saving and acting | `tests/test_failures.py`, `KilledBetweenSavingAndActing`: SIGKILL at eight points |
| Postgres stopped, frozen, refusing | `PostgresInTrouble`: time between passes, and work in each pass |
| A write cut in half | `WriteCutInHalf`, and `CutInHalf` in `tests/test_edges.py` at every byte of the records file |
| Anything but a listed name | `HelperRefuses`: 25 requests, and no command run |

**Added 30 Dec 2026:** the switch for repairs (§10.43), with 20 tests more and the
timelines 16 and 17. The helper now reads a request that is too long to its end before refusing it, with
2 tests more (233 in all): on Linux the caller got a connection error instead of the refusal.

**Passed 30 Dec 2026.** 233 tests on macOS with Python 3.11, 3.13 and 3.15, and José approved the timelines
16 and 17 and the choices in DESIGN.md, section 12. On Linux (Python 3.13), 199 of them were run after
the last change and passed; the other 34 need `psycopg2` or Docker, and had passed there before it.

## Phase 3: the UPS logger's heartbeat

A small change in `prsws/pepa-psma-ups-logger`, as its own pull request. The logger touches
`/run/psma-ups-logger/heartbeat` on every turn of its loop, including while NUT has no UPS.
Its `state.json` moves only when a UPS is read, so it had been still since 13 Dec 2026.

**Gate:** deployed on mm2010, and the file keeps moving with no UPS connected.

**Passed 30 Dec 2026.** José merged pull request 1 of that repository and installed it on mm2010. With no
UPS connected the file moved every 10 s, watched for 50 s. It is empty: its own time is the message.
The logger touches it at the end of each finished turn. The logger has 13 tests, 6 of them new.

## Phase 4: watch only, on mm2010

Q5 is answered and its switch is built (§10.43). The names in the repair helper's list were checked
against mm2010.

**Install steps written 30 Dec 2026.** They are in [INSTALL.md](INSTALL.md), with a `psma`
command in `bin/psma`. Its blocks were run as they stand in throwaway containers (Debian 13 with
systemd, Postgres 18): install, check, a stopped Postgres, a restart of the machine, update, and undo.
Two choices made there:

- The operators group is `psma-ops`, a new one. The UPS logger's group can read that logger's password.
- `psma-repair.socket` is installed but stays off until phase 6, so repairs are off in two ways.

**Running since 30 Dec 2026, 12:58.** José ran the steps on mm2010. All seven components answered on the first
pass, the records reach Postgres, and the outside watcher received the first heartbeat at once. Its
emails reach José: a test, and the one that said PSMA was up. Two minutes after the start, the loop used
15 MB of memory.

Still to do in this phase:

- the `psma hands-off` command from José's own login. The first try, on 30 Dec 2026, did not go as
  expected, and the cause is not known yet
- the planned reboot
- the time from restart to first answer. A restart shorter than 3 min leaves no record, because only
  changes of status are recorded, so this needs a measurement of its own
- the gate

The 7 days end on 6 Jan 2027.

Install the loop with repairs and email off: `switched_off = "all"`, and no `mail.to`. It checks,
records, and sends its heartbeat. The moment a repair would have started, and the email that would
have gone out, are written to its log.

Runs for at least 7 days and must include one planned reboot. Measure:

- false silences (target: none)
- time from boot to each component's first answer, to confirm the 10 min grace. After the boot
  of 22 Dec 2026, ha03 took 8 minutes to report itself fully started; its web page may answer
  much earlier, and that is what the probe asks
- time from restart to first answer, to set each settling time
- the loop's own CPU and memory

Then stop the loop on purpose. **Gate:** the outside watcher reaches José within about 4 minutes.

## Phase 5: email on

Repairs stay off (`switched_off = "all"`), so every silence that is not under a hands-off ends in an
email, 3 to 5 minutes after the last answer.

Drills, each under José's eye: freeze one component; freeze three at once; put a hands-off on one
and freeze it; block outgoing mail, then unblock it. `docker pause` is the right tool: the
container is up and does not answer, which is the case §10.33 is about.

**Gate:** each drill produced exactly the emails the design says, and no others.

## Phase 6: repairs on, one component at a time

From least to most consequence, each with one drill before the next is enabled. First enable
`psma-repair.socket`, which is off until then. Replace `"all"` with the list of those still off, and
take one name out at a time:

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
bin/             psma                    (the command)
examples/        resident.toml.example  resident.env.example
tests/           test_decide.py  test_config.py  test_scenarios.py  test_edges.py
                 test_postgres.py  test_failures.py
                 world.py  simulator.py  scenarios/  stand_ins.py  killable_loop.py
docs/            DESIGN.md  PLAN.md  INSTALL.md
```

One pull request per phase or smaller. Nothing goes straight to `main`.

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
| §6 | Repairs off, or the helper out of reach: an alert that claims no repair (§10.43) | 1, 2, 4, 6 |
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

Answered on 30 Dec 2026: Q5, a silent component whose repairs are off becomes Alerted at the moment a
repair would start, and the email says that none was tried (§10.43).

Answered in the rule review of 28 Dec 2026: Q1, the cloud Kuma uses José's own mail server; Q3,
systemd restarts a hung loop after 2 min; Q4, the rules are now marked **[R]** in DESIGN.md.
