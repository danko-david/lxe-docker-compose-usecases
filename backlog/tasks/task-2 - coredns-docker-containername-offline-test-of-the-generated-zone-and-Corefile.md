---
id: TASK-2
title: 'coredns-docker-containername: offline test of the generated zone and Corefile'
status: To Do
assignee: []
created_date: '2026-12-18 00:33'
labels: []
dependencies: []
ordinal: 2000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Why: 1.1.0 was published with a zone file CoreDNS could not parse (a tab before $ORIGIN), found only by running the README examples by hand. The entrypoint writes to fixed paths (/dns, /tmp), so it cannot be run by run_tests; make the paths settable and test the zone and Corefile it writes for DNS_CORE_EXTRA_DATA (static, forwarded, full names), with docker ps faked.
<!-- SECTION:DESCRIPTION:END -->
