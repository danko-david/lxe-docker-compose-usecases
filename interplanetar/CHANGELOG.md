0.3.0:
	- Web interface: a dialog with a progress indicator while an operation is pending (upload, copy from IPFS, move, remove, save, restart), with Cancel for uploads and for fetching a CID. A restart waits until the node is online again.
	- An upload that is cancelled or breaks off, through the web interface, the API or WebDAV, no longer leaves a truncated file: the old file stays until all of the new one has arrived. A copy from /ipfs replaces its destination only once the content is found, and stops when the client goes away.
	- WebDAV is on in the example of the README and in the compose file (IPFS_DAV=true, port 5082 only on this machine); the default of the image stays off.
	- How to mount it as a drive on Windows, and to lift its limit of 50 MB a file, in the README and on the WebDAV page.
0.2.0:
	- WebDAV (IPFS_DAV, off by default): /ipfs/<CID>/... and /ipns/<name>/... read-only, the MFS under /mfs/..., to mount with davfs2, rclone or a file manager. Port 5082, the same users as the web interface. Options after true: rw makes /mfs writable (read-only by default), nomfs leaves it out, port=6000 another port. A COPY from /ipfs into /mfs keeps a CID in the node. A page in the web interface with its status and the commands to mount it; GET /api/dav.
	- nginx in front of the web interface, the API and WebDAV: it checks the passwords, cuts off slow clients, limits connections and the size of API requests, streams uploads and downloads, and logs failed requests. The Python servers listen only inside the container and take only what nginx hands on (and interplanetar api).
	- Runs as the user interplanetar (uid 1000, IPFS_UID and IPFS_GID choose others) instead of root, with no capability but NET_ADMIN when given; a repository owned by root is handed over at the first start. The shares and the scripts have to be readable by that user: see "Upgrading from 0.1.0" in the README.
	- A read-only root file system works (read_only: true, tmpfs on /tmp and /run); the compose file drops every capability it does not need.
	- A health check of the container: healthy while the node is online (/healthz on port 5080, without a password).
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
