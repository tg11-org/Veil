FROM rust:1-bookworm AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY src ./src
COPY direct ./direct
RUN cargo build --release --locked

FROM veil-umbra
COPY --from=build /src/target/release/veilctl /usr/bin/veilctl
COPY integration-tests/suite.sh /suite.sh
ENV VEIL_CONFIG_DIR=/tmp/veil
ENTRYPOINT ["bash", "/suite.sh"]
