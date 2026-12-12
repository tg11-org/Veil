# Builds one repository into a static program, which runs on every distribution.
FROM rust:1-alpine AS build
RUN apk add --no-cache musl-dev
WORKDIR /src
COPY . .
RUN cargo build --release --locked && mkdir /out \
 && find target/release -maxdepth 1 -type f -name 'veil*' ! -name '*.d' -exec cp {} /out/ ';'

FROM scratch
COPY --from=build /out /
