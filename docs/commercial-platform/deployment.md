# Install, update and back up

For a store computer with Debian 12, Ubuntu 24.04 or later, and systemd. Other
systems can follow the manual steps in the [foundation runbook](foundation.md).

## Prepare the release

On the build computer, from a clean checkout with both web builds ready:

```sh
npm --prefix commercial/web ci
npm --prefix commercial/web run build
python3 commercial/deployment/package.py . /tmp/commerce.zip
```

It prints the SHA-256 of the archive. Send that value through a different
channel from the archive. The archive is not signed.

## Install

```sh
sudo apt install python3-venv
unzip -p commerce.zip commercial/deployment/install.py > install.py
sudo python3 install.py commerce.zip --sha256 DIGEST
```

It asks four questions: the staff address, the portal address, a folder on
another disk for the copies, and the folder with the recorder databases. The
same answers can be given as `--origin`, `--portal-origin`, `--copy-to` and
`--video-config`. Then it:

1. Creates the `commerce` account, which cannot sign in.
2. Puts the release in its own folder under `/opt/commerce/releases`.
3. Writes `/etc/commerce` with new random secrets. It never changes settings
   that already exist.
4. Registers the staff app, the portal and the daily copies, and waits for each
   page to answer.
5. Makes and checks the first copy.

`--video-compose FILE` also starts the recorder from an existing Docker Compose
file and waits until it reports healthy. The compose file is yours: the
installer does not write or change it. `--wheels FOLDER` installs the Python
packages without Internet, from a folder filled with `pip download`.

### After installing

- Put an HTTPS gateway in front of the services. They listen on 127.0.0.1 only.
  For example, with Caddy and its own local certificates:

  ```
  admin.shop.lan {
      tls internal
      reverse_proxy 127.0.0.1:8765
  }
  club.shop.lan {
      tls internal
      reverse_proxy 127.0.0.1:8766
  }
  ```

  Every device has to trust that certificate. Installing the portal on a phone
  and push notices do not work without a trusted one.
- Open the staff app with the setup token from `/etc/commerce/private.json`.
  Remove the token from the file afterward and restart `commercial`.
- Store a copy of `/etc/commerce` away from the computer. See
  [what is not copied](#what-is-not-copied).

## Update

Run the same command with the new archive. It stops the services, saves the
data, starts the new release and waits for an answer. If the release does not
answer in a minute, it puts back the previous release, its service files and,
when the new one had already changed the data format, the saved data. The data
the failed release wrote stays in `/var/lib/commerce/updates`. Nothing removes
that folder automatically. Delete old entries once the update has proved
itself, because they contain customer data.

To go back later, keep the data as it is and ask for help. A previous release
refuses data in a newer format, and the saved copy lacks every sale since.

## Services

| Unit | Runs | Started by the installer |
| --- | --- | --- |
| `commercial.service` | Staff app, port 8765 | Always |
| `commercial-portal.service` | Customer portal, port 8766 | With a portal address |
| `commercial-callbacks.service` | [Provider callbacks](callbacks.md), port 8767 | When `callback_origin` is in the settings |
| `commercial-backup.timer` | Copy of the commercial data at 03:30 | Always |
| `video-backup.timer` | Copy of the recorder databases at 04:00 | With a recorder folder |

A copy missed because the computer was off runs at the next start. The
[heartbeat receiver](../../heartbeat/README.md) has its own unit, because it
belongs on another computer.

## Copies

Each run copies the live database, checks its integrity and format, and
restores it to a temporary file to prove that it can be recovered. It packs the
encrypted customer photos too. Then it copies the files to the other disk,
reads them back and compares them. The 14 newest copies stay in each place.

The settings file controls it:

```json
"backup": {
  "folder": "/var/lib/commerce/copies",
  "copy_to": "/mnt/copies",
  "video_folder": "/var/backups/commerce-video",
  "keep": 14,
  "max_age_hours": 30
}
```

- Mount the other disk at a fixed place. If it is not mounted, the job reports
  it instead of filling the main disk. It has to be writable by `commerce`. For
  FAT or exFAT disks, use the `uid` mount option.
- After changing `copy_to`, also change the path in
  `/etc/systemd/system/commercial-backup.service.d/disk.conf`, and in
  `/etc/commerce/video-backup.env` for the recorder.
- The copies contain names, sales and incidents in the clear. Encrypt the other
  disk, for example with LUKS.
- **System health** shows the last complete copy and what went wrong. The owner
  gets one notice per missing copy, in the app and in the store chat if there
  is one. The notice needs at least one branch.
- If the whole computer is gone, nobody inside it can warn. Use the heartbeat.

Without systemd, schedule the same command, for example with Task Scheduler:
`python -m commercial.backup D:\CommerceData\private.json`.

### What is not copied

- Private keys, passwords, tokens and settings. Without the private keyring,
  encrypted profiles and photos in a copy cannot be read. Keep the keyring and
  `/etc/commerce` in a separate safe place, never beside the copies.
- The recorder's configuration, videos and evidence images. Only its database
  of events and its database of incidents are copied.

### Recover

1. Stop the services: `sudo systemctl stop commercial commercial-portal commercial-callbacks`.
2. Restore to a new file:
   `python -m commercial.db restore COPY.db RECOVERED.db`. This closes every
   session and pauses sales and pending notices until the owner reviews them.
3. Follow [recovery](foundation.md#recovery-and-disablement) before going back
   to selling. Operations after the copy have to be entered again.

## What was tested

`commercial/deployment/rehearse_install.py` installs, updates to a release that
damages its data, goes back, repeats the installation and removes the second
disk, with real services. It passed on Debian 12 in a container and on the Ubuntu runner of CI. A
physical store computer, a real USB disk, a power cut during an update and the
`--video-compose` option have not been tested.
