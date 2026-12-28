# Test image for the prototype. "relay" is a checkout of Veil-Relay.
FROM rust:1-bookworm AS build
WORKDIR /src
COPY --from=relay Cargo.toml Cargo.lock ./
COPY --from=relay src ./src
RUN cargo build --release --locked

FROM debian:bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      wireguard-tools nftables iproute2 iputils-ping procps python3 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /src/target/release/veilrelay /usr/bin/
COPY *.py /prototype/
ENTRYPOINT ["python3", "/prototype/test.py"]
