---
id: TASK-1
title: Pipeline schedule for the weekly image builds
status: To Do
assignee: []
created_date: '2026-12-18 00:33'
labels: []
dependencies: []
ordinal: 1000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
Why: weekly:<image> jobs run only in a pipeline schedule on master, and none exists yet in GitLab (CI/CD > Schedules, Monday early morning, after the weekly devops-build-image of lxe-module-build-images, which these jobs run in). Until then images get Debian fixes only with a new version.
<!-- SECTION:DESCRIPTION:END -->
