# A machine for integration-tests/full-tunnel.sh, which prepares the context.
ARG BASE
FROM ${BASE}
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      systemd systemd-sysv dbus wireguard-tools nftables iproute2 unbound dns-root-data \
      ca-certificates tcpdump python3 curl procps ufw \
 && (apt-get install -y --no-install-recommends systemd-resolved || true) \
 && rm -rf /var/lib/apt/lists/* \
 && systemctl mask unbound systemd-networkd \
 && systemctl enable systemd-resolved
COPY bin/ /usr/bin/
COPY units/ /etc/systemd/system/
COPY tmpfiles/ /etc/tmpfiles.d/
COPY lab-network.service lab-chatter.service /etc/systemd/system/
COPY init.sh lab-network.sh chatter.py web.py config/full-tunnel.toml /
RUN useradd --system --no-create-home --shell /usr/sbin/nologin veil-umbra \
 && install -d /etc/veil-umbra /etc/veilrelay /etc/veil-cloak \
 && systemctl enable lab-network
ENV VEIL_CONFIG_DIR=/etc/veil
STOPSIGNAL SIGRTMIN+3
CMD ["/bin/bash", "/init.sh"]
