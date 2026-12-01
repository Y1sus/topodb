<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Configuración y verificación de teclas, mouse y portapapeles de topodb en kitty + tmux (Mac y Linux). -->
# Terminal: kitty + tmux

topodb se probó en kitty 0.51 dentro de tmux 3.8 (Linux). En Mac aplica lo mismo; lo que depende de la terminal está marcado como **sin verificar** hasta que lo confirmes con el sondeo de abajo.

## Atajos

| Acción | Teclas | Notas |
|---|---|---|
| Ejecutar selección o sentencia bajo el cursor | `f5`, `ctrl+e`, `ctrl+enter` | `f5` y `ctrl+e` llegan siempre; `ctrl+enter` depende de la terminal |
| Ejecutar todo el script | `f6` | |
| Cancelar | `Esc` | Cancela en el servidor (`KILL QUERY` o `cancel_safe`) |
| Comentar o descomentar líneas | `ctrl+/`, `ctrl+_`, `ctrl+shift+7` | Foco en el editor; ver [abajo](#comentar-con-ctrl) |
| Siguiente página de resultados | `f8` | |
| Paleta de comandos | `ctrl+p` | |
| Gestor de conexiones | `alt+c` | Si tu terminal no manda `alt`, usa la paleta (`ctrl+p`) |
| Centro de notificaciones | `f10` | |
| Alternar editor vim/normal | `alt+v` | O paleta |
| Siguiente / anterior sentencia con ✗ o ⚠ | `alt+n` / `alt+p` | Foco en el editor |
| Detalle de la marca de la línea | `alt+i` | Foco en el editor |
| Reconectar | `ctrl+r`, `alt+shift+r` | En modo vim, con el foco en el editor, `ctrl+r` es rehacer; ver [abajo](#modo-vim-y-teclas-alt) |
| Historial / EXPLAIN / EXPLAIN ANALYZE | `f9` / `f7` / `shift+f7` | |
| Pestaña anterior / siguiente | `ctrl+alt+←` / `ctrl+alt+→` | Llegan por tmux 3.8 con `extended-keys`; kitty 0.51 no las usa (las suyas son `ctrl+shift+←/→`) |
| Menú contextual | clic derecho | Editor, resultados, árbol y panel de datos |
| Mover pestaña | `ctrl+alt+shift+←` / `ctrl+alt+shift+→` | Igual; si tu escritorio las captura, paleta > «Mover pestaña…» |
| Copiar la selección | `ctrl+c` | Con el foco en una cuadrícula; kitty usa `shift`+clic para su propia selección |
| Salir | `ctrl+q` | Pide confirmación con transacción abierta |

Las `ctrl+shift+…` (`ctrl+shift+e`, `ctrl+shift+d`, `ctrl+shift+f`, `ctrl+shift+b`) exigen protocolo de teclado extendido (kitty lo tiene); si no llegan, usa la paleta. La lista completa y cómo cambiarla está en [USO.md](USO.md#atajos).

`cmd+enter` (Mac) está enlazado como `super+enter`, pero Cmd y Option casi nunca llegan a una app de terminal. Usa `f5` o `ctrl+e` si no llega.

## tmux

Lo que topodb necesita y cómo está en tu configuración medida:

| Opción | Valor | Para qué |
|---|---|---|
| `extended-keys` | `on` (formato `xterm`) | Que `ctrl+enter` llegue distinto de `enter` |
| `terminal-features` | `xterm*:extkeys` | Activa `extended-keys` para `xterm-kitty` |
| `mouse` | `on` | Clic derecho y selección; con la app capturando el mouse, tmux reenvía los eventos (`MouseDown3Pane` con `mouse_any_flag`) |
| `set-clipboard` | `external` | El OSC 52 de la app **no** llega al portapapeles |

Copiar: bajo tmux, topodb usa `tmux load-buffer -w -` (tmux 3.2 o superior), que sí reenvía el texto al portapapeles de kitty. Fuera de tmux usa OSC 52 (`App.copy_to_clipboard`), que kitty acepta por defecto. No hace falta cambiar `set-clipboard`.

## Sondeo de teclas (5 minutos, en Linux y en Mac)

1. En kitty con tmux: `uvx --from textual-dev textual keys`. Pulsa `ctrl+enter`, `shift+enter`, `cmd+enter`, `f5` y `ctrl+e`, y anota qué nombre de tecla muestra cada una (o ninguna).
2. Pon `connections.toml` y `policies.toml` mínimos en `~/.config/tdb` (ejemplo en `services/tui/README.md`), o crea la conexión con `alt+c`.
3. Arranca `topodb` (o `./services/tui/run.sh` desde el repositorio).
4. Abre una conexión local, escribe una consulta, selecciónala y pulsa `ctrl+enter`.
5. Clic derecho en el editor, copiar, y pega en otro panel de tmux.

Si `ctrl+enter` no llega, no pasa nada: `f5` y `ctrl+e` hacen lo mismo. Si el clic derecho abre el menú de tmux en vez del de topodb, revisa que `MouseDown3Pane` siga con el enlace por defecto de tmux.

## ctrl+enter bajo tmux (resuelto en topodb)

Con `extended-keys on` y `extended-keys-format xterm` (el valor por defecto), tmux entrega `ctrl+enter` como `CSI 27;5;13~` y Textual lo leía mal (`ctrl+` o `enter`). topodb pide las teclas extendidas al arrancar (`CSI > 4;2 m`, solo dentro de tmux) y traduce ese formato al que Textual entiende (`tdb_tui/terminal_keys.py`). No hace falta cambiar tu `tmux.conf`. Alternativa sin parche: `set -s extended-keys-format csi-u`.

## ctrl+enter en kitty (verificado en Linux)

kitty manda `ctrl+enter` como `\r`, igual que Enter, y tmux no puede distinguirlas. Solución: en `~/.config/kitty/kitty.conf`

```
map ctrl+enter send_text all \x1b[27;5;13~
map shift+enter send_text all \x1b[27;2;13~
```

y recargar kitty (`ctrl+shift+f5`). Comprobación: `topodb --probe-keys` (o `./services/tui/run.sh --probe-keys`) debe mostrar `b'\x1b[27;5;13~'`. topodb ya traduce ese formato (`terminal_keys.py`). En Mac aplica lo mismo; sin verificar. Mientras tanto `f5` y `ctrl+e` ejecutan igual.

## Comentar con ctrl+/

La misma pulsación llega con nombres distintos y los tres valen:

| Lo que manda la terminal | topodb lee | Cuándo |
|---|---|---|
| byte `0x1F` | `ctrl+underscore` | Sin protocolo de teclado extendido (lo habitual para `ctrl+/` y `ctrl+_`) |
| `CSI 47;5u` o `CSI 27;5;47~` | `ctrl+slash` | kitty con su protocolo, o tmux con `extended-keys` |
| `CSI 55;6u` o `CSI 27;6;55~` | `ctrl+shift+7` | Teclado latino o español, donde `/` es `shift+7` |

Las secuencias están probadas contra el analizador de teclas de topodb; **sin verificar** pulsando las teclas en kitty con tmux ni en Mac. Si no responde, mira con `topodb --probe-keys` qué llega. Si tu teclado manda `ctrl+shift+slash` u otro nombre, añádelo en `keymap.toml`:

```toml
[keys]
toggle_comment = ["ctrl+slash", "ctrl+underscore", "ctrl+shift+7", "ctrl+shift+slash"]
```

El menú de clic derecho («Comentar o descomentar») funciona siempre.

## Modo vim y teclas alt

Medido con `tmux send-keys` en tmux 3.8 (`extended-keys on`, formato `xterm`) y pasando los bytes por el analizador de teclas de topodb; sin verificar pulsando las teclas en kitty:

| Tecla | Bytes que entrega tmux | topodb lee | Resultado |
|---|---|---|---|
| `alt+v` | `CSI 27;3;118~` | `alt+v` | Funciona |
| `alt+n` | `CSI 27;3;110~` | `alt+n` | Funciona |
| `alt+shift+r` | `CSI 27;3;82~` | `alt+R` | **No coincide** con `alt+shift+r`: no reconecta |

En modo vim y bajo tmux, reconecta con la paleta (`ctrl+p` > «Reconectar») o con `ctrl+r` con el foco fuera del editor (árbol o resultados). También puedes asignar otra tecla en `keymap.toml`:

```toml
[keys]
reconnect = ["ctrl+r", "f12"]
```

Escribir `alt+R` ahí no sirve: las teclas se leen en minúscula y chocan con `alt+r` (recargar el panel de datos). `esc`, `ctrl+r` y `ctrl+w` cambian en modo vim: ver [USO.md](USO.md#modo-vim).

## Portapapeles y mouse: solución de problemas

| Síntoma | Solución |
|---|---|
| Copiar no llega al portapapeles bajo tmux | tmux 3.2 o superior y `set -g set-clipboard external`. topodb ejecuta `tmux load-buffer -w -`; si tmux falla, cae a OSC 52 y avisa. |
| Copiar no llega fuera de tmux | La terminal debe aceptar OSC 52 (kitty lo acepta por defecto). |
| Clic derecho abre el menú de tmux | `set -g mouse on` y el enlace por defecto de `MouseDown3Pane`. |
| Los divisores no se arrastran | `set -g mouse on` en tmux. |
| `topodb --probe-keys` muestra `b'\r'` para `ctrl+enter` | Falta el `map` de kitty de arriba. Mientras tanto, `f5` y `ctrl+e`. |
