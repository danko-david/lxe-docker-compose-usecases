---
id: TASK-3
title: 'debian-systemd: the TODO marks of containerinit (xrdp, flatpak, snap)'
status: To Do
assignee: []
created_date: '2026-12-18 00:33'
labels: []
dependencies: []
ordinal: 3000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Why: 00-lxe.init.sh marked the xrdp, flatpak and snap installs with a bare TODO and no reason (removed from the code with this ticket). Find out whether they work in the container (xrdp needs a desktop and dbus, snapd needs a systemd that runs squashfs mounts, which an unprivileged container may not allow) and fix or document them.
<!-- SECTION:DESCRIPTION:END -->
