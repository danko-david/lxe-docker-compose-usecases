0.1.0:
	First version: a Kubo IPFS node (0.43.2) set up by environment variables, with a web interface and an HTTP API to change the settings while it runs.
	- Respawner: the daemon is started again when it exits; settings that Kubo reads only at its start (advertised IPs, exposed API, daemon flags) raise need_restart until the node is restarted from the web interface or the API.
	- Follow IPNS names into MFS (IPFS_IPNS_FOLLOW): every version fetched completely into <dir>/<time>_<CID>, <dir>/latest the newest, the newest N or the newest up to a size kept.
	- Share directories without copying (IPFS_SHARE): --nocopy into the filestore, mirrored into MFS, kept up to date with inotify.
	- Wanted CIDs (IPFS_WANTED_CIDS) asked for until they arrive, then copied into MFS; pending and arrived counted.
	- Forced peering (IPFS_FORCED_PEERS), extra advertised IPs (IPFS_ADVERTISE_IPS), the Kubo API on every interface (IPFS_EXPOSE_API).
	- Publish MFS paths on IPNS under keys of their own (IPFS_IPNS_PUBLISH), garbage collection on an interval (IPFS_GC_INTERVAL), traffic limits with tc (IPFS_TC_INGRESS_LIMIT, IPFS_TC_EGRESS_LIMIT).
	- P2P listen and forward of TCP services over libp2p (IPFS_P2P_LISTEN, IPFS_P2P_FORWARD).
	- Scripts before the start, when online, before and after the stop, and on a cron schedule (IPFS_SCRIPT_*); /builtin/refresh_advertise_ip keeps the public IPv4 among the advertised addresses.
	- Web interface on port 5080: a page per feature with its status, its setting and the curl calls of the API; a file manager of MFS; chat between interplanetar nodes, refreshed by itself (every 5 seconds unless chosen otherwise); the logs. Material Design 3 look, light and dark, without loading anything from the internet. Basic auth with bcrypt hashes (IPFS_WEB_AUTHS, made with interplanetar hash).
	- Why the QUIC message about UDP buffer sizes appears and how to make it go away (NET_ADMIN, or the host's net.core.rmem_max), in the README and the compose file.
	- The scripts can be shell commands instead of a path, one line or a block of lines in the compose file; IPFS_SCRIPT_CRON takes crontab lines ("0 3 * * * ipfs repo verify") besides /path:schedule entries.
	- Clearer menu: the group headings stand apart from the pages under them.
	- State, settings and logs in $IPFS_PATH/lxe-interplanetar/, beside the repository.
