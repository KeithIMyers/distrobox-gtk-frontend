# SPDX-License-Identifier: GPL-3.0-or-later
"""Catalog of upstream distro images, taken from distrobox's compatibility list."""

from __future__ import annotations

import re
import threading

from . import backend

# (label, regex) - first match wins.
FAMILIES = [
    ("KDE neon", r"/neon/"),
    ("Linux Mint", r"linuxmint"),
    ("Ubuntu", r"ubuntu"),
    ("Debian", r"debian"),
    ("Fedora", r"fedora"),
    ("Arch Linux", r"archlinux|arch-toolbox|bazzite-arch|blackarch|crystal-linux"),
    ("openSUSE", r"opensuse"),
    ("Alpine", r"alpine"),
    ("CentOS Stream", r"centos"),
    ("Rocky Linux", r"rockylinux"),
    ("AlmaLinux", r"almalinux"),
    ("Red Hat UBI", r"/ubi\d"),
    ("Oracle Linux", r"oraclelinux"),
    ("Amazon Linux", r"amazonlinux"),
    ("Kali Linux", r"kali"),
    ("deepin", r"deepin"),
    ("Void Linux", r"void-linux"),
    ("Gentoo", r"gentoo"),
    ("Wolfi", r"wolfi"),
    ("ALT Linux", r"/alt:"),
    ("Slackware", r"slackware"),
    ("Chimera Linux", r"chimera"),
    ("SteamOS", r"steamos"),
    ("Vanilla OS", r"vanilla-os"),
]

RECOMMENDED = [
    ("Ubuntu 24.04 LTS", r"^docker\.io/library/ubuntu:24\.04$"),
    ("Debian stable (toolbox)", r"^quay\.io/toolbx-images/debian-toolbox:latest$"),
    ("Fedora", r"^quay\.io/fedora/fedora:\d+$"),
    ("Arch Linux", r"^docker\.io/library/archlinux:latest$"),
    ("openSUSE Tumbleweed", r"^registry\.opensuse\.org/opensuse/tumbleweed:latest$"),
    ("Alpine", r"^docker\.io/library/alpine:latest$"),
]

# Used when the compatibility list cannot be fetched (e.g. offline).
FALLBACK = [
    "docker.io/library/ubuntu:24.04",
    "docker.io/library/ubuntu:22.04",
    "quay.io/toolbx/ubuntu-toolbox:latest",
    "quay.io/toolbx-images/debian-toolbox:latest",
    "docker.io/library/debian:testing",
    "quay.io/fedora/fedora:43",
    "quay.io/fedora/fedora:rawhide",
    "docker.io/library/archlinux:latest",
    "registry.opensuse.org/opensuse/tumbleweed:latest",
    "registry.opensuse.org/opensuse/leap:latest",
    "docker.io/library/alpine:latest",
    "quay.io/centos/centos:stream10",
    "quay.io/rockylinux/rockylinux:9",
    "docker.io/library/almalinux:9",
    "docker.io/kalilinux/kali-rolling:latest",
]

_cache: list[str] | None = None
_lock = threading.Lock()


def _natural_key(text: str):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text)]


def compatible_images() -> tuple[list[str], bool]:
    """Returns (images, from_upstream). Blocking; call from a worker thread."""
    global _cache
    with _lock:
        if _cache is not None:
            return _cache, True
        try:
            proc = backend.run(["distrobox", "create", "--compatibility"], timeout=30)
            images = [line.strip() for line in proc.stdout.splitlines()
                      if "/" in line and " " not in line.strip()]
        except Exception:
            images = []
        if len(images) >= 10:
            _cache = images
            return images, True
        return list(FALLBACK), False


def family_of(image: str) -> str:
    for label, pattern in FAMILIES:
        if re.search(pattern, image):
            return label
    return "Other"


def short_title(image: str) -> str:
    """'docker.io/library/ubuntu:24.04' -> 'ubuntu 24.04'."""
    last = image.rsplit("/", 1)[-1]
    repo, _, tag = last.partition(":")
    return f"{repo} {tag}".strip()


def grouped(images: list[str]) -> list[tuple[str, list[str]]]:
    """Images grouped by family, newest tags first, popular families first."""
    groups: dict[str, list[str]] = {}
    for image in images:
        groups.setdefault(family_of(image), []).append(image)
    popular = ["Ubuntu", "Debian", "Fedora", "Arch Linux", "openSUSE", "Alpine"]
    order = popular + [label for label, _ in FAMILIES if label not in popular] + ["Other"]
    result = []
    for label in order:
        if label in groups:
            members = sorted(groups[label], key=lambda i: _natural_key(short_title(i)),
                             reverse=True)
            result.append((label, members))
    return result


def recommended(images: list[str]) -> list[tuple[str, str]]:
    result = []
    for label, pattern in RECOMMENDED:
        matches = [i for i in images if re.search(pattern, i)]
        if matches:
            result.append((label, max(matches, key=_natural_key)))
    return result
