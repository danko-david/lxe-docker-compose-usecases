---
id: TASK-8
title: 'interplanetar: follow IPNS of connected nodes without waiting for the DHT'
status: To Do
assignee: []
created_date: '2026-12-18 20:24'
labels: []
dependencies: []
ordinal: 8000
---

## Description

<!-- SECTION:DESCRIPTION:BEGIN -->
IPNS follow resolves through the DHT, so a name published a moment ago resolves only after minutes (seen in the online test). IPNS over pubsub (Ipns.UsePubsub, Pubsub.Enabled) gets a record from connected peers at once; it could be an option of IPFS_IPNS_FOLLOW or switched on when IPFS_FORCED_PEERS is set.
<!-- SECTION:DESCRIPTION:END -->
