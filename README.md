# Distrobox Manager

A graphical frontend for [Distrobox](https://distrobox.it), built with GTK 4 and
libadwaita. Create, open and manage Linux containers of any distribution without
remembering the command line.

It is written in pure Python, so the same code runs on **x86-64 and ARM64**.

## Features

- **Create containers** from distrobox's upstream list of 120+ compatible images, grouped
  by distribution and searchable, or from any custom image. The app checks whether the
  image is published for your CPU architecture before you create it.
- **Standalone instances** with their own home directory (`--home`), kept apart from your
  host home.
- **Friendly names** for display, plus the container name and an optional custom hostname.
- **Environment variables**, either set permanently in the container or passed each time
  you open a terminal.
- **Volumes**: mount extra host folders, read-write or read-only.
- **NVIDIA GPU** integration (`--nvidia`).
- **One-click terminal** into any container, using your preferred terminal emulator.
- Start, stop, upgrade, clone and delete containers.
- Export a container's applications to your host app menu, and binaries to `~/.local/bin`.
- Advanced options: init system (systemd), rootful containers, unshare flags, additional
  packages, init hooks, platform, and raw container-manager flags.
- A live preview of the exact `distrobox create` command the app will run.

## Requirements

- Ubuntu 24.04 or newer (or another distribution with GTK 4 and libadwaita 1.5+)
- Python 3 with PyGObject
- [distrobox](https://distrobox.it)
- podman or docker

## Install

Get the code, then run the installer:

```sh
git clone https://github.com/KeithIMyers/distrobox-gtk-frontend.git
cd distrobox-gtk-frontend
./install.sh --deps
```

`--deps` installs any missing system packages with `apt` (it asks for your sudo
password) and then installs the app. If you already have the requirements, or prefer to
install them yourself, run it without the option:

```sh
sudo apt install python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 distrobox podman
./install.sh
```

The app is installed for your user only, with no root needed:

| What            | Where                                        |
| --------------- | -------------------------------------------- |
| Application     | `~/.local/share/distrobox-manager/`          |
| Command         | `~/.local/bin/distrobox-manager`             |
| App menu entry  | `~/.local/share/applications/`               |
| Settings        | `~/.config/distrobox-manager/`               |

Afterwards, open **Distrobox Manager** from your app menu or run `distrobox-manager`.
The menu entry can take a moment to appear; logging out and back in always refreshes it.

### Update

```sh
cd distrobox-gtk-frontend
git pull
./install.sh
```

### Uninstall

```sh
./install.sh --uninstall
```

Your containers and settings are left untouched.

### Run without installing

```sh
./distrobox-manager
```

## Using the app

### Create a container

1. Click **New** (or press <kbd>Ctrl</kbd>+<kbd>N</kbd>).
2. Type a **friendly name**, such as "Work Dev Box". A valid container name is filled in
   for you; change it or set a hostname if you like.
3. Click the **Distribution** row to pick an image. Search by name, expand a
   distribution to choose a version, or enter a custom image reference at the bottom.
4. Adjust the options you need (see below), then click **Create**.

The image is downloaded and a terminal opens when it is ready. The first start sets the
container up and can take a few minutes.

### Options when creating

| Option | What it does |
| --- | --- |
| **Isolated home** | Gives the container its own `$HOME` in a separate folder (default `~/distrobox/<name>`), so its dotfiles and data never mix with yours. Turn it off to share your host home. |
| **Volumes** | Mounts extra host folders into the container. Leave the container path empty to use the same path, and toggle **Read-only** to prevent writes. |
| **NVIDIA GPU** | Integrates the host's NVIDIA drivers into the container. |
| **Init system** | Runs systemd (or the image's init) inside the container. |
| **Add to app menu** | Creates a launcher for the container itself. |
| **Always pull image** | Fetches the newest image even if one is cached. |
| **Rootful container** | Runs the container manager as root. Created in a terminal so `sudo` can ask for your password. |
| **Environment variables** | Set permanently inside the container. |
| **Packages and hooks** | Extra packages to install and shell commands to run during first setup. |
| **Unshare from host** | Stops sharing network, IPC, processes, devices or groups with the host. |
| **Platform** | Run an image for another architecture, e.g. `linux/amd64` (needs emulation set up on the host). |

Open **Advanced → Command preview** to see the exact command before creating.

> **About isolated homes:** distrobox still mounts your host home at its usual path
> inside the container, so your files stay reachable. Isolation means the container's
> own `$HOME` (configuration, caches, shell history) lives elsewhere.

### Open a terminal

Click the terminal button on a container's row, or **Open Terminal** on its page. A
stopped container is started automatically.

### Manage a container

Click a container to open its page, where you can:

- Rename its **friendly name**.
- See its hostname, image, status, home directory and enabled features.
- Set a **launch environment**: variables passed every time you open a terminal from
  the app.
- Choose **launch options**: start in the container's home, reset `PATH`, or run a custom
  command in place of the login shell.
- **Export applications** to your host app menu, or a binary to `~/.local/bin`.
- **Upgrade packages**, **Clone** (the container must be stopped), or
  **Delete** it, optionally together with its isolated home directory.

### Preferences

Open the menu (☰) → **Preferences** (<kbd>Ctrl</kbd>+<kbd>,</kbd>) to choose:

- The **terminal emulator**. Ptyxis, GNOME Terminal, Console, Konsole, Xfce Terminal,
  Tilix, Alacritty, kitty, foot, WezTerm and XTerm are detected automatically. For
  anything else pick *Custom command*, e.g. `myterm --title {title} -e`.
- The **base folder** for isolated homes.
- Whether to **show rootful containers** (asks for your password when you refresh).

### Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| <kbd>Ctrl</kbd>+<kbd>N</kbd> | New container |
| <kbd>Ctrl</kbd>+<kbd>R</kbd> or <kbd>F5</kbd> | Refresh |
| <kbd>Ctrl</kbd>+<kbd>,</kbd> | Preferences |
| <kbd>Ctrl</kbd>+<kbd>Q</kbd> | Quit |

## Troubleshooting

- **"Distrobox Is Not Installed"**: run `./install.sh --deps`, or
  `sudo apt install distrobox podman`.
- **"Could Not List Containers" with Docker**: your user must be allowed to use Docker
  (`sudo usermod -aG docker $USER`, then log out and back in), or use podman.
- **"Not published for arm64/amd64" warning**: that image has no build for your CPU.
  Pick another image or version; several distributions only publish x86-64 images.
- **The terminal closes immediately**: the app keeps the window open when a container
  fails within the first seconds so you can read the error. If nothing appears at all,
  choose a different terminal in Preferences.
- **Something else**: run `distrobox-manager` from a terminal to see error output, and
  check **About → Troubleshooting** for version details. Please report bugs at
  <https://github.com/KeithIMyers/distrobox-gtk-frontend/issues>.

## How it works

The app is a thin layer over the `distrobox` command and your container manager.
Friendly names, launch environments and preferences are stored as JSON in
`~/.config/distrobox-manager/`; the friendly name is also saved as a label on the
container. Everything else lives in distrobox itself, so containers created here work
from the command line and vice versa.

```
distrobox-manager          launcher
distrobox_manager/
  backend.py               builds and runs distrobox commands (no GTK)
  images.py                distribution catalog
  app.py, window.py        application, main window, preferences
  create_dialog.py         new/clone container dialog
  details.py               container page and app export
  widgets.py               shared widgets
install.sh                 per-user installer
```

## License

Distrobox Manager is free software, released under the
[GNU General Public License, version 3](LICENSE) or (at your option) any later version.

Source code: <https://github.com/KeithIMyers/distrobox-gtk-frontend>
