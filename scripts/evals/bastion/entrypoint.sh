#!/bin/sh
# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Instala llaves de host y authorized_keys montadas en /server y arranca sshd.
set -eu
install -m 600 /server/ssh_host_ed25519_key /etc/ssh/ssh_host_ed25519_key
install -m 644 /server/ssh_host_ed25519_key.pub /etc/ssh/ssh_host_ed25519_key.pub
install -m 644 /server/authorized_keys /etc/ssh/tdb_authorized_keys
exec /usr/sbin/sshd -D -e
