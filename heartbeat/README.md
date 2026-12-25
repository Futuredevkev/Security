# Heartbeat receiver

Tells a person when a recorder stops reporting, for example after a power cut,
an internet cut or theft of the device. The recorder cannot report those cases
itself, so this program has to run somewhere else: another store, an office or
a small rented server. It needs Python 3.11 or later and nothing else.

## What travels

The recorder posts its site name and the time, signed with a shared secret. It
sends no video, incident, camera name or contact.

## Configure the receiver

Create a private JSON file outside the repository, readable only by the account
that runs the program. Generate each secret with
`python3 -c "import secrets; print(secrets.token_urlsafe(32))"`.

```json
{
  "language": "es",
  "state_file": "/var/lib/heartbeat/state.json",
  "silent_after_seconds": 300,
  "sites": { "store_1": "A_DIFFERENT_SECRET_PER_SITE" },
  "telegram": { "token": "BOT_TOKEN", "chat_id": 0 },
  "email": {
    "host": "smtp.example.org",
    "port": 587,
    "sender": "alerts@example.org",
    "recipient": "owner@example.org",
    "password": "MAIL_PASSWORD"
  }
}
```

Use telegram, email or both. Both together cover the failure of one provider.

```sh
python3 -m heartbeat.receiver /etc/heartbeat/config.json --test
python3 -m heartbeat.receiver /etc/heartbeat/config.json
```

The program listens on 127.0.0.1, port 8790. Put a reverse proxy with a valid
certificate in front of it and forward only `/heartbeat`.

To keep it running with systemd, copy this folder to `/opt/heartbeat/heartbeat`:

```sh
sudo useradd --system --user-group --no-create-home --shell /usr/sbin/nologin heartbeat
sudo chown -R root:heartbeat /etc/heartbeat
sudo chmod 750 /etc/heartbeat
sudo chmod 640 /etc/heartbeat/config.json
sudo cp /opt/heartbeat/heartbeat/heartbeat.service /etc/systemd/system/
sudo systemctl enable --now heartbeat
```

## Configure the recorder

Set `FRIGATE_HEARTBEAT_SECRET` in the recorder's environment, then add:

```yaml
security_alerts:
  heartbeat:
    url: https://heartbeat.example.org/heartbeat
    secret: "{FRIGATE_HEARTBEAT_SECRET}"
    site: store_1
    interval_seconds: 60
```

Heartbeats are sent only when security alerts are enabled and `dry_run` is off.

## Behavior

- One notice when a site has been silent for `silent_after_seconds`, and one
  when it returns. A notice nobody accepted is tried again every 10 seconds.
- A site that never reported is also announced as silent.
- After the receiver restarts, every site gets a full waiting period.
- A signal is ignored when it is repeated or its time differs by more than five
  minutes. Keep both clocks synchronized.
- Nobody watches the receiver. Check it with `--test` from time to time.

## Limits

A notice means only that no signal arrived. It does not tell a robbery from an
internet cut. Delivery through Telegram and mail servers has not been tested
with real accounts.

Run the tests with `python3 -m unittest heartbeat.test_receiver`.
