---
id: TASK-6
title: 'interplanetar: run the online tests in a pipeline'
status: To Do
assignee: []
created_date: '2026-12-18 20:24'
labels: []
dependencies: []
ordinal: 6000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
tests/online (./usecases run_tests_online) builds the image and runs nodes; it needs docker and the network and takes minutes, so the pipeline runs only the offline tests. A manual or scheduled job on a runner with docker could run them before a publish.
<!-- SECTION:DESCRIPTION:END -->
