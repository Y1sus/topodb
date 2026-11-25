# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Proxy SOCKS5 sin autenticación (microsocks) para evals del relay.
FROM alpine:3.24
RUN apk add --no-cache netcat-openbsd \
    && apk add --no-cache --repository=https://dl-cdn.alpinelinux.org/alpine/edge/testing \
        microsocks=1.0.5-r0
EXPOSE 1080
CMD ["microsocks", "-i", "0.0.0.0", "-p", "1080"]
