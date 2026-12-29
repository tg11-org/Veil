# Test image for direct paths. "relay" is a checkout of Veil-Relay.
FROM rust:1-bookworm AS build
WORKDIR /relay
COPY --from=relay Cargo.toml Cargo.lock ./
COPY --from=relay src ./src
RUN cargo build --release --locked
WORKDIR /veil
COPY Cargo.toml Cargo.lock ./
COPY src ./src
COPY direct ./direct
RUN cargo build -p veil-direct --examples --release --locked

FROM debian:bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      wireguard-tools nftables iproute2 iputils-ping procps python3 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /relay/target/release/veilrelay /veil/target/release/examples/test_agent /usr/bin/
COPY integration-tests/direct-paths/test.py /test.py
ENTRYPOINT ["python3", "/test.py"]
