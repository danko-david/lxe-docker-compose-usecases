# coredns-docker-containername

A CoreDNS-based DNS server that resolves the names of Docker containers to their IP addresses, and
serves zone files and records of your own beside them. It is especially useful when Docker runs in
a routed network, where the containers' addresses are reachable from other machines.

## Features

- **Docker names:** every running container under its names (container name, network aliases),
  updated as containers start and stop.
- **Static zones:** zone files of your own, mounted into the container, reloaded when they change.
- **Extra records:** records given in an environment variable, without a zone file.
- **Forwarding:** a name can stand for another DNS server, which answers for everything below it,
  so DNS servers can be chained without end.
- Everything else is resolved by the resolver of the container's host (`/etc/resolv.conf`).

## Three ways to run it

What it serves depends on what you give it:

| You give it | It serves |
| :--- | :--- |
| the Docker socket and `DNS_CORE_ZONE_NAME` | the containers of that Docker as `<name>.<zone>`, plus `DNS_CORE_EXTRA_DATA` and the zone files |
| `DNS_CORE_ZONE_NAME` and `DNS_CORE_EXTRA_DATA`, no Docker socket | only the records and forwards of `DNS_CORE_EXTRA_DATA` (it logs: *Docker socket is not mounted*), plus the zone files |
| zone files only, `DNS_CORE_ZONE_NAME` empty | only the zone files (it logs: *DNS_CORE_ZONE_NAME is empty*); `DNS_CORE_EXTRA_DATA` is not used without a zone |

The examples below show each.

## Configuration

### Environment variables

| Variable | Description |
| :--- | :--- |
| `DNS_CORE_ZONE_NAME` | The zone the containers and the extra records are served in, for example `srv.intra.net`. Leave it empty to serve only the zone files. |
| `DNS_CORE_EXTRA_DATA` | Records of your own, one per line: `<mode> <name> [<name>...] <IP>`. The mode is `static` or `forwarded`; a name without a trailing dot is in the zone (`vpn` is `vpn.srv.intra.net`), one with it is a full name (`srv.intra.net.`). |

### Labels of other containers

Containers of the same Docker can tell it more about themselves with labels:

- `dns_names`: further names of the container, separated by spaces (`dns_names=grafana metrics`).
- `dns_mode`: `static` (the default) answers the container's names with its IP; `forwarded` makes the
  container the DNS server of everything below its names (see the chaining example).

### Volumes

- `/var/run/docker.sock`: lets it see the containers and their start and stop events. Without it,
  no container names are served.
- `/dns/zones/dynamic/static`: your zone files. A file is named after its zone (`iot.intra.net`)
  and is reloaded a few seconds after it changes.

## Examples

### Serve the names of your containers

The Docker socket and the zone are enough: every container is then reachable as
`<container name>.srv.intra.net`.

```yaml
services:
  dns:
    image: lxeu/coredns-docker-containername
    restart: unless-stopped
    environment:
      DNS_CORE_ZONE_NAME: srv.intra.net
    ports:
      - 53:53/udp
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro

  grafana:
    image: grafana/grafana
    labels:
      # grafana.srv.intra.net and metrics.srv.intra.net besides the container name
      dns_names: grafana metrics
```

```bash
docker compose up -d
dig @127.0.0.1 metrics.srv.intra.net +short
```

### Records of your own and the containers

`DNS_CORE_EXTRA_DATA` adds records that are not containers, here the zone's own name, a VPN gateway,
and a subzone answered by another DNS server:

```yaml
services:
  dns:
    image: lxeu/coredns-docker-containername
    restart: unless-stopped
    environment:
      DNS_CORE_ZONE_NAME: srv.intra.net
      DNS_CORE_EXTRA_DATA: |
        static     srv.intra.net.   10.0.0.5
        static     vpn              192.168.77.9
        forwarded  sub              192.168.45.1
    ports:
      - 53:53/udp
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
      - ./data/zones:/dns/zones/dynamic/static
```

### A forwarding base: the DNS server in front of others

Without the Docker socket and without zone files, it only sends each subzone to the server
responsible for it, and everything else to the resolver of its host. This makes it the one DNS
server your machines ask:

```yaml
services:
  dns:
    image: lxeu/coredns-docker-containername
    restart: unless-stopped
    environment:
      DNS_CORE_ZONE_NAME: intra.net
      DNS_CORE_EXTRA_DATA: |
        forwarded  srv    10.0.0.53
        forwarded  iot    192.168.5.53
        forwarded  lab    172.16.0.53
    ports:
      - 53:53/udp
```

A query for `printer.iot.intra.net` goes to `192.168.5.53`, one for `grafana.srv.intra.net` to
`10.0.0.53`. A forwarded name is one word without a dot that does not start with a digit; the
server itself stays reachable as `<name>.original-ip.<zone>` (`iot.original-ip.intra.net`).

### Static zones only

Leave `DNS_CORE_ZONE_NAME` empty and do not mount the Docker socket: it serves the zone files and
nothing else of its own.

```yaml
services:
  dns:
    image: lxeu/coredns-docker-containername
    restart: unless-stopped
    ports:
      - 53:53/udp
    volumes:
      - ./data/zones:/dns/zones/dynamic/static
```

`./data/zones/iot.intra.net`, a zone file in the BIND format:

```
$ORIGIN iot.intra.net.
$TTL 3600
@   IN  SOA ns1.iot.intra.net. admin.iot.intra.net. (
        16571      ; serial
        3600       ; refresh
        1800       ; retry
        1209600    ; expire
        3600 )     ; minimum

house.wattmeter   IN A 192.168.5.8
garage.wattmeter  IN A 192.168.5.15
```

```bash
$ ping house.wattmeter.iot.intra.net
PING house.wattmeter.iot.intra.net (192.168.5.8) 56(84) bytes of data.
64 bytes from 192.168.5.8: icmp_seq=1 ttl=63 time=0.101 ms
```

### Chaining: a container that is a DNS server itself

On a host whose containers form a zone of their own, run another instance and label it
`dns_mode: forwarded`. The front instance then forwards everything below that container's name to
it:

```yaml
services:
  dns:
    image: lxeu/coredns-docker-containername
    environment:
      DNS_CORE_ZONE_NAME: intra.net
    ports:
      - 53:53/udp
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro

  lab:
    image: lxeu/coredns-docker-containername
    labels:
      dns_mode: forwarded
    environment:
      DNS_CORE_ZONE_NAME: lab.intra.net
      DNS_CORE_EXTRA_DATA: |
        static  switch  172.16.0.2
```

`switch.lab.intra.net` is asked from the front instance, which forwards it to the `lab` container.

## Source

Built by [lxe-docker-compose-usecases](https://github.com/danko-david/lxe-docker-compose-usecases).
