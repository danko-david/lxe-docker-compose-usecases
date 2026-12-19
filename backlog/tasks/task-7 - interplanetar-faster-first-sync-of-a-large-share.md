---
id: TASK-7
title: 'interplanetar: faster first sync of a large share'
status: To Do
assignee: []
created_date: '2026-12-18 20:24'
labels: []
dependencies: []
ordinal: 7000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
A share adds every file with one add request (nocopy, then a filestore check, then files cp). Fine for thousands of files, slow for hundreds of thousands at the first start. An add of the whole directory (ipfs add -r --nocopy) for the first sync, then per-file updates, would be faster; the index already avoids hashing unchanged files again on later starts.
<!-- SECTION:DESCRIPTION:END -->
