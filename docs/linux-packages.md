# Linux packages

Each [release](https://github.com/soroushdty/vitals-on-fhir/releases) carries vitals-on-fhir for Linux on x86_64 and aarch64 (64-bit ARM, such as a Raspberry Pi 4 or 5 with a 64-bit OS), in four formats. Every one bundles its own Python, so none needs Python, uv or a clone of this repository. The only requirement is glibc 2.28 or later: Debian 10, Ubuntu 20.04, RHEL/Rocky/Alma 8, Fedora and openSUSE Leap 15 or later. Alpine Linux (musl) is not supported.

vitals-on-fhir is a research and educational proof of concept: it is not HIPAA-compliant, is not designed for exposure to untrusted networks, and must not be used with real patient data (see [Security & privacy](../README.md#security--privacy)).

| Format | For | File |
|---|---|---|
| `.deb` | Debian, Ubuntu, Linux Mint, Raspberry Pi OS (64-bit) | `vitals-on-fhir_VERSION-1_amd64.deb` / `_arm64.deb` |
| `.rpm` | Fedora, RHEL, Rocky, AlmaLinux, openSUSE | `vitals-on-fhir-VERSION-1.x86_64.rpm` / `.aarch64.rpm` |
| AppImage | any distribution, one file, nothing installed | `vitals-on-fhir-VERSION-x86_64.AppImage` / `-aarch64.AppImage` |
| `.tar.gz` | any distribution, unpacked where you like | `vitals-on-fhir-VERSION-linux-x86_64.tar.gz` / `-aarch64.tar.gz` |

`SHA256SUMS` lists every file's checksum: `sha256sum --check --ignore-missing SHA256SUMS` in the download folder verifies what you downloaded.

The [container image](docker.md) is a fifth way to run it on Linux.

## Install

**Debian, Ubuntu:**

```bash
sudo apt install ./vitals-on-fhir_VERSION-1_amd64.deb
vitals-on-fhir
```

**Fedora, RHEL, openSUSE:**

```bash
sudo dnf install ./vitals-on-fhir-VERSION-1.x86_64.rpm     # openSUSE: sudo zypper install ./...
vitals-on-fhir
```

Both put the service in `/opt/vitals-on-fhir` and the `vitals-on-fhir` command in `/usr/bin`. They also add a menu entry, with the project's logo as its icon, that starts the service in a terminal. They recommend BlueZ (`bluez`), the Linux Bluetooth stack, which a real device needs and simulated data does not. Remove them with `sudo apt remove vitals-on-fhir` or `sudo dnf remove vitals-on-fhir`.

**AppImage:**

```bash
chmod +x vitals-on-fhir-VERSION-x86_64.AppImage
./vitals-on-fhir-VERSION-x86_64.AppImage
```

An AppImage mounts itself with FUSE (the `fusermount` or `fusermount3` command). Where FUSE is not available, as in a container, run it with `--appimage-extract-and-run` in front of the other arguments, or with `APPIMAGE_EXTRACT_AND_RUN=1` set. Its desktop entry opens the service in a terminal.

**Tarball:**

```bash
tar -xzf vitals-on-fhir-VERSION-linux-x86_64.tar.gz
./vitals-on-fhir-VERSION/bin/vitals-on-fhir
```

The unpacked folder can be moved anywhere, or linked into your `PATH`: `ln -s "$PWD/vitals-on-fhir-VERSION/bin/vitals-on-fhir" ~/.local/bin/`.

## Run

Every format runs the same command, so the rest of the [README](../README.md) applies: `vitals-on-fhir` starts in demo mode with simulated data on `http://127.0.0.1:8000/`, and `vitals-on-fhir --adapter miband10` reads a real device once `VOF_API_TOKEN` is set.

Configuration works as described in [Configuration](../README.md#configuration). The service reads `.env` and `config.yaml` from the folder you start it in, or `--config path/to/config.yaml`. The examples to copy are in the package: `/opt/vitals-on-fhir/examples/` for the `.deb` and `.rpm`, `examples/` in the tarball's folder:

```bash
mkdir -p ~/vitals-on-fhir && cd ~/vitals-on-fhir
cp /opt/vitals-on-fhir/examples/env.example .env      # then set VOF_API_TOKEN
vitals-on-fhir --adapter miband10
```

A real device needs BlueZ running (`systemctl status bluetooth`). No other permission is needed on most distributions: the BlueZ policy lets any local user use Bluetooth. If you see *Access denied* from `org.bluez`, your distribution limits it to a group, usually `bluetooth`: add yourself (`sudo usermod -aG bluetooth $USER`) and log in again.

Tested with a Xiaomi Smart Band 10 from the x86_64 AppImage on Ubuntu; the `.deb`, `.rpm` and tarball hold the same bundle.

**A third-party adapter** (`--adapter package.module.ClassName`) is found through `PYTHONPATH`, since the bundled Python has no `pip`: install the adapter's package into a folder of its own (`pip install --target ~/vof-adapters mypackage`, using a Python 3.12) and start the service with `PYTHONPATH=~/vof-adapters`.

## What is inside

Each format holds the same bundle:

- `python/`: CPython (a relocatable [python-build-standalone](https://github.com/astral-sh/python-build-standalone) build, fetched and checked by uv), with the dependencies at the versions pinned in `uv.lock`, each checked against its hash, and the project itself. Its GUI toolkit and `pip` are removed, and all modules are compiled ahead, so the service never writes into the install.
- `bin/vitals-on-fhir`: the launcher. It starts the bundled Python with `-P` (no module is ever loaded from the folder you start it in, so a stray `bleak.py` there cannot stand in for the real one) and `-s` (your own `~/.local` packages are ignored).
- `LICENSE`, `NOTICE`, `README.md`, and `examples/`.

The icon of the menu entry (and the dashboard's favicon) is the logo at the top of the README, as square copies at each size that `tools/make_app_icons.py` makes. After changing the logo, run it again; a test fails until you do.

## Build them yourself

On Linux (x86_64 or aarch64), with bash, curl and [uv](https://docs.astral.sh/uv/):

```bash
packaging/linux/build.sh            # writes all four to dist/linux/
packaging/linux/test.sh             # needs Docker: installs and runs each in a clean container
```

`build.sh` builds for the machine's own architecture. It downloads nfpm (the `.deb` and `.rpm`), appimagetool and the AppImage runtime once, at the versions and SHA-256 checksums pinned in [`packaging/linux/tools.env`](../packaging/linux/tools.env), into `~/.cache/vitals-on-fhir-packaging` (or `VOF_TOOLS_CACHE`). `test.sh` installs the `.deb` on Debian 12 and Ubuntu 24.04, the `.rpm` on Rocky Linux 8 and Fedora, unpacks the tarball on Debian 10 and runs the AppImage on Ubuntu 22.04. Each time it checks that the dashboard and the FHIR API answer, that every dashboard file is served exactly as it is in the checkout (so a package cannot carry a stale dashboard), that nothing installed is group- or world-writable, and that removing the `.deb` or `.rpm` leaves nothing behind.

CI runs both on every pull request (x86_64); a release builds and tests both architectures, each on its own, before attaching the files to the GitHub Release.
