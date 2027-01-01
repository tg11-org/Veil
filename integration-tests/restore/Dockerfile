# A server or a device for integration-tests/restore.sh, which prepares the
# context. Everything here is an installation as in the guides, without settings.
ARG BASE
FROM ${BASE}
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      systemd systemd-sysv dbus wireguard-tools wireguard-go nftables iproute2 iputils-ping \
      unbound dns-root-data ca-certificates python3 python3-venv curl procps ufw dnsutils \
 && rm -rf /var/lib/apt/lists/* \
 && systemctl mask unbound systemd-networkd systemd-resolved
# The veilsite user gets another number on every distribution, as in real life.
ARG EXTRA_USERS=0
RUN for n in $(seq "$EXTRA_USERS"); do useradd --system "other$n"; done
RUN useradd --system --no-create-home --shell /usr/sbin/nologin veil-umbra \
 && useradd --system --home /var/lib/veilsite --shell /usr/sbin/nologin veilsite \
 && install -d /etc/veil-umbra && install -d -m 0700 /etc/veilrelay \
 && install -d -m 0750 -g veilsite /etc/veilsite
COPY website/requirements.txt /opt/veilsite/
RUN python3 -m venv /opt/veilsite/.venv \
 && /opt/veilsite/.venv/bin/pip install -q -r /opt/veilsite/requirements.txt
COPY website/veilsite /opt/veilsite/veilsite
COPY website/helper/veilsite-gateway /usr/local/lib/veilsite/
COPY bin/ /usr/bin/
COPY units/ /etc/systemd/system/
COPY tmpfiles/ /etc/tmpfiles.d/
COPY backup/ /usr/local/sbin/
COPY lab/ /lab/
RUN chmod 0755 /usr/local/sbin/* /usr/local/lib/veilsite/veilsite-gateway /lab/* \
 && rm -f /usr/local/sbin/*.service /usr/local/sbin/*.timer \
 && mv /lab/wireguard-go@.service /etc/systemd/system/ \
 && mv /lab/ip-without-wireguard /usr/local/bin/ip
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
