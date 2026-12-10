# SPDX-License-Identifier: GPL-3.0-or-later
"""Everything that talks to distrobox, the container manager and the terminal.

No GTK imports here, so this module can be exercised from a plain shell.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")
HOSTNAME_RE = re.compile(r"^[a-zA-Z0-9]([a-zA-Z0-9.-]{0,62}[a-zA-Z0-9])?$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

DISPLAY_NAME_LABEL = "distrobox-manager.display-name"


class BackendError(Exception):
    pass


# --------------------------------------------------------------------- helpers

def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    path = Path(base) / "distrobox-manager"
    path.mkdir(parents=True, exist_ok=True)
    return path


def run(argv, timeout=60, env=None) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        env=env,
    )


def have_distrobox() -> bool:
    return shutil.which("distrobox") is not None


def distrobox_version() -> str:
    try:
        out = run(["distrobox", "version"], timeout=10).stdout
        return out.split(":")[-1].strip()
    except Exception:
        return ""


def container_manager() -> str | None:
    """Mirror distrobox's own autodetection order."""
    forced = os.environ.get("DBX_CONTAINER_MANAGER", "")
    if forced and forced != "autodetect" and shutil.which(forced):
        return forced
    for candidate in ("podman", "podman-launcher", "docker", "lilipod"):
        if shutil.which(candidate):
            return candidate
    return None


def host_arch() -> str:
    """Host architecture in OCI naming (amd64 / arm64)."""
    machine = platform.machine().lower()
    return {"x86_64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(machine, machine)


def has_nvidia() -> bool:
    return shutil.which("nvidia-smi") is not None or os.path.exists("/proc/driver/nvidia")


def root_env() -> dict:
    """Environment for rootful calls made without a terminal: use polkit."""
    env = dict(os.environ)
    if shutil.which("pkexec"):
        env["DBX_SUDO_PROGRAM"] = "pkexec"
    return env


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:60]


# -------------------------------------------------------------------- settings

class JsonStore:
    filename = "store.json"
    defaults: dict = {}

    def __init__(self):
        self.path = config_dir() / self.filename
        self.data = dict(self.defaults)
        try:
            self.data.update(json.loads(self.path.read_text()))
        except (OSError, ValueError):
            pass

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2))
        tmp.replace(self.path)


class Settings(JsonStore):
    filename = "settings.json"
    defaults = {
        "terminal": "auto",
        "custom_terminal": "",
        "home_base": "~/distrobox",
        "show_root": False,
    }

    def __getitem__(self, key):
        return self.data.get(key, self.defaults.get(key))

    def __setitem__(self, key, value):
        self.data[key] = value
        self.save()

    def home_for(self, name: str) -> str:
        return os.path.join(os.path.expanduser(self["home_base"] or "~/distrobox"), name)


class MetaStore(JsonStore):
    """Per-container data distrobox itself has no place for.

    Keys per container: display_name, launch_env [[k, v]...], create_env,
    no_workdir, clean_path, command.
    """

    filename = "containers.json"

    def get(self, name: str) -> dict:
        return self.data.get(name, {})

    def update(self, name: str, **values):
        self.data.setdefault(name, {}).update(values)
        self.save()

    def remove(self, name: str):
        if self.data.pop(name, None) is not None:
            self.save()


# ------------------------------------------------------------------ containers

@dataclass
class Container:
    name: str
    id: str = ""
    image: str = ""
    status_text: str = ""
    running: bool = False
    root: bool = False
    hostname: str = ""
    home: str = ""            # custom HOME, empty when the host home is shared
    nvidia: bool = False
    init: bool = False
    created: str = ""
    label_name: str = ""      # friendly name stored as a container label
    env: dict = field(default_factory=dict)

    @property
    def isolated(self) -> bool:
        return bool(self.home)

    def signature(self):
        return (self.name, self.id, self.status_text, self.running, self.root, self.home)


def _parse_list(output: str, root: bool) -> list[Container]:
    containers = []
    for line in output.splitlines():
        parts = [p.strip() for p in ANSI_RE.sub("", line).split("|")]
        if len(parts) < 4 or parts[0] == "ID":
            continue
        cid, name, status, image = parts[:4]
        low = status.lower()
        running = low.startswith("up") or low.startswith("running")
        containers.append(Container(name=name, id=cid, image=image, status_text=status,
                                    running=running, root=root))
    return containers


def _enrich(containers: list[Container]):
    """Fill in details from `<manager> inspect` (rootless containers only)."""
    manager = container_manager()
    if not manager or not containers:
        return
    try:
        proc = run([manager, "inspect", *[c.name for c in containers]], timeout=30)
        data = json.loads(proc.stdout or "[]")
    except Exception:
        return
    by_name = {str(item.get("Name", "")).lstrip("/"): item for item in data}
    for c in containers:
        item = by_name.get(c.name)
        if not item:
            continue
        cfg = item.get("Config") or {}
        env = {}
        for entry in cfg.get("Env") or []:
            key, _, value = entry.partition("=")
            env[key] = value
        c.env = env
        c.hostname = cfg.get("Hostname", "") or ""
        c.created = str(item.get("Created", ""))[:19].replace("T", " ")
        if "DISTROBOX_HOST_HOME" in env and env.get("HOME") != env["DISTROBOX_HOST_HOME"]:
            c.home = env.get("HOME", "")
        c.label_name = (cfg.get("Labels") or {}).get(DISPLAY_NAME_LABEL, "")
        args = [str(a) for a in (cfg.get("Entrypoint") or []) + (item.get("Args") or [])
                + (cfg.get("Cmd") or [])]
        c.nvidia = _flag_on(args, "--nvidia")
        c.init = _flag_on(args, "--init")
        state = (item.get("State") or {}).get("Status")
        if state:
            c.running = state == "running"


def _flag_on(args: list[str], flag: str) -> bool:
    for i, arg in enumerate(args[:-1]):
        if arg == flag:
            return args[i + 1].strip('"') == "1"
    return False


def list_containers(include_root: bool = False) -> list[Container]:
    if not have_distrobox():
        raise BackendError("distrobox is not installed")
    proc = run(["distrobox", "list", "--no-color"], timeout=30)
    if proc.returncode != 0:
        raise BackendError(ANSI_RE.sub("", proc.stderr or proc.stdout).strip()
                           or "distrobox list failed")
    containers = _parse_list(proc.stdout, root=False)
    _enrich(containers)
    if include_root:
        try:
            proc = run(["distrobox", "list", "--no-color", "--root"], timeout=120, env=root_env())
            if proc.returncode == 0:
                containers += _parse_list(proc.stdout, root=True)
        except subprocess.TimeoutExpired:
            pass
    return containers


def start_container(name: str) -> subprocess.CompletedProcess:
    manager = container_manager()
    if not manager:
        raise BackendError("No container manager (podman, docker or lilipod) found")
    return run([manager, "start", name], timeout=60)


# -------------------------------------------------------------- command lines

@dataclass
class CreateSpec:
    name: str = ""
    image: str = ""
    display_name: str = ""
    hostname: str = ""
    home: str = ""                       # empty = share the host home
    clone: str = ""                      # clone this container instead of using image
    nvidia: bool = False
    init: bool = False
    root: bool = False
    pull: bool = False
    no_entry: bool = False
    unshare_all: bool = False
    unshare_netns: bool = False
    unshare_ipc: bool = False
    unshare_process: bool = False
    unshare_devsys: bool = False
    unshare_groups: bool = False
    platform: str = ""
    env: list = field(default_factory=list)       # [(key, value)]
    volumes: list = field(default_factory=list)   # ["/host:/container[:ro]"]
    packages: str = ""
    init_hooks: str = ""
    pre_init_hooks: str = ""
    additional_flags: str = ""


def create_argv(spec: CreateSpec) -> list[str]:
    argv = ["distrobox", "create", "--yes", "--name", spec.name]
    if spec.clone:
        argv += ["--clone", spec.clone]
    else:
        argv += ["--image", spec.image]
    if spec.hostname:
        argv += ["--hostname", spec.hostname]
    if spec.home:
        argv += ["--home", os.path.expanduser(spec.home)]
    for enabled, flag in (
        (spec.nvidia, "--nvidia"), (spec.init, "--init"), (spec.root, "--root"),
        (spec.pull, "--pull"), (spec.no_entry, "--no-entry"),
        (spec.unshare_all, "--unshare-all"),
        (spec.unshare_netns and not spec.unshare_all, "--unshare-netns"),
        (spec.unshare_ipc and not spec.unshare_all, "--unshare-ipc"),
        (spec.unshare_process and not spec.unshare_all, "--unshare-process"),
        (spec.unshare_devsys and not spec.unshare_all, "--unshare-devsys"),
        (spec.unshare_groups and not spec.unshare_all, "--unshare-groups"),
    ):
        if enabled:
            argv.append(flag)
    if spec.platform:
        argv += ["--platform", spec.platform]
    for volume in spec.volumes:
        if volume.strip():
            argv += ["--volume", os.path.expanduser(volume.strip())]
    if spec.packages.strip():
        argv += ["--additional-packages", spec.packages.strip()]
    if spec.pre_init_hooks.strip():
        argv += ["--pre-init-hooks", spec.pre_init_hooks.strip()]
    if spec.init_hooks.strip():
        argv += ["--init-hooks", spec.init_hooks.strip()]
    # distrobox-create evals additional flags, so values are shell-quoted here.
    for key, value in spec.env:
        argv += ["--additional-flags", "--env " + shlex.quote(f"{key}={value}")]
    if spec.display_name and not spec.clone:
        argv += ["--additional-flags",
                 "--label " + shlex.quote(f"{DISPLAY_NAME_LABEL}={spec.display_name}")]
    if spec.additional_flags.strip():
        argv += ["--additional-flags", spec.additional_flags.strip()]
    return argv


def enter_argv(name: str, root: bool = False, env=(), no_workdir: bool = False,
               clean_path: bool = False, command: str = "") -> list[str]:
    argv = ["distrobox", "enter"]
    if root:
        argv.append("--root")
    if no_workdir:
        argv.append("--no-workdir")
    if clean_path:
        argv.append("--clean-path")
    # distrobox-enter does not eval these; one flag per variable keeps values
    # containing spaces intact.
    for key, value in env:
        argv += ["--additional-flags", f"--env {key}={value}"]
    argv.append(name)
    if command.strip():
        argv += ["--", *shlex.split(command)]
    return argv


def rm_argv(name: str, root: bool = False) -> list[str]:
    return ["distrobox", "rm", "--force"] + (["--root"] if root else []) + [name]


def remove_home(path: str):
    """Delete a container's isolated home. `distrobox rm --force --rm-home`
    never removes it (the prompt defaults to No), so it is done here."""
    target = Path(path).expanduser().resolve()
    host_home = Path.home().resolve()
    if target == host_home or target in host_home.parents or len(target.parts) < 3:
        raise BackendError(f"Refusing to delete {target}")
    if target.is_dir():
        shutil.rmtree(target)


def stop_argv(name: str, root: bool = False) -> list[str]:
    return ["distrobox", "stop", "--yes"] + (["--root"] if root else []) + [name]


def upgrade_argv(name: str, root: bool = False) -> list[str]:
    return ["distrobox", "upgrade"] + (["--root"] if root else []) + [name]


# ------------------------------------------------------------------- terminals

# (id, label, argv prefix; "{title}" is substituted, the command is appended)
TERMINALS = [
    ("ptyxis", "Ptyxis", ["ptyxis", "--new-window", "-T", "{title}", "--"]),
    ("gnome-terminal", "GNOME Terminal", ["gnome-terminal", "--title", "{title}", "--"]),
    ("kgx", "GNOME Console", ["kgx", "-T", "{title}", "-e"]),
    ("konsole", "Konsole", ["konsole", "-p", "tabtitle={title}", "-e"]),
    ("xfce4-terminal", "Xfce Terminal", ["xfce4-terminal", "-T", "{title}", "-x"]),
    ("tilix", "Tilix", ["tilix", "-t", "{title}", "-e"]),
    ("alacritty", "Alacritty", ["alacritty", "-T", "{title}", "-e"]),
    ("kitty", "kitty", ["kitty", "-T", "{title}"]),
    ("foot", "foot", ["foot", "-T", "{title}"]),
    ("wezterm", "WezTerm", ["wezterm", "start", "--"]),
    ("xterm", "XTerm", ["xterm", "-T", "{title}", "-e"]),
    ("x-terminal-emulator", "System default", ["x-terminal-emulator", "-e"]),
]


def detect_terminals() -> list[tuple[str, str]]:
    return [(tid, label) for tid, label, _ in TERMINALS if shutil.which(tid)]


def _terminal_prefix(settings: Settings, title: str) -> list[str]:
    choice = settings["terminal"]
    if choice == "custom" and settings["custom_terminal"].strip():
        return [part.replace("{title}", title)
                for part in shlex.split(settings["custom_terminal"])]
    table = {tid: prefix for tid, _, prefix in TERMINALS}
    if choice not in table or not shutil.which(choice):
        found = detect_terminals()
        if not found:
            raise BackendError("No terminal emulator found. Set one in Preferences.")
        choice = found[0][0]
    return [part.replace("{title}", title) for part in table[choice]]


def launch_in_terminal(settings: Settings, title: str, argv: list[str], hold: str = "on-error"):
    """Run argv in a new terminal window.

    hold: "on-error" keeps the window open when the command fails quickly
    (so the error can be read), "always" waits for Enter before closing.
    """
    command = shlex.join(argv)
    if hold == "always":
        script = (f"{command}; rc=$?; printf '\\n[exit status %s] Press Enter to close… ' \"$rc\"; "
                  "read -r _")
    else:
        script = (f"start=$(date +%s); {command}; rc=$?; "
                  "if [ \"$rc\" -ne 0 ] && [ $(( $(date +%s) - start )) -lt 30 ]; then "
                  "printf '\\n[exit status %s] Press Enter to close… ' \"$rc\"; read -r _; fi")
    full = _terminal_prefix(settings, title) + ["sh", "-c", script]
    try:
        subprocess.Popen(full, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as exc:
        raise BackendError(f"Could not start terminal: {exc}") from exc


# ---------------------------------------------------------------- applications

_LIST_APPS_SCRIPT = r"""
for f in /usr/share/applications/*.desktop /usr/local/share/applications/*.desktop; do
  [ -f "$f" ] || continue
  grep -q '^NoDisplay=true' "$f" && continue
  n=$(grep -m1 '^Name=' "$f" | cut -d= -f2-)
  printf 'APP|%s|%s\n' "$f" "$n"
done
"""


def list_apps(name: str) -> list[dict]:
    """Desktop applications installed inside a container (starts it if needed)."""
    proc = run(["distrobox", "enter", "--no-tty", name, "--", "sh", "-c", _LIST_APPS_SCRIPT],
               timeout=600)
    apps = []
    for line in proc.stdout.splitlines():
        if not line.startswith("APP|"):
            continue
        _, path, label = (line.split("|", 2) + [""])[:3]
        stem = Path(path).stem
        apps.append({"path": path, "id": stem, "name": label or stem,
                     "exported": exported_app_path(name, stem).exists()})
    if proc.returncode != 0 and not apps:
        raise BackendError(ANSI_RE.sub("", proc.stderr).strip() or "Could not list applications")
    return sorted(apps, key=lambda a: a["name"].lower())


def exported_app_path(container: str, app_id: str) -> Path:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "applications" / f"{container}-{app_id}.desktop"


def export_app_argv(name: str, desktop_path: str, delete: bool = False) -> list[str]:
    argv = ["distrobox", "enter", "--no-tty", name, "--", "distrobox-export", "--app", desktop_path]
    return argv + (["--delete"] if delete else [])


def export_bin_argv(name: str, binary: str, delete: bool = False) -> list[str]:
    argv = ["distrobox", "enter", "--no-tty", name, "--", "distrobox-export", "--bin", binary,
            "--export-path", os.path.expanduser("~/.local/bin")]
    return argv + (["--delete"] if delete else [])


# ---------------------------------------------------------------- image checks

def image_architectures(image: str) -> set[str]:
    """Architectures an image is published for; empty set when unknown."""
    manager = container_manager()
    if manager == "docker":
        argv = ["docker", "manifest", "inspect", "-v", image]
    elif manager in ("podman", "podman-launcher") and shutil.which("skopeo"):
        argv = ["skopeo", "inspect", "--raw", f"docker://{image}"]
    elif manager in ("podman", "podman-launcher"):
        argv = [manager, "manifest", "inspect", f"docker://{image}"]
    else:
        return set()
    try:
        data = json.loads(run(argv, timeout=25).stdout)
    except Exception:
        return set()
    found: set[str] = set()

    def walk(node):
        if isinstance(node, dict):
            arch = node.get("architecture")
            if isinstance(arch, str) and arch != "unknown":
                found.add(arch)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    return found
