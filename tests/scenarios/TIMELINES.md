# Simulator timelines

Written by `python3 -m tests.simulator --write`. Do not edit: a test compares this file
with what the rules do now. Lines with `>` are what the script made happen; the rest is
PSMA. PSMA looks every 30 s, so it notices an event on the next pass.

## 01. One component goes silent and the first repair works

Script: [01-one-repair-works.txt](01-one-repair-works.txt)

```txt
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

## 02. One component never comes back; a person fixes it the next afternoon

Script: [02-never-comes-back.txt](02-never-comes-back.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:42:00  event    ha03 stops answering
> 10:43:00  event    ha03-matter stops answering
  10:45:00  status   ha03: Answering -> Silent (last answered 28 Dec 10:42; ha03: no answer within 8 s; ha03-matter: no answer within 8 s)
  10:45:00  handling ha03: Normal -> Repairing (it is silent)
  10:45:00  repair   ha03: attempt 1 starts
  10:45:30  repair   ha03: attempt 1 finished, exit 0
  10:47:30  repair   ha03: attempt 2 starts
  10:48:00  repair   ha03: attempt 2 finished, exit 0
  10:50:30  repair   ha03: attempt 3 starts
  10:51:00  repair   ha03: attempt 3 finished, exit 0
  10:53:30  repair   ha03: attempt 4 starts
  10:54:00  repair   ha03: attempt 4 finished, exit 0
  10:57:30  repair   ha03: attempt 5 starts
  10:58:00  repair   ha03: attempt 5 finished, exit 0
  11:00:00  handling ha03: Repairing -> Alerted (the repair limit is reached)
  11:00:00  EMAIL    [PSMA] ha03 silent since 10:42, 5 repairs tried  <reason 1: repair limit>
                        | ha03 last answered 28 Dec 10:42. ha03-matter answered until 10:43.
                        | Repairs: 10:45, 10:47, 10:50, 10:53, 10:57. None brought it back.
                        | PSMA has stopped repairing it and keeps checking.
-- 29 Dec --
  11:00:00  EMAIL    [PSMA] Still silent: ha03  <daily reminder>
                        | ha03 last answered 28 Dec 10:42. ha03-matter answered until 28 Dec 10:43.
                        | Repairs on 28 Dec: 10:45, 10:47, 10:50, 10:53, 10:57. None brought it back.
                        | PSMA is not repairing and keeps checking. Next reminder in 24 h.
> 14:05:00  event    ha03 and ha03-matter answer again
  14:05:30  status   ha03: Silent -> Answering (answered)
  14:05:30  handling ha03: Alerted -> Normal (it answers)
  14:05:30  EMAIL    [PSMA] ha03 is back  <it's back>
                        | ha03 has answered since 29 Dec 14:05. It had been silent since 28 Dec 10:42.
  14:30:00  end      3 emails, 5 repairs; everything Answering/Normal
```

## 03. Docker dies: five containers stop within half a minute

Script: [03-docker-dies.txt](03-docker-dies.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:42:00  event    ha03, ha03-matter and postgres stop answering
> 10:42:20  event    uptime-kuma stops answering
> 10:42:40  event    peanut stops answering
  10:45:00  status   ha03: Answering -> Silent (last answered 28 Dec 10:42; ha03: no answer within 8 s; ha03-matter: no answer within 8 s)
  10:45:00  status   postgres: Answering -> Silent (last answered 28 Dec 10:42; postgres: no answer within 8 s)
  10:45:00  status   uptime-kuma: Answering -> Silent (last answered 28 Dec 10:42; uptime-kuma: no answer within 8 s)
  10:45:00  handling ha03, postgres, uptime-kuma: Normal -> Repairing (it is silent)
  10:45:30  status   peanut: Answering -> Silent (last answered 28 Dec 10:42; peanut: no answer within 8 s)
  10:45:30  handling ha03, postgres, uptime-kuma: Repairing -> Alerted (several components are silent at once)
  10:45:30  handling peanut: Normal -> Alerted (several components are silent at once)
  10:45:30  EMAIL    [PSMA] 4 components silent at once: ha03, postgres, uptime-kuma, peanut  <reason 2: several at once>
                        | ha03 last answered 28 Dec 10:42. ha03-matter answered until 10:42.
                        | postgres last answered 28 Dec 10:42.
                        | uptime-kuma last answered 28 Dec 10:42.
                        | peanut last answered 28 Dec 10:42.
                        | PSMA does not repair several at once. It keeps checking them.
> 11:20:00  event    ha03, ha03-matter, postgres and uptime-kuma answer again
  11:20:30  status   ha03, postgres, uptime-kuma: Silent -> Answering (answered)
  11:20:30  handling ha03, postgres, uptime-kuma: Alerted -> Normal (it answers)
  11:20:30  EMAIL    [PSMA] ha03, postgres, uptime-kuma are back  <it's back>
                        | ha03 has answered since 28 Dec 11:20. It had been silent since 28 Dec 10:42.
                        | postgres has answered since 28 Dec 11:20. It had been silent since 28 Dec 10:42.
                        | uptime-kuma has answered since 28 Dec 11:20. It had been silent since 28 Dec 10:42.
                        | Still silent: peanut.
> 11:24:00  event    peanut answers again
  11:24:30  status   peanut: Silent -> Answering (answered)
  11:24:30  handling peanut: Alerted -> Normal (it answers)
  11:24:30  EMAIL    [PSMA] peanut is back  <it's back>
                        | peanut has answered since 28 Dec 11:24. It had been silent since 28 Dec 10:42.
  11:45:00  end      3 emails, 0 repairs; everything Answering/Normal
```

## 04. A second component goes silent while the first is being repaired

Script: [04-second-during-repair.txt](04-second-during-repair.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:42:00  event    nut stops answering
  10:45:00  status   nut: Answering -> Silent (last answered 28 Dec 10:42; nut: no answer within 8 s)
  10:45:00  handling nut: Normal -> Repairing (it is silent)
  10:45:00  repair   nut: attempt 1 starts
  10:45:30  repair   nut: attempt 1 finished, exit 0
> 10:46:00  event    llmfm keeps replying but its time stops
  10:46:30  repair   nut: attempt 2 starts
  10:47:00  repair   nut: attempt 2 finished, exit 0
  10:48:30  repair   nut: attempt 3 starts
  10:49:00  repair   nut: attempt 3 finished, exit 0
  10:49:00  status   llmfm: Answering -> Silent (last answered 28 Dec 10:46; llmfm: the time it reports is 28 Dec 10:46)
  10:49:00  handling llmfm: Normal -> Alerted (several components are silent at once)
  10:49:00  handling nut: Repairing -> Alerted (several components are silent at once)
  10:49:00  EMAIL    [PSMA] 2 components silent at once: llmfm, nut  <reason 2: several at once>
                        | llmfm last answered 28 Dec 10:46.
                        | nut last answered 28 Dec 10:42.
                        | Repairs: 10:45, 10:46, 10:48. None brought it back.
                        | PSMA does not repair several at once. It keeps checking them.
> 11:10:00  event    nut and llmfm answer again
  11:10:30  status   llmfm, nut: Silent -> Answering (answered)
  11:10:30  handling llmfm, nut: Alerted -> Normal (it answers)
  11:10:30  EMAIL    [PSMA] llmfm, nut are back  <it's back>
                        | llmfm has answered since 28 Dec 11:10. It had been silent since 28 Dec 10:46.
                        | nut has answered since 28 Dec 11:10. It had been silent since 28 Dec 10:42.
  11:30:00  end      2 emails, 3 repairs; everything Answering/Normal
```

## 05. Planned work on Postgres with a hands-off, ended early while it is still down

Script: [05-hands-off-ends-early.txt](05-hands-off-ends-early.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
> 10:30:00  event    from now on a restart of postgres works in 10s
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:40:00  event    hands-off on postgres for 2h: moving the data folder
  10:40:30  record   hands-off on postgres until 28 Dec 12:40: moving the data folder
  10:40:30  handling postgres: Normal -> Hands-off (hands-off by jose: moving the data folder)
> 10:42:00  event    postgres stops answering (connection refused)
  10:45:00  status   postgres: Answering -> Silent (last answered 28 Dec 10:42; postgres: connection refused)
> 11:15:00  event    hands-off on postgres ended early: finished early
  11:15:30  record   hands-off on postgres until 28 Dec 11:15: finished early
  11:15:30  handling postgres: Hands-off -> Repairing (it is silent)
  11:15:30  repair   postgres: attempt 1 starts
  11:16:00  repair   postgres: attempt 1 finished, exit 0
  11:16:00  status   postgres: Silent -> Answering (answered)
  11:16:00  handling postgres: Repairing -> Normal (it answers)
  11:40:00  end      0 emails, 1 repair; everything Answering/Normal
```

## 06. José answers an alert with a hands-off, and it runs out before the fix

Script: [06-hands-off-after-alert.txt](06-hands-off-after-alert.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:42:00  event    peanut stops answering
  10:45:00  status   peanut: Answering -> Silent (last answered 28 Dec 10:42; peanut: no answer within 8 s)
  10:45:00  handling peanut: Normal -> Repairing (it is silent)
  10:45:00  repair   peanut: attempt 1 starts
  10:45:30  repair   peanut: attempt 1 finished, exit 0
  10:46:30  repair   peanut: attempt 2 starts
  10:47:00  repair   peanut: attempt 2 finished, exit 0
  10:48:30  repair   peanut: attempt 3 starts
  10:49:00  repair   peanut: attempt 3 finished, exit 0
  10:50:30  repair   peanut: attempt 4 starts
  10:51:00  repair   peanut: attempt 4 finished, exit 0
  10:53:30  repair   peanut: attempt 5 starts
  10:54:00  repair   peanut: attempt 5 finished, exit 0
  10:55:00  handling peanut: Repairing -> Alerted (the repair limit is reached)
  10:55:00  EMAIL    [PSMA] peanut silent since 10:42, 5 repairs tried  <reason 1: repair limit>
                        | peanut last answered 28 Dec 10:42.
                        | Repairs: 10:45, 10:46, 10:48, 10:50, 10:53. None brought it back.
                        | PSMA has stopped repairing it and keeps checking.
> 11:10:00  event    hands-off on peanut for 1h: looking at it
  11:10:30  record   hands-off on peanut until 28 Dec 12:10: looking at it
  11:10:30  handling peanut: Alerted -> Hands-off (hands-off by jose: looking at it)
  12:10:00  handling peanut: Hands-off -> Repairing (it is silent)
  12:10:00  repair   peanut: attempt 1 starts
  12:10:30  repair   peanut: attempt 1 finished, exit 0
  12:11:30  repair   peanut: attempt 2 starts
  12:12:00  repair   peanut: attempt 2 finished, exit 0
  12:13:30  repair   peanut: attempt 3 starts
  12:14:00  repair   peanut: attempt 3 finished, exit 0
  12:15:30  repair   peanut: attempt 4 starts
  12:16:00  repair   peanut: attempt 4 finished, exit 0
  12:18:30  repair   peanut: attempt 5 starts
  12:19:00  repair   peanut: attempt 5 finished, exit 0
  12:20:00  handling peanut: Repairing -> Alerted (the repair limit is reached)
  12:20:00  EMAIL    [PSMA] peanut silent since 10:42, 5 repairs tried  <reason 1: repair limit>
                        | peanut last answered 28 Dec 10:42.
                        | Repairs: 12:10, 12:11, 12:13, 12:15, 12:18. None brought it back.
                        | PSMA has stopped repairing it and keeps checking.
  12:20:00  end      2 emails, 10 repairs; peanut Silent/Alerted
```

## 07. A component fails five times in a day and every repair works

Script: [07-five-outages-in-a-day.txt](07-five-outages-in-a-day.txt)

```txt
-- 28 Dec --
  10:00:00  psma     starts, mm2010 was already up
> 10:00:00  event    from now on a restart of llmfm works in 5s
  10:00:00  status   all seven: Waiting -> Answering (answered)
> 10:30:00  event    llmfm keeps replying but its time stops
  10:33:00  status   llmfm: Answering -> Silent (last answered 28 Dec 10:30; llmfm: the time it reports is 28 Dec 10:30)
  10:33:00  handling llmfm: Normal -> Repairing (it is silent)
  10:33:00  repair   llmfm: attempt 1 starts
  10:33:30  repair   llmfm: attempt 1 finished, exit 0
  10:33:30  status   llmfm: Silent -> Answering (answered)
  10:33:30  handling llmfm: Repairing -> Normal (it answers)
> 12:30:00  event    llmfm stops answering
  12:33:00  status   llmfm: Answering -> Silent (last answered 28 Dec 12:30; llmfm: no answer within 8 s)
  12:33:00  handling llmfm: Normal -> Repairing (it is silent)
  12:33:00  repair   llmfm: attempt 1 starts
  12:33:30  repair   llmfm: attempt 1 finished, exit 0
  12:33:30  status   llmfm: Silent -> Answering (answered)
  12:33:30  handling llmfm: Repairing -> Normal (it answers)
> 14:30:00  event    llmfm stops answering
  14:33:00  status   llmfm: Answering -> Silent (last answered 28 Dec 14:30; llmfm: no answer within 8 s)
  14:33:00  handling llmfm: Normal -> Repairing (it is silent)
  14:33:00  repair   llmfm: attempt 1 starts
  14:33:30  repair   llmfm: attempt 1 finished, exit 0
  14:33:30  status   llmfm: Silent -> Answering (answered)
  14:33:30  handling llmfm: Repairing -> Normal (it answers)
> 16:30:00  event    llmfm stops answering
  16:33:00  status   llmfm: Answering -> Silent (last answered 28 Dec 16:30; llmfm: no answer within 8 s)
  16:33:00  handling llmfm: Normal -> Repairing (it is silent)
  16:33:00  repair   llmfm: attempt 1 starts
  16:33:30  repair   llmfm: attempt 1 finished, exit 0
  16:33:30  status   llmfm: Silent -> Answering (answered)
  16:33:30  handling llmfm: Repairing -> Normal (it answers)
> 18:30:00  event    llmfm stops answering
  18:33:00  status   llmfm: Answering -> Silent (last answered 28 Dec 18:30; llmfm: no answer within 8 s)
  18:33:00  handling llmfm: Normal -> Repairing (it is silent)
  18:33:00  repair   llmfm: attempt 1 starts
  18:33:30  repair   llmfm: attempt 1 finished, exit 0
  18:33:30  status   llmfm: Silent -> Answering (answered)
  18:33:30  handling llmfm: Repairing -> Normal (it answers)
  18:33:30  EMAIL    [PSMA] llmfm repaired 5 times in 24 h  <reason 3: too many repairs in a day>
                        | llmfm went silent and was brought back 5 times in the last 24 h.
                        | Back at: 10:33, 12:33, 14:33, 16:33, 18:33.
                        | Each repair worked, so PSMA keeps repairing it.
> 20:30:00  event    llmfm stops answering
  20:33:00  status   llmfm: Answering -> Silent (last answered 28 Dec 20:30; llmfm: no answer within 8 s)
  20:33:00  handling llmfm: Normal -> Repairing (it is silent)
  20:33:00  repair   llmfm: attempt 1 starts
  20:33:30  repair   llmfm: attempt 1 finished, exit 0
  20:33:30  status   llmfm: Silent -> Answering (answered)
  20:33:30  handling llmfm: Repairing -> Normal (it answers)
  21:00:00  end      1 email, 6 repairs; everything Answering/Normal
```

## 08. Up and down after an alert: "it's back", "silent again", then quiet until it is healthy

Script: [08-up-and-down-after-alert.txt](08-up-and-down-after-alert.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:42:00  event    nut stops answering
  10:45:00  status   nut: Answering -> Silent (last answered 28 Dec 10:42; nut: no answer within 8 s)
  10:45:00  handling nut: Normal -> Repairing (it is silent)
  10:45:00  repair   nut: attempt 1 starts
  10:45:30  repair   nut: attempt 1 finished, exit 0
  10:46:30  repair   nut: attempt 2 starts
  10:47:00  repair   nut: attempt 2 finished, exit 0
  10:48:30  repair   nut: attempt 3 starts
  10:49:00  repair   nut: attempt 3 finished, exit 0
  10:50:30  repair   nut: attempt 4 starts
  10:51:00  repair   nut: attempt 4 finished, exit 0
  10:53:30  repair   nut: attempt 5 starts
  10:54:00  repair   nut: attempt 5 finished, exit 0
  10:55:00  handling nut: Repairing -> Alerted (the repair limit is reached)
  10:55:00  EMAIL    [PSMA] nut silent since 10:42, 5 repairs tried  <reason 1: repair limit>
                        | nut last answered 28 Dec 10:42.
                        | Repairs: 10:45, 10:46, 10:48, 10:50, 10:53. None brought it back.
                        | PSMA has stopped repairing it and keeps checking.
> 11:00:00  event    nut answers again
  11:00:30  status   nut: Silent -> Answering (answered)
  11:00:30  handling nut: Alerted -> Normal (it answers)
  11:00:30  EMAIL    [PSMA] nut is back  <it's back>
                        | nut has answered since 28 Dec 11:00. It had been silent since 28 Dec 10:42.
> 11:02:00  event    nut stops answering
  11:05:00  status   nut: Answering -> Silent (last answered 28 Dec 11:02; nut: no answer within 8 s)
  11:05:00  handling nut: Normal -> Alerted (the repair limit is reached)
  11:05:00  EMAIL    [PSMA] nut silent again since 11:02  <silent again>
                        | nut last answered 28 Dec 11:02.
                        | Repairs: 10:45, 10:46, 10:48, 10:50, 10:53. It came back after at least one of them, and went silent again before its attempts were restored.
                        | PSMA is not repairing and keeps checking.
                        | The next "it's back" email waits for 10 min of answers without a break.
> 11:10:00  event    nut answers again
  11:10:30  status   nut: Silent -> Answering (answered)
  11:10:30  handling nut: Alerted -> Normal (it answers)
> 11:14:00  event    nut stops answering
  11:17:00  status   nut: Answering -> Silent (last answered 28 Dec 11:14; nut: no answer within 8 s)
  11:17:00  handling nut: Normal -> Alerted (the repair limit is reached)
> 11:25:00  event    nut answers again
  11:25:30  status   nut: Silent -> Answering (answered)
  11:25:30  handling nut: Alerted -> Normal (it answers)
  11:35:30  EMAIL    [PSMA] nut is back  <it's back>
                        | nut has answered since 28 Dec 11:25. It had been silent since 28 Dec 11:14.
  11:50:00  end      4 emails, 5 repairs; everything Answering/Normal
```

## 09. mm2010 boots; ha03 takes eight minutes and two components never start

Script: [09-boot-with-two-missing.txt](09-boot-with-two-missing.txt)

```txt
-- 28 Dec --
  20:25:00  psma     starts, after a boot
> 20:25:00  event    ha03, ha03-matter, uptime-kuma and peanut stop answering
  20:25:00  status   llmfm, postgres, nut, ups-logger: Waiting -> Answering (answered)
> 20:33:00  event    ha03 and ha03-matter answer again
  20:33:30  status   ha03: Waiting -> Answering (answered)
  20:35:00  status   uptime-kuma: Waiting -> Silent (no answer since PSMA started; uptime-kuma: no answer within 8 s)
  20:35:00  status   peanut: Waiting -> Silent (no answer since PSMA started; peanut: no answer within 8 s)
  20:35:00  handling uptime-kuma, peanut: Normal -> Alerted (several components are silent at once)
  20:35:00  EMAIL    [PSMA] 2 components silent at once: uptime-kuma, peanut  <reason 2: several at once>
                        | uptime-kuma has not answered since PSMA started at 28 Dec 20:25.
                        | peanut has not answered since PSMA started at 28 Dec 20:25.
                        | PSMA does not repair several at once. It keeps checking them.
  20:50:00  end      1 email, 0 repairs; uptime-kuma Silent/Alerted; peanut Silent/Alerted
```

## 10. PSMA itself restarts in the middle of a repair, and again after the alert

Script: [10-psma-restarts.txt](10-psma-restarts.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:42:00  event    nut stops answering
  10:45:00  status   nut: Answering -> Silent (last answered 28 Dec 10:42; nut: no answer within 8 s)
  10:45:00  handling nut: Normal -> Repairing (it is silent)
  10:45:00  repair   nut: attempt 1 starts
  10:45:30  repair   nut: attempt 1 finished, exit 0
  10:46:30  repair   nut: attempt 2 starts
  10:47:00  repair   nut: attempt 2 finished, exit 0
> 10:47:10  event    PSMA restarts
  10:47:10  psma     starts, mm2010 was already up
  10:47:10  status   ha03, llmfm, postgres, uptime-kuma: Answering -> Waiting (PSMA started)
  10:47:10  status   nut: Silent -> Waiting (PSMA started)
  10:47:10  status   peanut, ups-logger: Answering -> Waiting (PSMA started)
  10:47:10  status   ha03, llmfm, postgres, uptime-kuma, peanut, ups-logger: Waiting -> Answering (answered)
  10:50:10  status   nut: Waiting -> Silent (last answered 28 Dec 10:42; nut: no answer within 8 s)
  10:50:10  repair   nut: attempt 3 starts
  10:50:40  repair   nut: attempt 3 finished, exit 0
  10:52:10  repair   nut: attempt 4 starts
  10:52:40  repair   nut: attempt 4 finished, exit 0
  10:55:10  repair   nut: attempt 5 starts
  10:55:40  repair   nut: attempt 5 finished, exit 0
  10:56:40  handling nut: Repairing -> Alerted (the repair limit is reached)
  10:56:40  EMAIL    [PSMA] nut silent since 10:42, 5 repairs tried  <reason 1: repair limit>
                        | nut last answered 28 Dec 10:42.
                        | Repairs: 10:45, 10:46, 10:50, 10:52, 10:55. None brought it back.
                        | PSMA has stopped repairing it and keeps checking.
> 11:10:00  event    PSMA restarts
  11:10:00  psma     starts, mm2010 was already up
  11:10:00  status   ha03, llmfm, postgres, uptime-kuma: Answering -> Waiting (PSMA started)
  11:10:00  status   nut: Silent -> Waiting (PSMA started)
  11:10:00  status   peanut, ups-logger: Answering -> Waiting (PSMA started)
  11:10:00  status   ha03, llmfm, postgres, uptime-kuma, peanut, ups-logger: Waiting -> Answering (answered)
  11:13:00  status   nut: Waiting -> Silent (last answered 28 Dec 10:42; nut: no answer within 8 s)
  11:40:00  end      1 email, 5 repairs; nut Silent/Alerted
```

## 11. Postgres crashes and replays its log for seven minutes

Script: [11-postgres-replays-its-log.txt](11-postgres-replays-its-log.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:42:00  event    postgres stops answering (starting up)
  10:45:00  status   postgres: Answering -> Silent (last answered 28 Dec 10:42; postgres: starting up)
  10:45:00  handling postgres: Normal -> Repairing (it is silent)
> 10:49:00  event    postgres answers again
  10:49:30  status   postgres: Silent -> Answering (answered)
  10:49:30  handling postgres: Repairing -> Normal (it answers)
  11:00:00  end      0 emails, 0 repairs; everything Answering/Normal
```

## 12. The disk fills up, and later Postgres rejects PSMA's login

Script: [12-cannot-save.txt](12-cannot-save.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 11:00:00  event    disk is full
  11:00:30  EMAIL    [PSMA] PSMA cannot save properly: its disk is full  <reason 4: PSMA cannot save>
                        | Seen at 28 Dec 11:00: its disk is full.
                        | PSMA keeps checking, but its records or state may not be saved.
> 15:00:00  event    disk is fine
> 16:00:00  event    postgres rejects the login
  16:00:30  EMAIL    [PSMA] PSMA cannot save properly: Postgres rejects its login  <reason 4: PSMA cannot save>
                        | Seen at 28 Dec 16:00: Postgres rejects its login.
                        | PSMA keeps checking, but its records or state may not be saved.
> 17:00:00  event    postgres accepts the login
  17:30:00  end      2 emails, 0 repairs; everything Answering/Normal
```

## 13. One component is already alerted when another one fails

Script: [13-one-dead-another-fails.txt](13-one-dead-another-fails.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
> 10:30:00  event    from now on a restart of uptime-kuma works in 15s
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:42:00  event    peanut stops answering
  10:45:00  status   peanut: Answering -> Silent (last answered 28 Dec 10:42; peanut: no answer within 8 s)
  10:45:00  handling peanut: Normal -> Repairing (it is silent)
  10:45:00  repair   peanut: attempt 1 starts
  10:45:30  repair   peanut: attempt 1 finished, exit 0
  10:46:30  repair   peanut: attempt 2 starts
  10:47:00  repair   peanut: attempt 2 finished, exit 0
  10:48:30  repair   peanut: attempt 3 starts
  10:49:00  repair   peanut: attempt 3 finished, exit 0
  10:50:30  repair   peanut: attempt 4 starts
  10:51:00  repair   peanut: attempt 4 finished, exit 0
  10:53:30  repair   peanut: attempt 5 starts
  10:54:00  repair   peanut: attempt 5 finished, exit 0
  10:55:00  handling peanut: Repairing -> Alerted (the repair limit is reached)
  10:55:00  EMAIL    [PSMA] peanut silent since 10:42, 5 repairs tried  <reason 1: repair limit>
                        | peanut last answered 28 Dec 10:42.
                        | Repairs: 10:45, 10:46, 10:48, 10:50, 10:53. None brought it back.
                        | PSMA has stopped repairing it and keeps checking.
> 11:10:00  event    uptime-kuma stops answering
  11:13:00  status   uptime-kuma: Answering -> Silent (last answered 28 Dec 11:10; uptime-kuma: no answer within 8 s)
  11:13:00  handling uptime-kuma: Normal -> Repairing (it is silent)
  11:13:00  repair   uptime-kuma: attempt 1 starts
  11:13:30  repair   uptime-kuma: attempt 1 finished, exit 0
  11:14:00  status   uptime-kuma: Silent -> Answering (answered)
  11:14:00  handling uptime-kuma: Repairing -> Normal (it answers)
  11:40:00  end      1 email, 6 repairs; peanut Silent/Alerted
```

## 14. ha03 is frozen, so Docker waits out its full time limits on every restart (60 s + 30 s)

Script: [14-frozen-container.txt](14-frozen-container.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
> 10:30:00  event    restart commands take 90s
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:42:00  event    ha03 stops answering
  10:45:00  status   ha03: Answering -> Silent (last answered 28 Dec 10:42; ha03: no answer within 8 s)
  10:45:00  handling ha03: Normal -> Repairing (it is silent)
  10:45:00  repair   ha03: attempt 1 starts
  10:46:30  repair   ha03: attempt 1 finished, exit 0
  10:49:00  repair   ha03: attempt 2 starts
  10:50:30  repair   ha03: attempt 2 finished, exit 0
  10:53:00  repair   ha03: attempt 3 starts
  10:54:30  repair   ha03: attempt 3 finished, exit 0
  10:57:30  repair   ha03: attempt 4 starts
  10:59:00  repair   ha03: attempt 4 finished, exit 0
  11:02:30  repair   ha03: attempt 5 starts
  11:04:00  repair   ha03: attempt 5 finished, exit 0
  11:06:00  handling ha03: Repairing -> Alerted (the repair limit is reached)
  11:06:00  EMAIL    [PSMA] ha03 silent since 10:42, 5 repairs tried  <reason 1: repair limit>
                        | ha03 last answered 28 Dec 10:42. ha03-matter still answers.
                        | Repairs: 10:45, 10:49, 10:53, 10:57, 11:02. None brought it back.
                        | PSMA has stopped repairing it and keeps checking.
  11:15:00  end      1 email, 5 repairs; ha03 Silent/Alerted
```

## 15. Two stop together and a third two minutes later, too late to join their email

Script: [15-too-late-to-join.txt](15-too-late-to-join.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:42:00  event    ha03, ha03-matter and postgres stop answering
> 10:44:00  event    peanut stops answering
  10:45:00  status   ha03: Answering -> Silent (last answered 28 Dec 10:42; ha03: no answer within 8 s; ha03-matter: no answer within 8 s)
  10:45:00  status   postgres: Answering -> Silent (last answered 28 Dec 10:42; postgres: no answer within 8 s)
  10:45:00  handling ha03, postgres: Normal -> Repairing (it is silent)
  10:46:30  handling ha03, postgres: Repairing -> Alerted (several components are silent at once)
  10:46:30  EMAIL    [PSMA] 2 components silent at once: ha03, postgres  <reason 2: several at once>
                        | ha03 last answered 28 Dec 10:42. ha03-matter answered until 10:42.
                        | postgres last answered 28 Dec 10:42.
                        | PSMA does not repair several at once. It keeps checking them.
  10:47:00  status   peanut: Answering -> Silent (last answered 28 Dec 10:44; peanut: no answer within 8 s)
  10:47:00  handling peanut: Normal -> Repairing (it is silent)
  10:47:00  repair   peanut: attempt 1 starts
  10:47:30  repair   peanut: attempt 1 finished, exit 0
  10:48:30  repair   peanut: attempt 2 starts
  10:49:00  repair   peanut: attempt 2 finished, exit 0
  10:50:30  repair   peanut: attempt 3 starts
  10:51:00  repair   peanut: attempt 3 finished, exit 0
  10:52:30  repair   peanut: attempt 4 starts
  10:53:00  repair   peanut: attempt 4 finished, exit 0
  10:55:30  repair   peanut: attempt 5 starts
  10:56:00  repair   peanut: attempt 5 finished, exit 0
  10:57:00  handling peanut: Repairing -> Alerted (the repair limit is reached)
  10:57:00  EMAIL    [PSMA] peanut silent since 10:44, 5 repairs tried  <reason 1: repair limit>
                        | peanut last answered 28 Dec 10:44.
                        | Repairs: 10:47, 10:48, 10:50, 10:52, 10:55. None brought it back.
                        | PSMA has stopped repairing it and keeps checking.
  11:05:00  end      2 emails, 5 repairs; ha03 Silent/Alerted; postgres Silent/Alerted; peanut Silent/Alerted
```

## 16. Repairs are switched off: an alert instead of a repair, until they are switched on

Script: [16-repairs-switched-off.txt](16-repairs-switched-off.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
> 10:30:00  event    from now on a restart of ha03 works in 25s
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:31:00  event    repairs are switched off for everything, and PSMA restarts
  10:31:00  psma     starts, mm2010 was already up
  10:31:00  status   all seven: Answering -> Waiting (PSMA started)
  10:31:00  status   all seven: Waiting -> Answering (answered)
> 10:42:00  event    ha03 stops answering
> 10:43:00  event    ha03-matter stops answering
  10:45:00  status   ha03: Answering -> Silent (last answered 28 Dec 10:42; ha03: no answer within 8 s; ha03-matter: no answer within 8 s)
  10:45:00  handling ha03: Normal -> Alerted (repairs are switched off for it)
  10:45:00  EMAIL    [PSMA] ha03 silent since 10:42, not repaired  <reason 1: repair limit>
                        | ha03 last answered 28 Dec 10:42. ha03-matter answered until 10:43.
                        | Repairs were switched off for it, so none was tried.
                        | PSMA keeps checking it.
> 11:30:00  event    repairs are switched on for everything, and PSMA restarts
  11:30:00  psma     starts, mm2010 was already up
  11:30:00  status   ha03: Silent -> Waiting (PSMA started)
  11:30:00  status   llmfm, postgres, uptime-kuma, nut, peanut, ups-logger: Answering -> Waiting (PSMA started)
  11:30:00  status   llmfm, postgres, uptime-kuma, nut, peanut, ups-logger: Waiting -> Answering (answered)
  11:33:00  status   ha03: Waiting -> Silent (last answered 28 Dec 10:42; ha03: no answer within 8 s; ha03-matter: no answer within 8 s)
> 12:00:00  event    ha03 and ha03-matter answer again
  12:00:30  status   ha03: Silent -> Answering (answered)
  12:00:30  handling ha03: Alerted -> Normal (it answers)
  12:00:30  EMAIL    [PSMA] ha03 is back  <it's back>
                        | ha03 has answered since 28 Dec 12:00. It had been silent since 28 Dec 10:42.
> 13:00:00  event    ha03 stops answering
  13:03:00  status   ha03: Answering -> Silent (last answered 28 Dec 13:00; ha03: no answer within 8 s)
  13:03:00  handling ha03: Normal -> Repairing (it is silent)
  13:03:00  repair   ha03: attempt 1 starts
  13:03:30  repair   ha03: attempt 1 finished, exit 0
  13:04:00  status   ha03: Silent -> Answering (answered)
  13:04:00  handling ha03: Repairing -> Normal (it answers)
  13:30:00  end      2 emails, 1 repair; everything Answering/Normal
```

## 17. The repair helper is stopped by hand while PSMA is repairing

Script: [17-repair-helper-stopped.txt](17-repair-helper-stopped.txt)

```txt
-- 28 Dec --
  10:30:00  psma     starts, mm2010 was already up
  10:30:00  status   all seven: Waiting -> Answering (answered)
> 10:42:00  event    nut stops answering
  10:45:00  status   nut: Answering -> Silent (last answered 28 Dec 10:42; nut: no answer within 8 s)
  10:45:00  handling nut: Normal -> Repairing (it is silent)
  10:45:00  repair   nut: attempt 1 starts
  10:45:30  repair   nut: attempt 1 finished, exit 0
  10:46:30  repair   nut: attempt 2 starts
  10:47:00  repair   nut: attempt 2 finished, exit 0
> 10:47:00  event    the repair helper is stopped
  10:48:30  repair   nut: attempt 3 starts
  10:49:00  repair   nut: attempt 3 finished, could not reach the repair helper
  10:49:00  handling nut: Repairing -> Alerted (the repair helper could not be reached)
  10:49:00  EMAIL    [PSMA] nut silent since 10:42, 2 repairs tried  <reason 1: repair limit>
                        | nut last answered 28 Dec 10:42.
                        | Repairs: 10:45, 10:46. None brought it back.
                        | The repair helper could not be reached, so no more were tried.
                        | PSMA has stopped repairing it and keeps checking.
> 11:20:00  event    nut answers again
  11:20:30  status   nut: Silent -> Answering (answered)
  11:20:30  handling nut: Alerted -> Normal (it answers)
  11:20:30  EMAIL    [PSMA] nut is back  <it's back>
                        | nut has answered since 28 Dec 11:20. It had been silent since 28 Dec 10:42.
> 11:40:00  event    nut stops answering
  11:43:00  status   nut: Answering -> Silent (last answered 28 Dec 11:40; nut: no answer within 8 s)
  11:43:00  handling nut: Normal -> Repairing (it is silent)
  11:43:00  repair   nut: attempt 1 starts
  11:43:30  repair   nut: attempt 1 finished, could not reach the repair helper
  11:43:30  handling nut: Repairing -> Alerted (the repair helper could not be reached)
  11:43:30  EMAIL    [PSMA] nut silent since 11:40, not repaired  <reason 1: repair limit>
                        | nut last answered 28 Dec 11:40.
                        | The repair helper could not be reached, so none was tried.
                        | PSMA keeps checking it.
  12:10:00  end      3 emails, 4 repairs; nut Silent/Alerted
```
