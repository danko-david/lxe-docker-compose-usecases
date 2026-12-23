# interplanetar

An IPFS node ([Kubo](https://github.com/ipfs/kubo)) that is set up entirely by environment variables
and keeps doing the chores around IPFS for you: following IPNS names, sharing directories without
copying them, waiting for rare CIDs, publishing MFS on IPNS, keeping peers connected, tunnelling TCP
services over libp2p, serving IPFS and MFS over WebDAV. A web interface on port 5080 changes the same settings while it runs, and each
of its pages shows the `curl` call of the HTTP API that does the same: an admin interface and the
developer documentation in one.

Everything a feature produces lands in MFS (the node's own file system, `ipfs files`), so it can be
browsed in the web interface, read with `ipfs files`, and published or pinned like anything else.

## Quick start

```yaml
services:
  ipfs:
    image: lxeu/interplanetar
    restart: unless-stopped
    stop_grace_period: 1m
    read_only: true
    tmpfs:
      - /tmp
      - /run
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    cap_add:
      # the entrypoint hands /ipfs to the user of interplanetar (1000) and becomes that user
      - CHOWN
      - DAC_OVERRIDE
      - SETUID
      - SETGID
      # required for tc, network bandwidth limiting (IPFS_TC_INGRESS_LIMIT, IPFS_TC_EGRESS_LIMIT),
      # and lets QUIC raise its UDP buffers (no "failed to sufficiently increase receive buffer size")
      - NET_ADMIN
    environment:
      IPFS_SHARE: /mnt/share:/shared
      IPFS_GC_INTERVAL: 12h
      # WebDAV on port 5082; true,rw makes MFS writable through it
      IPFS_DAV: 'true'
    ports:
      - 4001:4001/tcp
      - 4001:4001/udp
      # the web interface and WebDAV, only on this machine
      - 127.0.0.1:5080:5080
      - 127.0.0.1:5082:5082
    volumes:
      - ./data/ipfs:/ipfs
      - ./data/share:/mnt/share:ro
```

```bash
docker compose up -d
xdg-open http://127.0.0.1:5080/
curl http://127.0.0.1:5080/api/status
```

The files of `./data/share` appear in MFS under `/shared`, and stay in step with the directory. Mount
the node as a drive through [WebDAV](#webdav): `dav://127.0.0.1:5082/` in a file manager of Linux,
[`net use`](#windows) on Windows.

## How it runs

- The entrypoint starts as root only to hand `/ipfs` (and `/run/interplanetar`) to the user
  `interplanetar` (uid and gid 1000, `IPFS_UID` and `IPFS_GID` choose others), then becomes that
  user, keeping only `NET_ADMIN` when the container has it. Everything after runs as that user:
  `tini`, the controller, Kubo, nginx and the scripts. A repository that root owns, as 0.1.0 left
  it, is handed over at the first start.
- The root file system can be read-only (`read_only: true`): interplanetar writes only into
  `/ipfs` and the tmpfs on `/tmp` and `/run`.
- nginx serves the web interface and the API on port 5080 and WebDAV on its port, in front of the
  Python servers, which listen only inside the container (127.0.0.1:15080, 15082) and take only
  requests nginx hands on. nginx checks the passwords, cuts off clients that send their request
  slower than 30 seconds for the headers or 60 seconds between parts of the body, takes at most
  64 connections from one address (more get 429), and at most 1 MB a request to the API, except
  uploads (`/api/mfs/write`, WebDAV). Uploads and downloads pass through without being stored.
  Failed requests and refused logins are in the `nginx` log. When nginx exits, it is started again.
- The health check of the container (`docker ps`, `docker inspect`) asks `/healthz` on port 5080,
  without a password: healthy while the node is online.
- `interplanetar run` (under `tini`) initialises the repository in `IPFS_PATH`
  (`/ipfs`) if there is none, writes the settings Kubo reads at its start into its config, runs
  `IPFS_SCRIPT_BEFORE` and starts `ipfs daemon`. When the daemon exits it is started again (after
  10 seconds if it crashed).
- Settings that Kubo takes only at its start (`IPFS_ADVERTISE_IPS`, `IPFS_EXPOSE_API`,
  `IPFS_DAEMON_FLAGS`) set the flag `need_restart` when they change; the web interface then shows a
  *Restart the node* button (`POST /api/node/restart`). Every other setting takes effect at once.
- **Settings:** the environment sets them at the start of the container; the web interface and the
  API change them afterwards, and such a change outlives restarts. When an environment variable is
  changed (the container recreated with another value), its new value wins over the one set
  through the API.
- All that interplanetar keeps is in `$IPFS_PATH/lxe-interplanetar/`, beside the repository: the
  settings (`settings/settings.json`), the state of each feature, and a directory per unit (`kubo`,
  `web`, `share`, `ipns_follow`, `wanted`, `cron`, `scripts`, ...) with its `log` and its
  `error.log`. The logs also go to `docker logs`.
- On `docker stop`, `IPFS_SCRIPT_CLEANUP` runs while the daemon still runs, then the daemon stops,
  then `IPFS_SCRIPT_EXIT` runs. Give it the time: `stop_grace_period: 1m`.

## Settings

A list setting has entries separated by `,` (`;` for the cron), and fields within an entry
separated by `:` (`|` for p2p). Durations are seconds or a number with `s`, `m`, `h`, `d` (`12h`);
sizes are bytes or a number with `KB`, `MB`, `GB`, `TB`, counted in 1024s (`500MB`).

| Variable | Example | What it does |
| :--- | :--- | :--- |
| `IPFS_IPNS_FOLLOW` | `$IPNS:/ipnsfollow/sync_stuffs:600:3,$IPNS2:/ipnsfollow/tinys:100:500MB` | Resolves the IPNS name every 600 seconds. A new value is fetched completely and copied to `/ipnsfollow/sync_stuffs/YYYY-MM-DD_HH:MM:SS_<CID>`, and `latest` beside it is the newest. Keeps the newest 3 versions (3 when not given), or with a size the newest versions whose sizes add up to at most that, each counted with its own size (what versions share is counted in each); the newest is always kept. |
| `IPFS_SHARE` | `/mnt/storage/share:/shared/share,/mnt/storage/files:/shared/files` | Adds the files of the directory with `--nocopy` (the filestore keeps where the bytes are, not a copy) and mirrors them in the MFS directory. inotify adds new and changed files and removes deleted ones; a full sync runs at every start of the node and every hour. Symbolic links are not followed. |
| `IPFS_ADVERTISE_IPS` | `192.168.255.8,10.0.8.1` | Addresses announced besides the node's own (`Addresses.AppendAnnounce`), on port 4001, TCP and QUIC. Restart. |
| `IPFS_WANTED_CIDS` | `$CID:/wanted/rare.pdf,$CID2:/wanted/asdf.txt` | Asks the network for each CID until all of it has arrived (each try 5 minutes, then again 30 seconds later), then copies it to the MFS path. `GET /api/wanted` counts the pending ones. |
| `IPFS_FORCED_PEERS` | `/ip4/192.168.5.12/tcp/4001/p2p/$PEER,/ip4/10.0.8.44/udp/4001/quic-v1/p2p/$PEER2` | Peers kept connected (`Peering.Peers`, changed in the running node too), and dialled every minute when they are not. |
| `IPFS_EXPOSE_API` | `true` | The Kubo RPC API on port 5001 of every interface, not only inside the container. Restart. **Whoever reaches it controls the node completely, without a password**: only for a tool that needs it, on a network you trust. |
| `IPFS_IPNS_PUBLISH` | `/:mfs_root:400:3600,/wanted:wanteds:600` | Creates the key `mfs_root` if it does not exist and publishes the CID of MFS `/` under it every 400 seconds, valid for 3600 seconds (Kubo's default when not given). |
| `IPFS_GC_INTERVAL` | `12h` | Garbage collection (`ipfs repo gc`) this often, the first one interval after the start. What is in MFS stays. |
| `IPFS_TC_INGRESS_LIMIT`, `IPFS_TC_EGRESS_LIMIT` | `20MB` | Limits what the main interface of the container receives and sends, in bytes per second. Needs `cap_add: [NET_ADMIN]`. |
| `IPFS_P2P_LISTEN` | `vpn\|vpn.home.intra.net:1194,web\|localhost:80` | Other peers can open `/x/vpn` of this node; each stream is connected to `vpn.home.intra.net:1194`. |
| `IPFS_P2P_FORWARD` | `vpn\|/ip4/0.0.0.0/tcp/3000\|/p2p/$PEER` | Listens on port 3000 of the container and connects each connection to `/x/vpn` of the peer. Use `0.0.0.0` and publish the port to reach it from outside the container. |
| `IPFS_DAV` | `true,rw,port=5082` | WebDAV, off by default (`false`). `true`: on port 5082, `/ipfs/<CID>/...` and `/ipns/<name>/...` read-only, `/mfs/...` the MFS, read-only too. Options after `true`, separated by commas: `rw` makes `/mfs` writable (`ro`, the default, keeps it read-only), `nomfs` leaves `/mfs` out, `port=6000` listens on another port. Same users as the web interface. See [WebDAV](#webdav). |
| `IPFS_CHAT_KEEP` | `100KB` | How much of the chat with each peer is kept (100KB by default). |
| `IPFS_DAEMON_FLAGS` | `--enable-gc --routing=autoclient` | Extra flags of `ipfs daemon`. Restart. |

Set only by the environment, shown but not changed by the web interface:

| Variable | What it does |
| :--- | :--- |
| `IPFS_UID`, `IPFS_GID` | The user that runs interplanetar, owns `/ipfs` and has to be able to read the shares, 1000 by default. `IPFS_UID=0` runs everything as root, as 0.1.0 did. |
| `IPFS_PATH` | The repository, `/ipfs` by default. Kubo's filestore takes files only from under the parent directory of `IPFS_PATH`, so with the default a share can be anywhere; keep it one level under `/`. |
| `IPFS_WEB_AUTHS` | `user1:$hash1,user2:$hash2`, bcrypt hashes. Without it the web interface and the API ask for no password. |
| `IPFS_SCRIPT_BEFORE` | Run before every start of the daemon, after the repository is initialised and configured: the place for `ipfs config` of your own. |
| `IPFS_SCRIPT_ONLINE` | Run every time the daemon has started and answers. |
| `IPFS_SCRIPT_CLEANUP` | Run when the container is stopped, while the daemon still runs. |
| `IPFS_SCRIPT_EXIT` | Run after the daemon has stopped, before the container exits. |
| `IPFS_SCRIPT_CRON` | Run on a cron schedule (minute hour day month weekday, UTC) by interplanetar itself; their output is in the `cron` log. One job per line in crontab form, `*/5 * * * * <shell command>`, or entries `/scripts/minutes.sh:* * * * *;/scripts/hours.sh:10 * * * *`. A job that is still running when it is due again is skipped. |

Each script is either the path of an executable file (`/scripts/before.sh`), or shell commands that
bash runs, one line or many: `IPFS_SCRIPT_BEFORE: ipfs config profile apply lowpower`, or a YAML
block (`|`) in the compose file. Commands run like a script without `set -e`: the exit status is the
last command's; start the block with `set -e` to stop at the first failure. The scripts run in the
container with its environment, `ipfs` reaches the running daemon, and
`interplanetar api <method> <path> [body]` reaches the API without a password. Their output is in
the `scripts` log (`cron` for the scheduled ones).

## Web interface and API

Port 5080. The pages: an overview with the restart button, a file manager of MFS (browse, upload,
download, move, remove, copy a CID in), chat, a page per feature (status, setting, API calls), the
scripts, and the logs. `GET /api/` lists every call; the most used:

```bash
curl http://127.0.0.1:5080/api/status                      # online, peer ID, need_restart, wanted pending
curl http://127.0.0.1:5080/api/settings                    # every setting with its value
curl -X PUT http://127.0.0.1:5080/api/settings/IPFS_GC_INTERVAL --data-binary 6h
curl -X POST http://127.0.0.1:5080/api/settings/IPFS_WANTED_CIDS/add --data-binary 'bafy...:/wanted/rare.pdf'
curl -X POST http://127.0.0.1:5080/api/settings/IPFS_WANTED_CIDS/remove --data-binary 'bafy...:/wanted/rare.pdf'
curl -X POST http://127.0.0.1:5080/api/node/restart
curl http://127.0.0.1:5080/api/wanted                      # the wanted CIDs, pending and arrived
curl 'http://127.0.0.1:5080/api/mfs/ls?path=/shared'
curl --data-binary @notes.txt 'http://127.0.0.1:5080/api/mfs/write?path=/notes/notes.txt'
curl http://127.0.0.1:5080/api/logs/kubo
```

A wrong value is refused with what is wrong in it (`400 {"error": "\"nope\" is not an IP address"}`).

### Passwords

Make the hash in the image, then put the line into `IPFS_WEB_AUTHS`. In a compose file, write every
`$` of the hash as `$$` (the command prints that form too):

```bash
docker run --rm -it --entrypoint interplanetar lxeu/interplanetar hash admin
```

```yaml
    environment:
      IPFS_WEB_AUTHS: admin:$$2y$$10$$...
```

```bash
curl -u admin:password http://127.0.0.1:5080/api/status
```

Basic auth sends the password with every request: over a network, put a TLS proxy in front of the
port.

### Chat

Interplanetar nodes can send each other short messages (up to 4 KiB, at most 30 a minute from one
peer) over the libp2p protocol `/x/lxe-interplanetar-chat/1`. The *Chat* page, or:

```bash
curl -X POST http://127.0.0.1:5080/api/chat/12D3KooW... --data-binary 'Hello from the other side'
curl http://127.0.0.1:5080/api/chat/12D3KooW...
```

## WebDAV

With `IPFS_DAV=true` the node is a WebDAV server on port 5082 (publish it: `127.0.0.1:5082:5082`):

| Path | |
| :--- | :--- |
| `/ipfs/<CID>/...` | Any content of IPFS by its CID, fetched from the network when it is not in the node. Read-only. `/ipfs/` itself lists nothing: open a directory by its CID. |
| `/ipns/<name>/...` | What an IPNS name points to now (resolved at most once a minute). Read-only. `/ipns/` lists the keys of the node. |
| `/mfs/...` | The node's MFS, the same as the *Files* page. Read-only unless `IPFS_DAV=true,rw`; left out with `nomfs`. |

```bash
sudo apt install davfs2
sudo mount -t davfs http://127.0.0.1:5082/ /mnt/ipfs
ls /mnt/ipfs/ipfs/bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi/
rclone copy --webdav-url http://127.0.0.1:5082/ :webdav:mfs/shared ./shared
curl -T notes.txt http://127.0.0.1:5082/mfs/notes/notes.txt              # with rw
curl -X COPY -H 'Destination: /mfs/keep/rare.pdf' http://127.0.0.1:5082/ipfs/bafy.../rare.pdf
```

In GNOME Files or Dolphin, type `dav://127.0.0.1:5082/` into the address bar. A file is read in
parts (`Range`), so a video plays from the middle without fetching the whole of it. A `COPY` from
`/ipfs` into `/mfs` keeps the CID in the node, as the *Copy here* of the web interface does.

### Windows

Mount it as a drive, `I:` here, in a command prompt of a normal user:

```bat
net use I: http://127.0.0.1:5082 /persistent:yes
```

`127.0.0.1` is right when the container runs on the same machine (Docker Desktop); `net use I: /delete`
takes the drive away again. To copy files onto it, set `IPFS_DAV=true,rw`; only `mfs` in it is
writable. Two limits come from Windows (its WebClient service), not from interplanetar:

- Files over 50 MB are refused. Raise the limit to 4 GB, the most Windows can do, in a command
  prompt run as administrator:

  ```bat
  reg add "HKLM\SYSTEM\CurrentControlSet\Services\WebClient\Parameters" /v FileSizeLimitInBytes /t REG_DWORD /d 4294967295 /f && net stop WebClient && net start WebClient
  ```

  If it says that the service was not started, only `net start WebClient` is left to do.
- With `IPFS_WEB_AUTHS`, Windows sends the password only over https: put a TLS proxy in front, or
  allow it over plain http with the same command and `/v BasicAuthLevel /t REG_DWORD /d 2`.

### Passwords and writing

nginx serves it and asks for the users of `IPFS_WEB_AUTHS`; without them, for no password, like
the web interface. Over a network, put a TLS proxy in front of it (`davs://`). With `rw`, the server answers `LOCK`
(Finder and Windows mount read-only without it) but locks nothing: two clients writing the same file
at once overwrite each other. Properties a client sets (`PROPPATCH`) are not kept.

## Examples

### Mirror what another node publishes

On the publishing node, publish MFS `/` every 5 minutes under the key `mfs_root`:

```yaml
    environment:
      IPFS_IPNS_PUBLISH: /:mfs_root:300:86400
```

Its IPNS name is in the *Publish on IPNS* page (`GET /api/ipns_publish`). On the following node,
keep the newest 3 versions, and the publisher connected so its blocks come fast:

```yaml
    environment:
      IPFS_IPNS_FOLLOW: k51qzi5uqu5d...:/mirror/peer1:600:3
      IPFS_FORCED_PEERS: /dns4/peer1.example.net/tcp/4001/p2p/12D3KooW...
```

`/mirror/peer1/latest` is always the newest version.

### Wait for rare files

```yaml
    environment:
      IPFS_WANTED_CIDS: bafybei...:/wanted/rare.pdf,bafkrei...:/wanted/notes.txt
```

```bash
curl http://127.0.0.1:5080/api/wanted     # {"pending": 1, "satisfied": 1, "items": [...]}
```

### Reach a service of another node through IPFS

Node A, the one with the service, offers its SSH server:

```yaml
    environment:
      IPFS_P2P_LISTEN: ssh|host.docker.internal:22
    extra_hosts:
      - host.docker.internal:host-gateway
```

Node B makes it reachable on its own port 2222:

```yaml
    environment:
      IPFS_P2P_FORWARD: ssh|/ip4/0.0.0.0/tcp/2222|/p2p/12D3KooW...A
    ports:
      - 127.0.0.1:2222:2222
```

```bash
ssh -p 2222 user@127.0.0.1
```

### Behind a changing public IP

When the public address of the machine changes (a home connection), let the built-in script keep it
among the advertised addresses: it asks `https://ifconfig.me` every minute and, when the address
changed, replaces the old one in `IPFS_ADVERTISE_IPS` and restarts the node.

```yaml
    environment:
      IPFS_SCRIPT_CRON: '* * * * * /builtin/refresh_advertise_ip'
```

`IP_ECHO_URL` names another service that answers with the address alone. The last address seen is
in `$IPFS_PATH/lxe-interplanetar/script_tmp/public_ip`.

### Scripts of your own

The commands can stand in the compose file itself, for example to run the node with less memory
and no public gateway, and to check the repository every night:

```yaml
    environment:
      # one command
      IPFS_SCRIPT_ONLINE: echo "online as $$(ipfs id -f '<id>')"
      # several lines: a YAML block
      IPFS_SCRIPT_BEFORE: |
        set -e
        ipfs config profile apply lowpower
        ipfs config Addresses.Gateway /ip4/127.0.0.1/tcp/8080
      # crontab lines: minute hour day month weekday command (UTC)
      IPFS_SCRIPT_CRON: |
        0 3 * * * ipfs repo verify
        */10 * * * * /scripts/report.sh
    volumes:
      - ./scripts:/scripts:ro
```

Write a `$` as `$$` in a compose file, or compose replaces it with its own variable. A longer script
is better kept as a file: mount it and name its path, as `/scripts/report.sh` above
(`chmod +x` it).

### Share a large directory

```yaml
    environment:
      IPFS_SHARE: /mnt/media:/media
    volumes:
      - /srv/media:/mnt/media:ro
```

Each file is hashed once when it is first seen or changed; the repository grows only by the
directory structure and the hashes. A directory tree with many subdirectories needs one inotify
watch each: raise `fs.inotify.max_user_watches` on the host if the `share` log says so.

### Limit the traffic

```yaml
    cap_add:
      - NET_ADMIN
    environment:
      IPFS_TC_INGRESS_LIMIT: 5MB
      IPFS_TC_EGRESS_LIMIT: 2MB
```

## Upgrading from 0.1.0

- interplanetar no longer runs as root but as uid 1000 (`IPFS_UID`). The repository is handed to
  it at the first start, which takes a while for a large one. **The shared directories
  (`IPFS_SHARE`) and the scripts have to be readable by that user**, the scripts executable;
  choose `IPFS_UID`/`IPFS_GID` to match their owner on the host. Scripts that need root
  (installing packages in `IPFS_SCRIPT_BEFORE`) no longer can: build an image of your own on top,
  or set `IPFS_UID=0`.
- Take over `read_only`, `tmpfs`, `security_opt`, `cap_drop` and `cap_add` of the compose file
  above. Without `cap_drop` the container works the same, with more rights than it needs.
- The API takes requests only through port 5080. Scripts in the container keep using
  `interplanetar api`, which reaches it from the inside.

## Ports and volumes

| | |
| :--- | :--- |
| `4001/tcp`, `4001/udp` | The IPFS swarm (TCP, QUIC). Publish them for others to reach the node. |
| `5080/tcp` | The web interface and the HTTP API of interplanetar, through nginx. `/healthz` is the health check. |
| `5082/tcp` | WebDAV, only with `IPFS_DAV=true` (another port with `port=`). |
| `5001/tcp` | The Kubo RPC API, only with `IPFS_EXPOSE_API=true`. |
| `/ipfs` | The repository (`IPFS_PATH`) with `lxe-interplanetar/`, owned by `IPFS_UID`. Keep it on a volume. |
| `/run`, `/tmp` | tmpfs, with a read-only root: the config of nginx, temporary files. |

### UDP buffers of QUIC

Without `NET_ADMIN` Kubo logs `failed to sufficiently increase receive buffer size (was: 208 kiB,
wanted: 7168 kiB, got: 416 kiB)`: QUIC wants bigger UDP buffers than the kernel allows, and works
slower with the small ones. With `cap_add: [NET_ADMIN]` it raises them for its own sockets. The
limit itself (`net.core.rmem_max`, `net.core.wmem_max`) belongs to the host, not to the container:
Docker refuses `--sysctl net.core.rmem_max`. To keep the container without `NET_ADMIN`, raise it on
the host instead:

```bash
printf 'net.core.rmem_max=7500000\nnet.core.wmem_max=7500000\n' | sudo tee /etc/sysctl.d/90-quic-buffers.conf
sudo sysctl --system
```

## Source

Built by [lxe-docker-compose-usecases](https://github.com/danko-david/lxe-docker-compose-usecases);
the requirements are in [SPECIFICATION.md](SPECIFICATION.md).
