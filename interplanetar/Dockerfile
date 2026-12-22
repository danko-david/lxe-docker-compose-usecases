FROM debian:stable-slim

# tini as PID 1, curl for the scripts and the health check, python3 and bcrypt for the controller,
# inotify-tools for the shares, iproute2 for the traffic limits, nginx in front of the web
# interface and WebDAV; the user the entrypoint hands everything to
RUN apt-get update && apt-get install -y --no-install-recommends tini curl ca-certificates python3 python3-bcrypt inotify-tools iproute2 nginx \
	&& rm -rf /var/lib/apt/lists/* && apt clean \
	&& useradd --uid 1000 --user-group --no-create-home --home-dir /ipfs --shell /usr/sbin/nologin interplanetar \
	&& mkdir /ipfs && chown 1000:1000 /ipfs

# Kubo, checked against the checksum of its release
ARG KUBO_VERSION=0.43.2
ARG TARGETARCH=amd64
RUN cd /tmp \
	&& curl -fsSLO "https://github.com/ipfs/kubo/releases/download/v${KUBO_VERSION}/kubo_v${KUBO_VERSION}_linux-${TARGETARCH}.tar.gz" \
	&& curl -fsSLO "https://github.com/ipfs/kubo/releases/download/v${KUBO_VERSION}/kubo_v${KUBO_VERSION}_linux-${TARGETARCH}.tar.gz.sha512" \
	&& sha512sum -c "kubo_v${KUBO_VERSION}_linux-${TARGETARCH}.tar.gz.sha512" \
	&& tar -xzf "kubo_v${KUBO_VERSION}_linux-${TARGETARCH}.tar.gz" \
	&& install -m 0755 kubo/ipfs /usr/local/bin/ipfs \
	&& rm -rf /tmp/kubo*

COPY files/ /
COPY version /opt/interplanetar/version
RUN ln -s /opt/interplanetar/interplanetar /usr/local/bin/interplanetar

# The filestore of Kubo takes files only from under the parent directory of IPFS_PATH: with the
# repository one level under /, a share can be anywhere in the container.
ENV IPFS_PATH=/ipfs PYTHONDONTWRITEBYTECODE=1 HOME=/tmp
VOLUME /ipfs

# swarm, web interface and API of interplanetar, WebDAV (only with IPFS_DAV=true), Kubo RPC API
# (only with IPFS_EXPOSE_API=true)
EXPOSE 4001/tcp 4001/udp 5080/tcp 5082/tcp 5001/tcp

# healthy while the node is online and nginx and the controller answer
HEALTHCHECK --interval=30s --timeout=10s --start-period=2m --retries=3 CMD curl -fsS -o /dev/null http://127.0.0.1:5080/healthz

STOPSIGNAL SIGTERM
# as root only to hand /ipfs to the user of interplanetar, then that user (IPFS_UID)
ENTRYPOINT ["/opt/interplanetar/entrypoint"]
