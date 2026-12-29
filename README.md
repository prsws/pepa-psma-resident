# pepa-psma-resident

The resident half of the **Pepa Self Monitoring Arm (PSMA)**, the part of
[Pepa](https://ai4aging.org) that watches Pepa itself. It is the always-on loop that will
check whether PSMA's own components answer, restart one that stops, and email a person when
that is not enough. The arm is described in
[Pepa Looks After Itself](https://ai4aging.org/arms/self-monitoring/the-self-monitoring-arm/).

> **Under construction. It does not run yet.** Only the rules and a simulator exist. There is
> nothing to install: no probes, no restarts, no email. It is not a safety system and not a
> medical device.

## Where it stands

| Phase | What | State |
| --- | --- | --- |
| 1 | The rules, with no network, files or database | Done, 28 Dec 2026 |
| 2 | Probes, records, email, heartbeat, the `psma` command, the repair helper | Not started |
| 3 | A heartbeat in the [UPS logger](https://github.com/prsws/pepa-psma-ups-logger) | Not started |
| 4 to 6 | On the real machine: watch only, then email, then repairs one component at a time | Not started |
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
python3 -m unittest discover -t . -s tests -v
```

## What is here

| Path | What |
| --- | --- |
| `psma_resident/decide.py` | Every rule, as one function with no I/O |
| `psma_resident/model.py` | The components and the data the rules work on |
| `psma_resident/config.py` | Reads the settings, and refuses a misspelled one |
| `psma_resident/wording.py` | The words of the emails |
| `examples/resident.toml.example` | Every setting, with its starting value |
| `tests/simulator.py` | Plays a script and prints the timeline |

## Known limits

- Two unrelated failures at the same moment get an email and no repair.
- A component that turns silent more than 90 seconds after several others is treated as a
  separate failure.
- PSMA will run on the machine it watches, so it cannot report that machine's death. A
  heartbeat to a monitor elsewhere is planned for that.

More are in [docs/DESIGN.md](docs/DESIGN.md), section 10.

## License

MIT. See [LICENSE.md](LICENSE.md).
