

Purpose: Create a complex container that contains IPFS and can be instructed to handle multiple purposes IPFS can do. Primarily it contains an IPFS node, that can be configured using envvars for various operation modes and for variaous file operations and providing services based on IPFS. Also offer and extra API layer for those extra functionalities over IPFS

The features will highly rely on MFS, every function should be visible on MFS in a specific directory.
All features should be set from ENVVAR and at container start all settings should be set up from envvars, but later user can update these using HTTP API.
And also provide a web interface where a user can set those interactively, and the page of a features also have to show how API can be called by like curl, so it is and admin interface and developer documentation in one shot.
The web interface can have basic auths coming from envvar IPFS_WEB_AUTHS user1:$hash,user2:$hash2

the kubo IPFS instance is runned by a respwaner process because some settings change requires IPFS to restart, so if such configuration happens
we set a flag (with other status flags, need_restart) which if true, notify user on UI to restart the node to take the changes in effect.

All files used to track state should be stored under $IPFS_PATH/lxe-interplanetar/ directory, so it lives with the IPFS data directory itself
also store the subprogram, webapp and other logs here too under $IPFS_PATH/lxe-interplanetar/$unit. If a subsystem has error log there.

other setup envvars:
	- IPFS_PATH= used by kubo, set the homedir for IPFS
	- IPFS_SCRIPT_BEFORE= path for shell script we run before launching IPFS (advanced users can add extra setups before start)
	- IPFS_SCRIPT_ONLINE= path for shell script we run after the ipfs node is ready
	- IPFS_SCRIPT_CLEANUP= path for shell script we before we turn off the node (if container stopping is requested)
	- IPFS_SCRIPT_EXIT= path for shell script after ipfs node is shutted down, and before container exits
	- IPFS_SCRIPT_CRON= /scripts/minutes.sh:* *  * * *;/scripts/hours.sh:10 *  * * *; - add scripts to cron and run them regulalry
		Also crontab lines, one job per line: "0 3 * * * ipfs repo verify" (minute hour day month weekday, then a shell command).
		If we have python script to fetch and manage cron, don't use system cron and also store logs as the application log.
	Each IPFS_SCRIPT_* (and each cron job) can be a path of an executable file, or the shell commands themselves, run by bash:
		IPFS_SCRIPT_BEFORE: 'ipfs config profile apply lowpower', or several lines as a YAML block (|) in docker-compose.
	- IPFS_DAEMON_FLAGS= extra flgs can be added to "ipfs daemon"

add some builtin script to:
	/builtin/refresh_advertise_ip. That should fetch "curl ifconfig.me" and if the primary IP changed, update the advertise IP (remove the previous, update the new) and restart ipfs (ip track file may be stored in $IPFS_PATH/lxe-interplanetar/script_tmp/public_ip)
	and add as a tip in the README examples that you can add this as IPFS_SCRIPT_CRON to tun every minute

Features:
	- Watch for IPNS addresses and keep last N or max size pinned to a specified MFS dir with a specified refresh time.
		Multiple entries can be specified with envvar (IPFS_IPNS_FOLLOW) like: $IPNS_ID:/ipnsfollow/sync_stuffs:600:3,$IPNS_ID2:/ipnsfollow/tinys:100:500Mb,
			It fetches $IPNS_ID in every 600 sec and pins to /ipnsfollow/sync_stuffs/YYYY-MM-DD_HH:mm:ss_$CID and always put a link to /ipnsfollow/sync_stuffs/latest too pinting the newest version. The other path does similar but 100 sec and max 500 Mb (size is te max size of a single slot, so merged file duplication does not count)
	- Share files with nocopy
		IPFS_SHARE= /mnt/storage/share:/shared/share,/mnt/storage/files:/shared/files
		so it walks and watch /mnt/storage/share and puts into /shared/share on mfs
		shares files on ipfs but without adding, using the nocopy mechanism
		also set up a recursive inotify infrastructure that adds missing files and deletes when they no longer available
	- Extra advertise IP
		IPFS_ADVERTISE_IPS=192.168.255.8,10.0.8.1
	- wanted CIDs
		- IPFS_WANTED_CIDS=$CID:/wanted/rare.pdf,$CID2:/wanted/asdf.txt
			Some CIDs not present on the network and it might take a long time to get them.
			So this feature should keep them on the wanted until data appeared on network and can be pinned
			In the API we should track that a CID wanted if is satisfied and we should get a stat that how many pending
	- Forced peering
		IPFS_FORCED_PEERS=/ip4/192.168.5.12/tcp/4001/p2p/PEER_ID,/ip4/10.0.8.44/udp/4001/p2p/PEER_ID2,
		add this peers to the peering list and keep up connection. See the docs, we might have to do active calling "ipfs swarm connect"
	- IPFS_EXPOSE_API
		if it set to true, listen the api on 5001 publicly.
			In doc warn the user they sould not do this only in special cases
	- Publish a specific path on ipns picked from mfs
		IPFS_IPNS_PUBLISH=/:mfs_root:400:3600,/wanted:wanteds:600
		it makes to create mfs_root key and every 400 secound it pick the CID of / and publis walid for 3600 secounds
	- GC interval
		IPFS_GC_INTERVAL=12h ensure that gc called every 12h
	- Traffic control ingress/egress limit.	IPFS_TC_INGRESS_LIMIT=20MB IPFS_TC_EGRESS_LIMIT=20MB
		Install tc and enable ingress and egress limit on the main interface.
	- forward and listen
		enable "ipfs config --json Experimental.Libp2pStreamMounting true" if this feature requested
		IPFS_P2P_LISTEN=vpn|vpn.home.intra.net:1194,web|localhost:80 - this start listen on /x/vpn and forwards to vpn.home.intra.net:1194 and similar with /x/web
		IPFS_P2P_FORWARD=vpn|/ip4/127.0.0.1/tcp/3000|/p2p/PEER_ID - start listening on 3000 tcp and forward connection to PEER_ID's vpn service
	- WebDAV interface that serves /ipfs /ipns and mfs
		IPFS_DAV=false (default option), can be: true,ro true,rw, true,nomfs (enabled but mfs disabled), true,port=6000 (alternative port)

Other function on web interface:
	Walk and edit MFS like file management interface likw we did in tribble
	Add chat functions so nodes can send and receive message, keep the last 100 KB os message (can be set) of peers


