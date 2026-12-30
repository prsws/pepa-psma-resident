# pepa-psma-resident

The resident half of the **Pepa Self Monitoring Arm (PSMA)**, the part of
[Pepa](https://ai4aging.org) that watches Pepa itself. It is the always-on loop that will
check whether PSMA's own components answer, restart one that stops, and email a person when
that is not enough. The arm is described in
[Pepa Looks After Itself](https://ai4aging.org/arms/self-monitoring/the-self-monitoring-arm/).

> **Under construction. Do not install it yet.** It has run on one real machine since 30 Dec 2026,
> and there it only watches. Its email and its repairs have been tested only against stand-ins. It is
> not a safety system and not a medical device.

## Where it stands

| Phase | What | State |
| --- | --- | --- |
| 1 | The rules, with no network, files or database | Done, 28 Dec 2026 |
| 2 | Probes, records, email, heartbeat, the `psma` command, the repair helper | Done, 30 Dec 2026 |
| 3 | A heartbeat in the [UPS logger](https://github.com/prsws/pepa-psma-ups-logger) | Done, 30 Dec 2026 |
| 4 | On the real machine, watch only | Running since 30 Dec 2026, for at least 7 days |
| 5 and 6 | On the real machine: email, then repairs one component at a time | Not started |
| 7 | Install steps and a runbook | Not started |

Each phase ends at a gate that a person has to approve. The details are in
[docs/PLAN.md](docs/PLAN.md).

## What it watches

Seven components, all on one machine: Home Assistant with its Matter server (one component,
restarted together), LLM Fleet Monitor, PostgreSQL, Uptime Kuma,
[Network UPS Tools](https://networkupstools.org/), PeaNUT and the UPS logger.

**Alive means it answers,** not only that it is running. Each one is asked something it can
answer by itself, so one failure does not look like several.

## The rules in short

These are the starting values. All of them are settings.

- **Silent** means no answer for 3 minutes. The question is asked every 30 seconds.
- **One silent component is repaired:** up to 5 attempts, with a longer wait after each.
- **Several silent at once are not repaired.** The cause is probably underneath them, so
  there is one email instead.
- **An alert has one of four reasons:** the repairs did not help, several components are
  silent, one needed 5 repairs in a day, or PSMA cannot save its own records.
- **Repairs can be switched off,** for one component or for all. Then a silent component means an
  email at once, which says that no repair was tried.
- **After an alert:** a daily reminder while it stays silent, and an "it's back" when it answers.
- **Hands-off:** before planned work, a person tells PSMA to leave a component alone, with a
  reason and a required end time. No repairs and no emails until then.
- **It states facts and does not judge.** It uses no AI model, and it acts on nothing outside
  its own components.

The full rules, and the reasons for them, are in [docs/DESIGN.md](docs/DESIGN.md).

## Try the simulator

It needs Python 3.11 or newer and nothing else. It runs on a made-up machine with a fake
clock, so it contacts nothing and restarts nothing.

```sh
python3 -m tests.simulator tests/scenarios/01-one-repair-works.txt
```

```txt
One component goes silent and the first repair works

-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
> 10:30:00  event    from now on a restart of ha03 works in 25s
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:42:00  event    ha03 stops answering
  10:45:00  status   ha03: Answering -> Silent (last answered 28 Dec 10:42; ha03: no answer within 8 s)
  10:45:00  handling ha03: Normal -> Repairing (it is silent)
  10:45:00  repair   ha03: attempt 1 starts
  10:45:30  repair   ha03: attempt 1 finished, exit 0
  10:46:00  status   ha03: Silent -> Answering (answered)
  10:46:00  handling ha03: Repairing -> Normal (it answers)
  11:15:00  end      0 emails, 1 repair; everything Answering/Normal
```

`mm2010` is the machine and `ha03` is Home Assistant on it. All the scenarios and what PSMA does
in each are in [TIMELINES.md](tests/scenarios/TIMELINES.md). To write your own, see
[tests/scenarios/README.md](tests/scenarios/README.md).

## Tests

```sh
python3 -m unittest discover -t . -s tests
```

About a minute, on Python 3.11 or newer. They need `psycopg2` (`pip install psycopg2-binary`),
`openssl`, and Docker running: they start one throwaway Postgres 18 container and remove it at the
end. Nothing outside the computer is contacted and no email is sent. If Docker or `psycopg2` is
missing they fail and say so; `PSMA_SKIP_DOCKER=1` leaves those tests out on purpose.

## What is here

| Path | What |
| --- | --- |
| `psma_resident/decide.py` | Every rule, as one function with no I/O |
| `psma_resident/model.py` | The components and the data the rules work on |
| `psma_resident/config.py` | Reads the settings, and refuses a misspelled one |
| `psma_resident/wording.py` | The words of the emails |
| `psma_resident/loop.py` | The always-on loop: ask, decide, save, act |
| `psma_resident/probes.py` | The question put to each component |
| `psma_resident/state.py` | The local copy, `state.json` |
| `psma_resident/records.py` | Records into Postgres, or into a file while Postgres fails |
| `psma_resident/mail.py`, `heartbeat.py` | Email, and the sign of life to a monitor elsewhere |
| `psma_resident/handsoff.py`, `cli.py` | Hands-off entries, and the `psma` command |
| `bin/psma` | What makes `psma` a command on the machine |
| `repair/psma_repair.py` | The only part that runs as root: a fixed list of restarts |
| `sql/schema.sql`, `systemd/` | The tables and the units, for phase 4 |
| `docs/INSTALL.md` | How to install it for phase 4, check it, update it and undo it |
| `examples/` | Every setting with its starting value, and the file for the passwords |
| `tests/simulator.py` | Plays a script and prints the timeline |
| `tests/stand_ins.py` | A make-believe machine: seven components, a mail server, Postgres |

## Known limits

- Two unrelated failures at the same moment get an email and no repair.
- A component that turns silent more than 90 seconds after several others is treated as a
  separate failure.
- PSMA will run on the machine it watches, so it cannot report that machine's death. Its
  heartbeat goes to a monitor elsewhere for that.
- If PSMA is killed in the instant after the mail server takes an email and before that is saved,
  the email is sent twice, with the same Message-ID.

More are in [docs/DESIGN.md](docs/DESIGN.md), section 10.

## License

MIT. See [LICENSE.md](LICENSE.md).
