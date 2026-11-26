<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Documentación del servicio tunnel: túneles ssh -L y relay SOCKS5. -->
# tunnel

Abre un túnel local hacia el host de la BD y entrega `("127.0.0.1", puerto)` al driver. Dos implementaciones con la misma interfaz (`TunnelHandle`):

| `Connection.tunnel.kind` | Clase | Mecanismo |
|---|---|---|
| `none` | (ninguna) | `make_tunnel` lanza `TunnelNotNeeded` |
| `ssh` | `SshTunnelProcess` | subproceso `ssh -N -L` del sistema |
| `proxy` | `Socks5Tunnel` | relay TCP local + CONNECT SOCKS5 |

Solo depende de `tdb_contracts`. La passphrase llega como parámetro; este servicio no importa `secrets`.

## API

```python
from tdb_tunnel import make_tunnel, Supervisor

tunnel = make_tunnel(conn, passphrase, on_event=notify)  # ssh o proxy según conn
host, port = tunnel.open()  # bloquea hasta que responde
sup = Supervisor(tunnel, max_attempts=5, on_event=notify)
host, port = sup.ensure_alive()  # reabre con backoff si cayó
tunnel.close()  # idempotente; también `with tunnel:`
```

- `build_ssh_command(conn, local_port, ssh_bin="ssh", *, has_passphrase=False)`: función pura, devuelve el argv.
- `askpass_env(passphrase, helper_path)`: entorno con `SSH_ASKPASS`, `SSH_ASKPASS_REQUIRE=force`, `DISPLAY`, `TDB_SSH_PASSPHRASE`.
- `backoff(base, factor, cap, jitter, rng)`: generador de esperas (exponencial, tope, jitter relativo).
- `socks5_greeting()`, `socks5_connect_request(host, port)`, `parse_socks5_reply(bytes)`: handshake puro.
- `Supervisor.ensure_alive()` / `watch(stop, interval)`: reconexión con máximo de intentos; error final `TunnelError("reconexión agotada ...")`. Un túnel cerrado a propósito lanza `TunnelClosed` y no se reabre.
- Estados: `idle`, `open`, `down`, `closed`. Eventos (`on_event(TunnelEvent)`): `opened`, `down`, `retrying` (con `attempt` y `delay`), `closed`, `failed`. Un callback que lanza excepción se ignora.
- Cada reapertura puede dar otro puerto local: usar siempre el endpoint que devuelve `open()` / `ensure_alive()`.
- Inyectables para pruebas: `spawn`, `port_finder`, `probe`, `sleep`, `clock` (ssh); `connector`, `listener_factory`, `thread_factory` (proxy).

## ssh

Comando: `ssh -N -L 127.0.0.1:<local>:<host>:<puerto> -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o StrictHostKeyChecking=accept-new [-o BatchMode=yes] [-p] [-i] [-F <ssh_config> -J tdb-j0,tdb-j1,...] [-l] -- <host ssh>`

- IPv6 literal: el destino de `-L` va entre corchetes (`127.0.0.1:5555:[2001:db8::1]:3306`, una sola vez aunque el contrato ya lo guarde sin ellos) y el destino ssh va sin corchetes tras `--`. SOCKS5 envía IPv6 como ATYP 4 (16 bytes); IPv4 y nombres siguen como ATYP dominio.
- `--` antes del host: ningún dato de la conexión puede interpretarse como opción (el contrato ya rechaza `-` inicial; defensa en profundidad).
- No se pasa `-F`: se respeta `~/.ssh/config` y el agente.
- `BatchMode=yes` si no hay passphrase: ssh nunca pregunta en un TTY.
- Puerto local: `find_free_port` enlaza `127.0.0.1:0` y lo libera. Hay carrera hasta que ssh lo toma; si `ExitOnForwardFailure` mata el proceso por puerto ocupado se reintenta con otro puerto (hasta `max_port_attempts`, 5).
- Readiness: `probe(host, port)` hasta `ready_timeout` (15 s). Si ssh muere antes, `TunnelError` con el stderr redactado y recortado (500 caracteres).
- Cierre: `terminate`, espera `terminate_timeout`, luego `kill`, ambos al grupo de procesos. stderr va a un archivo anónimo y el proceso corre en sesión propia (sin TTY de control).

### Jump host
`-J` por línea de comandos no propaga `-i` ni `-o StrictHostKeyChecking` a los saltos (man ssh). Con `jump`, el servicio escribe un `ssh_config` temporal (`jumpconf.py`, directorio 0700, archivo 0600, borrado al cerrar o fallar) con un bloque `Host tdb-jN` por salto (`HostName`, `Port`, `User`, `IdentityFile`, `StrictHostKeyChecking accept-new`, `ServerAlive*`, `BatchMode yes` sin passphrase) y llama `ssh -F <ese archivo> -J tdb-j0,tdb-j1`. ssh pasa `-F` a cada ssh intermedio (verificado con `-vv`), así que las opciones llegan a todos los saltos. Ningún dato del salto viaja en argv ni por una cadena de shell: solo alias fijos.
- Tras los bloques va `Match all` e `Include ~/.ssh/config` y `/etc/ssh/ssh_config`, para no perder la configuración normal del usuario (el primer valor gana: los de topodb solo aplican a sus alias). `TDB_SSH_CONFIG=<ruta>` reemplaza esos dos `Include` (aislar ssh en evals o configuraciones fuera de lo estándar).
- IPv6 de un salto vive en `HostName` sin corchetes.
- `identity_file` va entre comillas con `%` escapado (`%%`); con `"`, `\` o caracteres de control falla cerrado con `TunnelError` (no hay forma segura de citarlos en ssh_config). Metacaracteres de shell (`;`, `$()`, `` ` ``) son texto inerte en ssh_config.
- La ruta del `ssh_config` llega sin comillas a `$SHELL -c` en cada salto (ssh arma `exec ssh -J ... -F <ruta> ...`): `build_ssh_command` y `_config_path` exigen `[A-Za-z0-9_./-]+` y fallan cerrado con `TunnelError` (sin lanzar nada y borrando el archivo) si `XDG_RUNTIME_DIR`, `TMPDIR` o `helper_dir` traen espacios, `;`, `$`, `%`, etc.
- Sin jump no se crea archivo ni se pasa `-F`: el argv queda igual que antes.

### ssh huérfano
`PopenProcess` lanza `ssh` bajo un guardián (`guard.py`, solo stdlib, `python -I -S`). topodb crea una tubería, conserva el extremo de escritura (no heredable) y pasa el de lectura al guardián; el guardián lanza ssh, vigila EOF en la tubería y la salida de ssh, reenvía SIGTERM/SIGHUP/SIGINT y devuelve el código de salida de ssh (stderr se hereda, el análisis de "puerto ocupado" no cambia). Si topodb muere por SIGKILL el kernel cierra la tubería y el guardián mata a ssh y a sus descendientes (saltos de ProxyJump, mismo grupo) en ~0,2 s: SIGTERM al grupo, 2 s de gracia, SIGKILL al grupo. `terminate`/`kill` van a todo el grupo (el guardián es líder de sesión), por lo que `kill()` ya no deja a ssh huérfano.
- Linux: además, el guardián pone `PR_SET_PDEATHSIG=SIGKILL` a ssh, que muere si el propio guardián cae (OOM, kill -9). Se hace en el guardián, que es de un solo hilo (PDEATHSIG se dispara al morir el *hilo* que hizo fork, por eso no se usa en topodb, que abre túneles desde hilos de trabajo).
- macOS: no existe PDEATHSIG; queda la tubería (cubre SIGKILL de topodb). Si además se mata al guardián con SIGKILL, ssh sigue hasta que `ServerAlive*` detecte la caída del servidor. No verificado en macOS (solo en Linux).
- Un `ssh_bin` inexistente sigue dando "no se encontró el ejecutable" (se comprueba antes con `shutil.which`).

### Seguridad de la passphrase
- Nunca en argv ni en el repr del objeto ni en logs/eventos (se redacta en cualquier texto que salga).
- Se entrega por `SSH_ASKPASS`: helper generado al abrir, archivo 0700 en directorio 0700 (`$XDG_RUNTIME_DIR` si existe), borrado al cerrar o al fallar la apertura. El helper contiene solo `printf '%s' "$TDB_SSH_PASSPHRASE"`; el valor viaja en el entorno del proceso hijo.
- El helper responde solo a prompts que contengan "passphrase"; un prompt de password del servidor recibe error (la passphrase de la llave no se filtra al servidor).
- Límite conocido: el entorno de un proceso es legible por el mismo usuario (`/proc/<pid>/environ`) y por root. Passphrases con salto de línea o NUL se rechazan.
- Con ssh-agent la passphrase no hace falta: pasar `None`.

## proxy (SOCKS5)

`ProxySpec(host, port, user, secret_ref)` es un servidor SOCKS5 externo, con o sin usuario y contraseña (RFC 1929). El relay escucha en `127.0.0.1:<puerto libre>` (puerto 0 directo, sin carrera) y por cada conexión entrante hace CONNECT con ATYP dominio (el DNS lo resuelve el proxy) hacia `conn.host:conn.port` y copia bytes en ambos sentidos.

- `open()` solo verifica alcance y método del proxy (saludo), sin CONNECT al destino: evita conexiones vacías que MySQL cuenta como errores de conexión.
- Límite de conexiones simultáneas (`max_connections`, 64): las excedentes se cierran. Los datos nunca se registran.
- `close()` cierra listener y todos los sockets, une los hilos, es idempotente.
- Salud: `is_alive()` refleja que el relay sigue escuchando; una caída del proxy aparece como error en la conexión del driver y se resuelve al reconectar. No hay sondeo periódico del proxy.

### Autenticación SOCKS5 (contrato v6)

- Con `ProxySpec.user` el cliente ofrece **solo** el método `0x02` y envía `0x01 | ulen | user | plen | pass`. Sin `user` ofrece solo `0x00`. Un servidor que responde `0xFF` ("no ofrece autenticación usuario/contraseña"), o que degrada a `0x00` frente a un cliente con credenciales, es rechazado antes de enviar nada.
- Usuario y contraseña miden de 1 a 255 bytes UTF-8 (256 se rechaza con `Socks5Error`, sin citar el valor).
- `Socks5Tunnel(conn, proxy_password=...)`. `make_tunnel(conn, passphrase)` usa el segundo argumento como contraseña del proxy cuando `kind=proxy` (y como passphrase en `kind=ssh`). Con `user` y sin contraseña el constructor lanza `TunnelError` sin conectar (falla cerrado).
- `open()` autentica en la sonda: una contraseña incorrecta falla ahí con "el proxy rechazó el usuario o la contraseña", no como un corte opaco después. La contraseña no va en argv (no hay proceso), ni en `repr`, eventos o mensajes.
- Funciones puras nuevas: `socks5_greeting(auth)`, `socks5_auth_request(user, password)`, `parse_auth_reply(bytes)`, `parse_method_reply(bytes, auth)`.

## Pruebas y eval

- Puerta: `uv run pytest services/tunnel -q` (sin red ni ssh real; el relay usa sockets en memoria; las pruebas con procesos usan un script falso como `ssh_bin`; `test_tunnel_orphan.py` mata con SIGKILL a un padre que tiene un túnel abierto y comprueba que ssh muere en menos de 6 s; `test_tunnel_jumpconf.py` verifica el `ssh_config` con `ssh -G` real, sin conectar).
- Eval: `uv run python services/tunnel/evals/run_evals.py` (850 casos con semilla fija: 300 de comando ssh con hosts IPv6 y saltos, 100 del `ssh_config` de saltos con llaves hostiles, 50 de rutas de config inseguras, 300 de handshake SOCKS5, 100 de la solicitud de autenticación RFC 1929; umbral 100 %, agrega línea a `evals/results.jsonl`). `test_tunnel_evals.py` lo corre en la puerta. `test_tunnel_socks_auth.py` y `test_tunnel_socks_auth_evals.py` usan un servidor SOCKS5 falso en memoria (`tests/socks_server.py`): auth correcta, incorrecta, método no ofrecido, degradación, usuario y contraseña de 255 bytes y 256 rechazados; propiedad con semilla fija y 3 sabotajes (aceptar cualquier método, no validar la respuesta, no limitar campos) que deben romperla.
- **No correr `scripts/evals/run_evals.sh` todavía**: con `jump`, el `-F` del tunnel va después del `-F` del wrapper `ssh` del arnés y gana el último (verificado con `ssh -G`), así que el aislamiento del arnés se ignora, accept-new escribiría en el `~/.ssh/known_hosts` real y se usarían el agente y las llaves reales. Antes hay que exportar `TDB_SSH_CONFIG=$CLIENT_DIR/ssh_config` en `scripts/evals/run_evals.sh`; luego correrlo para confirmar `tunnel_jump_*` con el nuevo `-F`. El `ssh_config` del arnés (`scripts/evals/run_evals.sh`, bloque `Host localhost`) ya no hace falta para el salto, y el `-F` del tunnel sustituye al del wrapper `ssh`: hay que exportar `TDB_SSH_CONFIG=$CLIENT_DIR/ssh_config` en el arnés para conservar su aislamiento (known_hosts, IdentitiesOnly). Sin eso los saltos usarían el `~/.ssh/config` real.
- Pendiente (paso 4 de la fase, docker compose, marcado `eval`): `SELECT` real por túnel contra sshd en Docker, caída del túnel durante una consulta, y prueba contra un proxy SOCKS5 real en Docker.

## Modos de falla conocidos
- Carrera del puerto local: otro proceso puede tomarlo entre `find_free_port` y ssh; el probe podría conectar con ese otro proceso unos ms antes de que ssh muera (se vuelve a comprobar `poll()` tras el probe).
- Si topodb muere (incluso SIGKILL) el guardián mata a ssh; solo queda huérfano si se mata además al guardián en macOS (ver arriba).
- `identity_file` con `"` o `\` no es válido con `jump` (falla cerrado).
- `StrictHostKeyChecking=accept-new` acepta hosts nuevos sin preguntar; un cambio de llave sí se rechaza.
- Pasar una passphrase a una llave sin passphrase es inofensivo; no pasarla a una llave cifrada falla con `BatchMode`, con el stderr de ssh en el error.
