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
| Siguiente página de resultados | `f8` | |
| Paleta de comandos | `ctrl+p` | |
| Menú contextual | clic derecho | Editor, resultados y árbol |
| Salir | `ctrl+q` | Pide confirmación con transacción abierta |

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
2. Pon `connections.toml` y `policies.toml` mínimos en `~/.config/tdb` (ejemplo en `services/tui/README.md`).
3. Arranca `./services/tui/run.sh`.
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
