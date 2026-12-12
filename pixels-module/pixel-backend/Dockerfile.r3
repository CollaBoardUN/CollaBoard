FROM rust:alpine3.20 AS builder
# openssl-dev/pkgconf: sólo para compilar dev-dependencies (reqwest) de las pruebas R3.
RUN apk add --no-cache musl-dev gcc openssl-dev openssl-libs-static pkgconf
WORKDIR /app
COPY Cargo.toml Cargo.lock ./
COPY pixel-backend/Cargo.toml ./pixel-backend/
COPY pixel-backend/src ./pixel-backend/src
# Incluye dev-dependencies: las pruebas R3 corren con --offline en la red interna net-mongo.
RUN cargo fetch --locked
RUN cargo build --locked --release -j 3 -p collaboard-pixel-backend && \
    strip target/release/collaboard-pixel-backend

FROM alpine:3.20
RUN apk add --no-cache ca-certificates tzdata
WORKDIR /app
COPY --from=builder /app/target/release/collaboard-pixel-backend /app/pixel-backend
ENV HOST=0.0.0.0 PORT=8000 RUST_LOG=info
EXPOSE 8000
USER 1000:1000
CMD ["/app/pixel-backend"]
