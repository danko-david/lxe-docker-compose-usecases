FROM debian:stable-slim

# tini as PID 1, curl for the scripts, python3 and bcrypt for the controller, inotify-tools for
# the shares, iproute2 for the traffic limits
RUN apt-get update && apt-get install -y --no-install-recommends tini curl ca-certificates python3 python3-bcrypt inotify-tools iproute2 && rm -rf /var/lib/apt/lists/* && apt clean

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
ENV IPFS_PATH=/ipfs
VOLUME /ipfs

# swarm, web interface and API of interplanetar, Kubo RPC API (only with IPFS_EXPOSE_API=true)
EXPOSE 4001/tcp 4001/udp 5080/tcp 5001/tcp

STOPSIGNAL SIGTERM
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/interplanetar", "run"]
