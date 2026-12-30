# Install, check, undo

For phase 4 of [PLAN.md](PLAN.md): **watch only**. PSMA asks, records and sends its heartbeat. It
repairs nothing and sends no email. It is not ready for more than that yet.

These steps were rehearsed in throwaway containers (Debian 13 with systemd, and PostgreSQL 18). Steps 1 to 5
were then used on the real machine on 30 Dec 2026, with a password chosen by hand in step 3. The update and
the undo have been run only in containers.

## Before you begin

- Debian 13 or similar: systemd, `git`, Python 3.11 or newer at `/usr/bin/python3`, and `psycopg2`
  (`apt install python3-psycopg2`).
- PostgreSQL in a Docker container, with a database named `psma`.
- The components of [DESIGN.md](DESIGN.md), section 2, under the names in the list `COMMANDS` of
  `repair/psma_repair.py`. The [UPS logger](https://github.com/prsws/pepa-psma-ups-logger) must be a
  version with a heartbeat.
- A push monitor on another machine, for example in Uptime Kuma: interval 60 s, 2 retries, retry
  interval 60 s, and a notification that reaches you. Its address holds a token, so use `https`.

Everything runs as root, in one shell, from the folder of step 1:

```sh
sudo -i
```

Paste one block at a time and read what it says before the next one.

## 1. The program

```sh
git clone https://github.com/prsws/pepa-psma-resident /root/pepa-psma-resident
cd /root/pepa-psma-resident
```

```sh
install -d -m 755 /opt/psma-resident
git -c tar.umask=0022 archive HEAD psma_resident repair | tar -x -C /opt/psma-resident
install -m 755 bin/psma /usr/local/bin/psma
find /opt/psma-resident /usr/local/bin/psma \( ! -user root -o -perm /022 \) -print
```

The last command must print nothing. The repair helper runs from this folder as root, so nobody else
may be able to write there.

## 2. The user, the operators group and the folders

`psma-resident` runs the loop and cannot log in. Members of `psma-ops` may put a hands-off; it gives
no other right. Put your own login name in the last line. It counts from your next login.

```sh
useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin psma-resident
groupadd --system psma-ops
install -d -m 755 /etc/psma-resident
install -d -m 2775 -g psma-ops /var/lib/psma-hands-off
```

```sh
usermod -aG psma-ops YOUR_LOGIN
```

## 3. The database

This makes a password, creates the role and the tables with it, and writes it to
`/etc/psma-resident/resident.env`. It is not shown, and it appears in no command line. `psma-pg` is
the name of the Postgres container.

```sh
PW=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
{ printf '%s\n' "\\set pw '$PW'"; cat sql/schema.sql; } |
  docker exec -i psma-pg psql -U postgres -d psma -v ON_ERROR_STOP=1 &&
  install -m 640 -g psma-resident /dev/null /etc/psma-resident/resident.env &&
  printf '%s\n' "PG_DSN=\"host=127.0.0.1 port=5432 dbname=psma user=psma_resident password=$PW\"" \
    > /etc/psma-resident/resident.env
unset PW
```

It must end with `GRANT` and `COMMIT`. If it stops with an error, nothing was created or
changed.

Now the access rule. Postgres sees a connection from the machine itself as coming from the gateway of
the container's network. This prints that address:

```sh
docker inspect psma-pg --format '{{range .NetworkSettings.Networks}}{{.Gateway}}{{end}}'
```

Put it in place of `GATEWAY`. The first line keeps a copy of the file as it was.

```sh
docker exec -u postgres psma-pg sh -c 'cd "$PGDATA" && { [ -e pg_hba.conf.before-psma-resident ] || cp -p pg_hba.conf pg_hba.conf.before-psma-resident; }'
docker exec -u postgres psma-pg sh -c 'echo "host psma psma_resident GATEWAY/32 scram-sha-256" >> "$PGDATA/pg_hba.conf"'
docker exec psma-pg psql -U postgres -c 'SELECT line_number, database, user_name, address, error FROM pg_hba_file_rules'
```

The new rule must be there, and `error` must be empty in every line. Only then:

```sh
docker exec psma-pg psql -U postgres -c 'SELECT pg_reload_conf()'
```

## 4. The settings

```sh
install -m 644 examples/resident.toml.example /etc/psma-resident/resident.toml
sed -i 's/^switched_off = \[\] /switched_off = "all" /' /etc/psma-resident/resident.toml
```

`resident.toml` holds no secret, and everyone may read it, so that `psma` works without root. Under
`[ask]`, change the address of any component that does not answer at the one given:

```sh
nano /etc/psma-resident/resident.toml
```

Then the address of the push monitor. Run this line alone, paste the whole address, and press Enter.
It is not shown.

```sh
read -rs URL
```

```sh
printf '%s\n' "HEARTBEAT_URL=\"$URL\"" >> /etc/psma-resident/resident.env; unset URL
```

Check what PSMA understands. It must say that repairs are off for all seven, and `email: False`:

```sh
PYTHONPATH=/opt/psma-resident python3 -P -B -c '
from psma_resident.config import open_settings
s = open_settings()
print("repairs off:", *s.switched_off)
print("email:", s.mail_on)
print(*s.ask.values(), sep="\n")'
stat -c '%A %U:%G %n' /etc/psma-resident/*
```

`resident.env` must be `-rw-r----- root:psma-resident`, and `resident.toml` `-rw-r--r-- root:root`.

## 5. Start it

```sh
install -m 644 systemd/psma-resident.service systemd/psma-repair.socket systemd/psma-repair@.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now psma-resident.service
```

`psma-repair.socket` is installed and **not** enabled. In phase 4 repairs are therefore off twice: in
the settings, and because the helper cannot be reached.

## Check

About a minute after the start:

```sh
psma status
```

All seven components must be `Answering` and `Normal`, with a line saying that repairs are switched
off and one saying that email is off. There must be no line about waiting or refused records.

```sh
journalctl -u psma-resident --no-pager -n 30
systemctl is-enabled psma-resident.service psma-repair.socket
systemctl is-active psma-resident.service psma-repair.socket
docker exec psma-pg psql -U postgres -d psma -c 'SELECT ts, component, new_status, fact FROM resident.status_change ORDER BY id DESC LIMIT 7'
```

Expect `enabled` and `disabled`, then `active` and `inactive`, and seven rows. The log must not say
`heartbeat:`; it does so only when one fails. The push monitor must be green.

Then a hands-off, from your own login after you have logged in again, without `sudo`:

```sh
psma hands-off peanut --for 5m --reason "trying the command"
psma hands-off peanut --end-now --reason "it works"
```

Each must end with `PSMA has seen it.`

## While it runs

| What | Command |
| --- | --- |
| What PSMA sees now | `psma status` |
| What it would have done | `journalctl -u psma-resident \| grep -A4 -e Alerted -e 'would have gone'` |
| Its CPU time and memory since it started | `systemctl show psma-resident -p CPUUsageNSec -p MemoryCurrent -p MemoryPeak` |
| Stop it, until the next boot | `systemctl stop psma-resident` |

Settings are read only at the start: after a change, `systemctl restart psma-resident`.

## Update to a newer version

```sh
cd /root/pepa-psma-resident && git pull --ff-only
rm -rf /opt/psma-resident.new && install -d -m 755 /opt/psma-resident.new
git -c tar.umask=0022 archive HEAD psma_resident repair | tar -x -C /opt/psma-resident.new
systemctl stop psma-resident
rm -rf /opt/psma-resident && mv /opt/psma-resident.new /opt/psma-resident
install -m 755 bin/psma /usr/local/bin/psma
install -m 644 systemd/psma-resident.service systemd/psma-repair.socket systemd/psma-repair@.service /etc/systemd/system/
systemctl daemon-reload
systemctl start psma-resident
```

## Undo

No component depends on PSMA, so it can go at any time. This stops it and takes the program away. The
settings, the password and all records stay. To bring it back: the second block of step 1, then step 5.

```sh
systemctl disable --now psma-resident.service psma-repair.socket
rm /etc/systemd/system/psma-resident.service /etc/systemd/system/psma-repair.socket /etc/systemd/system/psma-repair@.service
systemctl daemon-reload
rm -r /opt/psma-resident /usr/local/bin/psma
```

To remove everything else too, **including every record PSMA made**, which cannot be undone. The access
file is edited as the user `postgres`: owned by root, it would keep Postgres from starting.

```sh
docker exec psma-pg psql -U postgres -d psma -v ON_ERROR_STOP=1 -c 'DROP SCHEMA resident CASCADE' -c 'DROP OWNED BY psma_resident' -c 'DROP ROLE psma_resident'
docker exec -u postgres psma-pg sh -c 'cd "$PGDATA" && sed -i "/^host psma psma_resident /d" pg_hba.conf && rm pg_hba.conf.before-psma-resident'
docker exec psma-pg psql -U postgres -c 'SELECT pg_reload_conf()'
rm -r /etc/psma-resident /var/lib/psma-resident /var/lib/psma-hands-off
userdel psma-resident
groupdel psma-ops
```
