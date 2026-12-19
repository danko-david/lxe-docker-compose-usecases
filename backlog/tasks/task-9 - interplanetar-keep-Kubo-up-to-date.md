---
id: TASK-9
title: 'interplanetar: keep Kubo up to date'
status: To Do
assignee: []
created_date: '2026-12-18 20:24'
labels: []
dependencies: []
ordinal: 9000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
KUBO_VERSION is pinned in the Dockerfile (0.43.2). The weekly rebuild refreshes the Debian base, not Kubo. A new Kubo release needs a new version of the image by hand, with the online tests run against it (Kubo changes its API now and then: files ls, filestore, p2p).
<!-- SECTION:DESCRIPTION:END -->
