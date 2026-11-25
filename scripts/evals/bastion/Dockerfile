# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Imagen sshd mínima para evals: solo llave, sin password, solo reenvío TCP.
FROM alpine:3.24
RUN apk add --no-cache openssh-server netcat-openbsd \
    && adduser -D -s /sbin/nologin tunnel \
    && echo 'tunnel:*' | chpasswd -e
COPY sshd_config /etc/ssh/sshd_config
COPY entrypoint.sh /entrypoint.sh
RUN chmod 755 /entrypoint.sh
EXPOSE 22
ENTRYPOINT ["/entrypoint.sh"]
