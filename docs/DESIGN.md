# PSMA resident half: technical design

Status: rules reviewed with José on 28 Dec 2026. Phase 1 of [PLAN.md](PLAN.md), the rules with no I/O,
is built, and José approved its timelines the same day. Phase 2, the edges, was built on
29 Dec 2026; section 12 lists what building it added. The switch for repairs (§10.43) was added on
30 Dec 2026, and José approved the phase that day. Phase 3, the UPS logger's heartbeat, was installed
on mm2010 the same day. The loop has run there since that day too, watch only: repairs and email are off.

This turns the Notion page "PSMA — the resident half: design description (final draft)"
into something that can be coded. That page and §10.28 to §10.43 of "Self-Monitor Design
Exploration" stay the authority. If this file disagrees with them, they win.

Markers: **[D]** comes from the Notion design or from José's answers on 28 Dec 2026. **[R]** was
proposed here and decided by José: in the rule review or at the phase 1 gate, both on 28 Dec 2026, or on
30 Dec 2026 (§10.43).
Anything unmarked is an implementation choice made here, and José can overrule it.

## 1. Shape

One Python process runs on mm2010 as a systemd service, outside Docker **[R]**. Five of the
eight things it may restart are containers, so it must not depend on Docker to run.

```
              /etc/psma-resident/resident.toml  (written by a person)
                          |
 seven components --> [ probes ] --> [ decide ] --> status, handling, actions
                                        |  ^
                        hands-offs, ----+  |
                        repair counts      +-- state.json (local copy, every change)
                                        |
        +---------------+---------------+----------------+
        v               v               v                v
   [ records ]      [ repair ]       [ mail ]       [ heartbeat ]
   Postgres, or     root helper,     outbox,        cloud Uptime Kuma,
   JSONL if it      fixed list       own mailbox    outside mm2010
   fails
```

`decide` is a pure function: (state, probe results, hands-offs, clock) in, (new state, list of
actions) out. It does no I/O. Every rule in sections 4 to 7 of the design lives there, so every
rule can be tested with a fake clock and no servers.

| Choice | Value | Why |
| --- | --- | --- |
| Language | Python 3.13, standard library plus `psycopg2` | Already on mm2010, same as the UPS logger. No build step and no CPU-specific wheels, which the Core 2 Duo needs |
| Settings | TOML, read with `tomllib` | A person writes it; the numbers stay adjustable **[D]** |
| Linux user | `psma-resident`, its own, no login | The UPS logger's user must not gain the right to restart things |
| Database | existing database `psma`, new schema `resident`, new role that can only insert and read | Same append-only rule as `ups` |

## 2. The question put to each component

Checked live on 28 Dec 2026, and the UPS logger's heartbeat on 30 Dec 2026.

| Component | Question | Counts as an answer | What it must not depend on |
| --- | --- | --- | --- |
| ha03 | `GET /manifest.json` on ha03 | 200 | Postgres, NUT, any token |
| ha03-matter | `GET /health` on port 5580 | 200 with a `version` | The Matter strip being reachable |
| llmfm | `GET /status.json` | 200; `probed_at` is the time of the answer | The hosts it watches |
| Postgres | new connection, then `SELECT 1` | the row comes back | – |
| Uptime Kuma | `GET /api/entry-page` | 200 with JSON | Its monitors, its notifications |
| NUT | `VER` on port 3493 | a version line | Any UPS or driver |
| PeaNUT | `GET /api/ping` | `"pong"` | NUT |
| UPS logger | read its heartbeat file | the file's own time is the time of the answer | NUT, any UPS |

- **ha03 and ha03-matter are one component [D].** It answers only when both answer. The record
  says which of the two did not.
- **llmfm's timestamp matters.** Its web server answers from a cache, so a dead refresh thread
  would still return 200. It refreshes every 10 s.
- **A reported time counts from that time [R].** For llmfm and the UPS logger, silence is measured
  from the time they report, not from when PSMA read it. All seven components therefore go silent
  after the same 3 min without real activity.
- **NUT is asked `VER`, not for a UPS.** The CyberPower entry fails on purpose and answers
  `ERR DRIVER-NOT-CONNECTED`; `VER` ignores that, so PSMA has no reason to touch it **[D]**.
- **No Home Assistant token.** PSMA cannot switch an outlet because it holds nothing that could.
- **The logger's heartbeat file lives in `/run/psma-ups-logger/`**, readable by all and cleared by a
  reboot **[R]**. Reading it from the logger's own folder would need the group that can also read
  the logger's database password. PSMA's settings get their own folder for the same reason.
- **The heartbeat file is empty, and is touched at the end of each finished turn** of the logger's
  loop. A logger that crashes on every turn therefore does not look healthy. systemd removes the file
  when the logger stops.
- **A login rejected by Postgres** is a reply, so the status stays Answering and José gets a
  reason 4 email (section 7) **[R]**. Restarting Postgres would not fix a wrong password.

Probes run in parallel, each with a hard deadline, at most one outstanding per component. A
probe that hangs is a missed answer and never delays the loop.

## 3. Timing

All are settings. Values marked [D] are the starting values of §10.30; [R] were decided by José.
A dash marks an implementation choice.

| Setting | Value | Source |
| --- | --- | --- |
| Pass, and question to every component | every 30 s | [R] |
| Probe deadline | 8 s | [R] |
| Silent after | 3 min without an answer (6 questions) | [R] |
| Wait for others before a first repair, or before a "several at once" email | up to 90 s | [R] see section 4 |
| Startup grace after a boot | 10 min | [D] |
| Startup grace when only PSMA restarted | 3 min, the same as "silent after" | [R] |
| Repair attempts | 5 | [D] |
| Components whose repairs are switched off | none; a list, or `"all"` | [R] see section 4 |
| Wait between attempts | 10, 20, 40, 80 s, ceiling 5 min | [D] |
| Settling time after an attempt | 120 s for ha03 and Postgres, 60 s for the rest | [R] see below |
| A restart command with no result counts as finished | after 5 min | – so it cannot block the next attempt |
| Healthy time that restores the attempts | 10 min | [D] |
| Repairs in 24 h that trigger reason 3 | 5 | [D] |
| Reminder | every 24 h | [D] |
| Heartbeat | every 60 s; alarm after 3 missed | [D] |
| systemd restarts a hung loop | after 2 min without a report | [R] |

**Settling time is needed for the back-off to work.** ha03 took 21 s from stop to started on
27 Dec 2026. With only the 10 s wait, PSMA would restart it while it was still starting, five
times in a row, and then report a failure it had caused. The wait therefore starts after the
settling time ends.

**Time to an alert** for a component that never comes back is about 17 minutes for ha03 and
Postgres, and about 12 for the others, when restart commands return at once. Every second a command
takes is added five times. A frozen container makes Docker wait out its time limit on each attempt:
about 24 minutes for ha03 (60 s + 30 s), 22 for Postgres, and 14 for Uptime Kuma and PeaNUT. These come
from the simulator; phase 4 measures the real ones. The wait for others can add up to 90 s, and a
Postgres that is replaying its log up to 10 min.

## 4. Rules, where the design needed one more detail

**Several at once [D], with staggered failures [R].** Components that die together do not cross
3 min at the same instant. Before the first repair attempt, PSMA looks at the others: if any has
missed its latest question, it waits until that one answers or turns silent, but 90 s at most.
Without this, a Docker failure would usually start with a pointless repair. Because 90 s is shorter
than the 3 min it takes to turn silent, some staggered failures still start with one.

**Late ones join the "several at once" email [R]** (§10.41). Decided at the phase 1 gate.
When several are silent, PSMA looks at the others in the same way: if any has missed its latest
question, the email waits until that one answers or turns silent, but 90 s at most. Whatever is
silent by then is in the one email, and no new repair starts meanwhile. Without this, a component
that turned silent 30 s after the email counted as alone, and got five pointless repairs and an
email of its own. One that turns silent after the 90 s still does. During the wait the handling reads
Repairing although no repair starts, because Alerted means the email has gone out.

**Who counts toward "several" [D].** Silent, not Alerted, not under a hands-off, not Waiting.

**Second component goes silent mid-repair [D].** Both become Alerted, with one email, after the
same wait for late ones. A restart command already running is left to finish; no new one starts.

**After a hands-off ends [R].** All five attempts are restored, including for a component that was
Alerted before it. Otherwise "repaired like any other" could not happen.

**Ending or extending a hands-off early [R]** (§10.42). A new entry, with its own reason and end time,
replaces the old one for the same scope. Nothing is edited. Ending the one on a component leaves
one on all of PSMA in force.

**A hands-off and reason 4.** "No emails for what it covers" is read literally: one on all of PSMA also
holds back reason 4 emails, and one on Postgres holds back the email about a rejected login. A
problem that is still there when the hands-off ends is emailed then.

**PSMA itself restarts [R].** Handling, attempts, hands-offs and unsent mail come back from the
local copy, so an Alerted component does not cause a second email. Status starts at Waiting.

**Repairs that cannot happen [R]** (§10.43). Two cases, one rule: at the moment a repair would start,
the component becomes Alerted instead, with a reason 1 email that says why.

- *Switched off* for that component in the settings: "Repairs were switched off for it, so none was
  tried." The switch is per component, because phase 6 turns repairs on one at a time.
- *The helper cannot be reached*, as when a person has stopped its socket. The attempt is given back,
  not counted, and the email says that the helper could not be reached.

It is the attempt limit reached with nothing left to try, so there is no new status, handling or reason.
Everything before that moment is unchanged: the wait for others, so that several at once is still one
email, and the hold while Postgres replays its log. Attempts made earlier in the outage are still told.
With repairs off, the alert goes out 3 to 4.5 minutes after the last answer, plus up to one pass.
Switching repairs on does not repair a component that is already Alerted; it must answer first.

**What reason 3 counts [R].** Outages that PSMA fixed. One outage counts once, however many
attempts it took, and only when the component answers again. An outage that was never fixed is
reason 1, so one outage cannot send two emails. The email is sent at most once per component per
24 h, and repairs continue **[D]**.

**Postgres still starting up [R].** After a crash Postgres refuses connections with "starting
up" while it replays its log. Status is still silent, but PSMA holds the repair for up to
10 minutes, because a restart would begin the replay again.

**Going silent again after an alert [R].** The first "it's back" is sent at once. If the component
is alerted again within 10 min of that, José gets one "silent again" email, and the next "it's
back" waits until it has been healthy for 10 min. Changes in between are recorded, not emailed.
Daily reminders continue. Without this, a component going up and down would send two emails each
time.

**Grouping mail [R].** One reminder per alert, listing what is still silent. Components that come
back in the same pass share one "it's back" email.

## 5. Repair

The loop runs without root and without Docker access, because membership of the `docker` group
amounts to root. A separate helper does the restart:

- `psma-repair.socket`, a local socket only `psma-resident` can open, starts
  `psma-repair@.service` as root for one request.
- A request is a component name and nothing else. The helper holds a fixed list in a root-owned
  file and runs only those commands.
- The reply is exit code, duration and the last lines of output, which go in the repair record.
- `systemctl stop psma-repair.socket` turns off all repairs at once while watching continues. The next
  component to go silent is then an alert, not five attempts (section 4).

polkit is not installed on mm2010, and sudo would mean giving up `NoNewPrivileges`; the socket
avoids both.

| Component | Command |
| --- | --- |
| ha03 | `docker restart -t 60 ha03`, then `docker restart -t 30 ha03-matter` |
| Postgres | `docker restart -t 60 psma-pg` |
| Uptime Kuma, PeaNUT | `docker restart -t 30 …` |
| NUT | `systemctl restart nut-server` only, never `nut.target` or the driver |
| llmfm, UPS logger | `systemctl restart …` |

ha03 always takes ha03-matter with it: ha03-matter shares ha03's network and is cut off when
ha03 restarts alone (seen 27 Dec 2026). For systemd units the helper clears a failed state first.

## 6. Records and the local copy

Append-only tables in schema `resident`, each row with a random `rec_id`:

| Table | One row per |
| --- | --- |
| `run` | start, clean stop, or gap in PSMA's own running |
| `status_change` | status change, with the fact behind it |
| `handling_change` | handling change, with its reason |
| `repair` | attempt started, attempt finished. Separate from hands-offs **[D]** |
| `hands_off` | entry: scope, reason, who, start, end, which entry it replaces |
| `alert` | email queued, email sent |

Single answers are not stored, only changes, so the tables stay small.

**Writing [D].** Records go to Postgres. If a write fails or takes over 10 s, that record and
the ones after it go to `records.jsonl`. When Postgres is back they are inserted in order,
`rec_id` removes duplicates, and the file is emptied after the commit.

**A record Postgres refuses for another reason [R]** (bad value, missing table) moves to
`records-rejected.jsonl` with the error, so it cannot block the queue. `psma status`
shows how many were set aside. The UPS logger lists this as a known limit.

**Local copy [D].** `state.json` is replaced atomically on every change, before any action is
taken. It holds status, handling, attempts, hands-offs, unsent mail, and records Postgres has
not yet confirmed **[R]**. That last part covers a power cut in the seconds before a write is
confirmed. It is bounded and clears itself, so it is not the endless bucket §10.39 rejects.

A full or read-only disk must not stop the loop: it carries on in memory and sends a reason 4
email **[R]**.

## 7. Alerts

- Sent by SMTP submission with TLS from a new mailbox used only by PSMA **[D]**.
- Facts only: component, silent since, attempts, what was tried. No personal data.
- Unsent mail waits in the local copy and goes out in order, carrying its original time **[D]**.
- Reasons: (1) repair limit, (2) several at once, (3) too many repairs in a day, (4) PSMA cannot
  save its records or state properly **[R]**: disk full, disk read-only, or its database login
  rejected. Reason 4 is sent at most once per problem per 24 h. Postgres being down is not
  reason 4; the JSONL file covers it.
- Follow-ups: daily reminder, "it's back", "silent again".

Example:

```
Subject: [PSMA] ha03 silent since 10:42, 5 repairs tried
ha03 last answered 28 Dec 10:42. ha03-matter answered until 10:43.
Repairs: 10:45, 10:47, 10:49, 10:52, 10:56. None brought it back.
PSMA has stopped repairing it and keeps checking.
```

## 8. Hands-off

A command on mm2010 **[D]**. It needs no Postgres, no ha03 and no running loop:

```
psma hands-off ha03 --for 2h --reason "matter update"
psma hands-off all --until "2026-12-30 18:00" --reason "moving the rack"
psma hands-off --list
psma hands-off ha03 --end-now --reason "finished early"
psma status
```

It refuses an entry without a reason or an end, or with an end in the past. The entry is a file
in a local folder that only root and a small operators group can write (not the group that may
request repairs); the loop picks it up on its next pass and the command prints when it has. If
the loop is down, it says so, and the entry applies as soon as the loop starts.

## 9. Proving it is alive

- The heartbeat is sent by the loop itself, at the end of a finished pass, never by a separate
  thread. A stuck loop therefore stops sending.
- It goes to a push monitor on the cloud Uptime Kuma: 60 s interval, alarm after 3 missed.
- A failed heartbeat never delays the next pass.
- systemd restarts the loop if it exits, or stops reporting for 2 minutes **[R]**. A simple hang
  should then be fixed before the outside watcher alarms at about 3 minutes. It does not replace
  the watcher.

**One gap today, blocking.** The cloud Kuma has no notification channel, so it would see silence
and tell nobody. José chose his own mail server for it **[R]**. The cost is in section 10.

The heartbeat also stops when the house loses internet. The watcher cannot tell that apart from
a dead loop, and its message should say so.

## 10. Known limits, accepted

- Two unrelated failures at the same moment get an email and no repair (§10.34).
- PSMA restarts something José stopped on purpose if there is no hands-off (§10.35).
- PSMA repairs itself on the machine that may be failing (§10.31).
- Postgres frozen but still accepting connections also stalls the UPS logger, so two components
  go silent: one email, no repair.
- The cloud Kuma's alarm and PSMA's email both use José's mail server. If that server is down,
  neither can reach him (rule review, 28 Dec 2026).
- systemd and Docker restart crashed components on their own, usually before 3 min. PSMA does not
  see those restarts, so a component that crashes and recovers quickly is not counted.

## 11. Changes to the Notion design

José decided the first four on 28 Dec 2026: the first two and the fourth in the rule review, the third
at the phase 1 gate. The last is from 30 Dec 2026. They are entered as §10.40 to §10.43 of
"Self-Monitor Design Exploration", and the final draft was corrected to match.

| Earlier entry | Change |
| --- | --- |
| §10.37: three reasons for an alert, "complete list" | A fourth: PSMA cannot save its records or state properly |
| §10.36: "it's back" is sent when the component answers | Still so the first time. If it is alerted again within 10 min: one "silent again" email, and the next "it's back" waits for 10 healthy minutes |
| §10.34: several at once get one email | The email waits up to 90 s so that late components can join it |
| §10.35: a hands-off lasts until its end time | A newer entry can end it early or extend it |
| §10.32: an alert when the repair limit is reached | Also when repairs are switched off or the helper cannot be reached: at once, saying that none was tried (§10.43, 30 Dec 2026) |

## 12. Added while building phase 2

Implementation choices, made on 29 Dec 2026 where the design left something open. José can overrule
any of them.

**The loop**

- Each pass asks, decides, saves `state.json`, then acts. Probes, repairs, email and records each
  have their own thread and time limit; only the loop changes the state. When a thread finishes
  something, the loop wakes up and saves that at once, without waiting for the next pass.
- "After a boot" means that the machine has been up for less than the startup grace (10 min).
- A gap is recorded when more than three passes were missed. The record says whether there was a
  clean stop and whether the machine restarted.
- The heartbeat is started only by the loop, at the end of a finished pass, and gets 5 s. That one
  request runs beside the loop, because looking up a name has no time limit of its own.

**A crash between saving and acting**

- *Repair.* The helper leaves a mark in `/run/psma-repair/` when a command starts and when it ends.
  After a crash the loop reads it. The command ended: its result counts. Still running: the attempt
  counts, as in section 4. No mark: the command never ran, so the attempt is given back and the rules
  decide again. It is not simply sent again, because a hands-off may have been entered since.
- *Email.* It stays in `state.json` until the mail server has taken it. A crash in the instant between
  the server's "taken" and the save sends it twice, with the same Message-ID. SMTP offers no way to
  close that; the other order could lose an alert.
- *Records.* They stay in `state.json` until they are in Postgres or in `records.jsonl`.

**Questions**

- The Postgres probe also counts "in recovery mode" and "not yet accepting connections" as starting
  up. "Too many clients" and "shutting down" are silence.
- A rejected login includes a missing role or database, and a missing access rule.
- The UPS logger's heartbeat: the file's own time, decided in phase 3. The probe also accepts a time
  written in the file, which the logger does not use.
- No redirects are followed and no proxy is used, so the reply is the component's own.

**Email**

- Off until `mail.to` is set. Then the log shows what would have gone out, and the record says
  "email is off". PSMA refuses to send without TLS or to a server whose certificate it cannot check.
- After a failure it waits 60, 120, 240 s, then 5 min between tries. After a rejected password it waits
  5 min from the start, so that the mail server does not ban this machine.
- An email that the server keeps refusing holds back the ones after it. `psma status` shows how many
  wait.

**Records and disk**

- A disk error that is neither "full" nor "read-only" (no permission, a failing disk) is reported as
  "read-only". The log has the exact error.
- A line of `records.jsonl` cut by a power failure is moved to `records-rejected.jsonl`. Its record is
  normally still in `state.json`, so it is not lost.
- An unreadable `state.json` is kept under another name and PSMA starts without it. Hands-offs come
  back from their own files. Handling, attempts and unsent email do not.

**Files and rights**

- Passwords, the database login and the heartbeat address are in `resident.env`. `resident.toml` and
  `state.json` hold no secret and can be read by any local user, so `psma` works without root.
- Hands-off entries are in `/var/lib/psma-hands-off`, outside PSMA's own folder, so that the loop
  cannot write there.
- The helper reads a request that is too long to its end, up to 64 KiB and 5 s, and then refuses it.
  Linux resets a socket that is closed with something unread in it, so the refusal would be lost.
- `psma-resident.service` does not pull in `psma-repair.socket`. If it did, restarting the loop would
  switch repairs back on after a person had stopped the socket.

**The switch for repairs** (§10.43, built 30 Dec 2026)

- `repair.switched_off` is a list of components, or `"all"`. An unknown name is refused, so a typing
  mistake cannot leave a repair on. It is empty by default; phase 4 starts with `"all"`.
- Settings are read only at the start, so changing it takes a restart of the loop.
- "Cannot be reached" means that the connection to the helper's socket failed, so nothing can have run.
  If the connection was made and then lost, a command may have run, and the attempt counts as before.
- `psma status` and the log say which components have their repairs switched off.
- In watch only, the log line `Alerted (repairs are switched off for it)` marks the moment a repair would
  have started. PSMA does not act out the other four attempts: it cannot know whether they would work.
