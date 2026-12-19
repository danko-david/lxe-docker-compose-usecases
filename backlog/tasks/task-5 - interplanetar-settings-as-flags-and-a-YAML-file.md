---
id: TASK-5
title: 'interplanetar: settings as flags and a YAML file'
status: To Do
assignee: []
created_date: '2026-12-18 20:24'
labels: []
dependencies: []
ordinal: 5000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
The global policy wants a program's settings as a flag, an environment variable and a YAML key (the Traefik way). SPECIFICATION.md fixes the IPFS_* environment variables and the HTTP API, so 0.1.0 has only those. Decide whether the controller should also take --ipns.follow=... flags and a config file, or whether a container configured by env and API is an exception.
<!-- SECTION:DESCRIPTION:END -->
