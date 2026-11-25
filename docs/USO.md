<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Guía de uso de topodb: configuración, políticas, atajos y flujos diarios. -->
# Guía de uso

## Archivos de configuración

Viven en `~/.config/tdb` (o `$TDB_CONFIG_DIR`, o `$XDG_CONFIG_HOME/tdb`), con permisos 0600.

| Archivo | Contenido |
|---|---|
| `connections.toml` | Ambientes y conexiones (host, puerto, usuario, túnel SSH o proxy SOCKS5). Sin contraseñas. |
| `policies.toml` | Qué hace el guardia por ambiente. |
| `keymap.toml` | Atajos propios (`[keys]`, acción = lista de teclas). |

Formato de cada uno: `services/config/README.md`. Ejemplo mínimo: `services/tui/README.md`.

## Políticas

El guardia analiza cada sentencia antes de ejecutarla y aplica la acción del ambiente: `allow`, `confirm`, `confirm_typing_name` (hay que escribir el nombre exacto) o `block`.

```toml
schema_version = 3
[policies.production]
read_only = true                 # solo lecturas puras
delete_without_where = "block"
drop = "block"
ddl = "confirm_typing_name"
write = "confirm"
```

Si no puede clasificar una sentencia, aplica la acción más estricta (falla cerrado). Un destructivo sin regla pide confirmación como mínimo. Con `read_only = true` solo pasan lecturas.

## Atajos

| Acción | Tecla |
|---|---|
| Ejecutar | `f5`, `ctrl+e`, `ctrl+enter` |
| Ejecutar todo | `f6` |
| Cancelar | `esc` |
| Nueva / cerrar pestaña | `ctrl+n` / `ctrl+w` |
| Barra lateral | `ctrl+b` |
| Reconectar | `ctrl+r` |
| Página siguiente | `f8` |
| Exportar CSV / JSON / todo | `f2` / `f3` / `ctrl+shift+e` |
| EXPLAIN / EXPLAIN ANALYZE | `f7` / `shift+f7` |
| Historial (búsqueda) | `f9` |
| Comparar esquemas | `ctrl+shift+d` |
| Autocompletar | `ctrl+space` |
| Olvidar contraseña guardada | `ctrl+shift+f` |
| Ayuda / salir | `f1` / `ctrl+q` |
| Tabla: copiar celda / fila / ordenar | `c` / `C` / `o` |

`f1` muestra siempre las teclas efectivas. Para cambiarlas, `keymap.toml`; `Recargar configuración` en la paleta (`ctrl+p`) las aplica sin reiniciar.

## Flujos

- **Conectar:** Enter en la conexión del árbol. La contraseña se pide una vez y puedes marcar «Recordar en el llavero». Si el servidor la rechaza (rotada), topodb la pide de nuevo y reemplaza la guardada solo si la nueva funciona.
- **Ejecutar:** selecciona texto o deja el cursor en una sentencia. Los resultados se paginan; `f8` trae más.
- **Exportar:** `f2`/`f3` guardan lo visible; `ctrl+shift+e` re-ejecuta el cursor completo en streaming (memoria constante) y se cancela con `esc`. Los archivos son 0600 y nunca se sobrescriben sin preguntar.
- **Historial:** `f9`. Cada intento (ejecutado, fallido, cancelado, bloqueado, declinado) queda en SQLite local con las contraseñas y literales sensibles redactados.
- **Comparar esquemas:** `ctrl+shift+d` entre dos conexiones (p. ej. Develop contra Production).

## Importar de DataGrip

`topodb-import` lee `dataSources.xml`, `dataSources.local.xml` y `sshConfigs.xml`. Por defecto es ensayo en seco; `--apply` escribe con copia `.bak` y no sobrescribe sin `--merge`. Las contraseñas de DataGrip no se leen: se piden la primera vez.

## Problemas frecuentes

| Síntoma | Causa y solución |
|---|---|
| `ctrl+enter` no hace nada | La terminal no lo distingue de Enter. Usa `f5` o `ctrl+e`; ver `docs/terminal.md`. |
| Copiar no llega al portapapeles bajo tmux | `set -g set-clipboard external` y tmux 3.2 o superior. |
| «Sesión ocupada» | Hay una operación en curso en esa conexión; espera o cancela con `esc`. |
| Error de llavero en Linux | Falta un servicio Secret Service (gnome-keyring o KeePassXC) corriendo. |
