# Run with Docker (Linux)

The container image runs vitals-on-fhir on a **Linux** host with Docker Engine, for simulated data or a real Bluetooth device. It is published for `linux/amd64` and `linux/arm64` (for example a Raspberry Pi 4 or 5 with a 64-bit OS) as `ghcr.io/soroushdty/vitals-on-fhir`.

vitals-on-fhir is a research and educational proof of concept: it is not HIPAA-compliant, is not designed for exposure to untrusted networks, and must not be used with real patient data (see [Security & privacy](../README.md#security--privacy)). The container changes none of that.

**Windows and macOS are not supported.** Docker Desktop runs containers in a Linux virtual machine that has no access to the computer's Bluetooth radio, so no real device can be reached from a container there.

## Simulated data

```bash
docker run --rm --network host ghcr.io/soroushdty/vitals-on-fhir
```

Open **`http://127.0.0.1:8000/`**. With no `VOF_API_TOKEN` this is demo mode, as outside a container: the mock adapter, no token, and a startup warning that says so. Pick another simulated adapter with `--adapter` (arguments after the image name go to `vitals-on-fhir`), and another port with `-e VOF_PORT=8080`:

```bash
docker run --rm --network host ghcr.io/soroushdty/vitals-on-fhir --adapter mock-bp
```

## A real device

A real device needs a token, the host's D-Bus system bus (through which the service talks to BlueZ, the Linux Bluetooth stack), and AppArmor lifted for the container (see [Why these settings](#why-these-settings)). From a folder holding your `.env`:

```bash
cp .env.example .env      # set VOF_API_TOKEN, and VOF_ADAPTER (e.g. miband10)
docker run --rm --network host \
  --env-file .env \
  -v /run/dbus:/run/dbus:ro \
  -v /etc/localtime:/etc/localtime:ro \
  --security-opt apparmor=unconfined \
  ghcr.io/soroushdty/vitals-on-fhir
```

Or with Docker Compose, using [`compose.yaml`](../compose.yaml) from the repository, which holds the same settings:

```bash
docker compose up
```

BlueZ must be running on the host (`systemctl status bluetooth`). The [device guide](device-compatibility.md) applies unchanged, including [troubleshooting a device that is not found](device-compatibility.md#troubleshooting-the-device-is-not-found): the container uses the host's Bluetooth stack, so a device already connected to the host is used, as it is outside a container.

Tested with a Xiaomi Smart Band 10 on Ubuntu (Docker Engine 29, AppArmor enabled), x86-64.

## Configuration

Settings work as described in [Configuration](../README.md#configuration):

- **Environment variables:** `--env-file .env` or `-e VOF_NAME=value`; Compose reads `.env` next to `compose.yaml`.
- **`config.yaml`:** mount it read-only at `/app/config.yaml`, the working directory in the container: `-v "$PWD/config.yaml:/app/config.yaml:ro"`. Create the file before mounting it: if it does not exist, Docker creates an empty directory in its place, and the service refuses to start. Mounted read-only, the dashboard's Settings page cannot save to it: the page shows your changes as YAML to copy into the file on the host instead. Mount it without `:ro` to save from the page.
- **Time zone:** `VOF_TIMEZONE=local` (the default) reads a cuff's, thermometer's or scale's timestamps in the host's zone, which the container knows only from the mounted `/etc/localtime`. Without that mount it is UTC. Alternatively set `VOF_TIMEZONE` to an IANA name such as `America/Phoenix`.
- **Do not change `VOF_HOST`.** With host networking it binds the host's own interfaces, exactly as outside a container: the default `127.0.0.1` keeps the service reachable from this computer only.

**The dashboard's Settings page** cannot save in the container: the service runs as `nobody` and cannot write `/app/config.yaml` (mounted read-only, or not there at all). It shows your changes as YAML instead: paste them into your `config.yaml` on the host and restart the container.

Neither `.env` nor `config.yaml` is ever part of the image; the build context excludes both ([`.dockerignore`](../.dockerignore)).

## Why these settings

- **`--network host`.** The service binds the host's loopback (`127.0.0.1`) as it does outside a container. The alternative, binding `0.0.0.0` inside the container and publishing a port, exposes the service to the network as soon as the port is published without `127.0.0.1:` in front, and Docker's published ports bypass host firewalls such as `ufw`.
- **`-v /run/dbus:/run/dbus:ro`.** `bleak` talks to BlueZ over the D-Bus system bus. Mounting the bus socket is all it needs: no `--privileged`, no added capabilities, no device files.
- **`--security-opt apparmor=unconfined`.** On hosts with AppArmor (Ubuntu, Debian, openSUSE), Docker's default profile denies every D-Bus message, so BlueZ cannot be reached under it (the error says *An AppArmor policy prevents this sender from sending this message*). This option lifts AppArmor for this container only; Docker's seccomp filter and dropped capabilities still apply. Simulated data does not need it.
- **The image runs as `nobody` (UID 65534).** The service needs no privileges. The host's D-Bus daemon refuses a UID that has no account on the host, and `nobody` has one on practically every Linux distribution.

## Not tested

- **SELinux hosts** (Fedora, RHEL): SELinux may stop the container from using the D-Bus socket. Adding `--security-opt label=disable` (Compose: `label=disable` under `security_opt`) lifts SELinux labelling for the container, as `apparmor=unconfined` does for AppArmor.
- **Rootless Docker and Podman:** the container's user maps to a different UID on the host, which the host's D-Bus daemon may refuse.

## Build the image yourself

From a clone of the repository:

```bash
docker build -t vitals-on-fhir .
docker run --rm --network host vitals-on-fhir
```

`docker compose up --build` builds it from the clone and runs it with the settings in `compose.yaml`.

## Versions

A release tag `vX.Y.Z` (or `X.Y.Z`) publishes the image as `X.Y.Z`, `X.Y` and `latest`. Use a version tag (`ghcr.io/soroushdty/vitals-on-fhir:1.1.1`) to keep a setup stable across releases.

## Source code

The image is licensed AGPL-3.0-or-later; the licence and notices are in `/usr/share/doc/vitals-on-fhir/` in the image. If you modify it and make it available to users over a network, the licence requires you to offer them the corresponding source code.
