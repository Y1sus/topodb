# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Hoja de estilos global de la tui: solo variables del tema, botones planos y widgets de Textual.
"""Todo color sale de variables del tema (`$surface`, `$primary`, `$tdb-*`...); sin hex fijos."""

APP_CSS = """
Screen { layers: default overlay; }
#main { height: 1fr; }
#sidebar { width: 34; background: $background; }
#sidebar Tree { height: 1fr; }
#notice { padding: 1; color: $tdb-warn; display: none; }
#center { width: 1fr; }
#work { height: 1fr; }
#left { width: 1fr; }
#editors { height: 2fr; }
#results { height: 3fr; background: $surface; }
#split-data, #data-panel { display: none; }
#data-panel { width: 50%; background: $surface; }
#tree-filter { height: 1; border: none; padding: 0 1; background: $panel; display: none; }
#tree-filter:focus { border: none; background: $panel; }
DataPanel .d-filter { height: 1; }
DataPanel .d-label { width: 10; padding: 0 1; color: $tdb-muted; }
DataPanel Input { height: 1; border: none; padding: 0 1; background: $panel; }
DataPanel Input:focus { border: none; background: $background; }
DataPanel .d-buttons { height: 1; }
DataPanel .d-buttons Button { margin: 0 1 0 0; padding: 0; min-width: 0; }
DataPanel #d-table { height: 1fr; }
DataPanel #d-mode { width: 1fr; height: 1; padding: 0 1; color: $tdb-muted; }
DataPanel #d-mode.-readonly { color: $tdb-warn; text-style: bold; }
DataPanel #d-cell { display: none; position: absolute; height: 1; }
DataPanel #d-status { height: 1; padding: 0 1; color: $tdb-muted; background: $surface; }
#res-bar { height: 1; background: $surface; }
#res-info { width: 1fr; height: 1; padding: 0 1; color: $tdb-muted; background: $surface; }
#res-copy-fmt, #d-copy-fmt { min-width: 11; }
SqlEditor { height: 1fr; border: round $panel; border-title-color: $tdb-muted; }
#editors:focus-within SqlEditor { border: round $tdb-info; border-title-color: $tdb-info;
    border-title-style: bold; }

/* foco de panel: borde fino siempre reservado; con foco cambian el color y la cabecera */
#sidebar, #results, #data-panel { border: round $panel; border-title-color: $tdb-muted; }
#sidebar:focus-within, #results:focus-within, #data-panel:focus-within {
    border: round $tdb-info; border-title-color: $tdb-info; border-title-style: bold; }
SqlEditor { border-subtitle-align: left; border-subtitle-color: $text; }
SqlEditor.-beep { border-subtitle-color: $tdb-warn; border-subtitle-style: reverse; }

Tree { background: $surface; overflow-x: hidden; }
#sidebar Tree { background: $background; }
Tree > .tree--guides { color: $panel; }
Tree > .tree--guides-hover { color: $tdb-muted; }
Tree > .tree--guides-selected { color: $primary; }
Tree > .tree--cursor { background: $panel; color: $text; text-style: bold; }
Tree:focus > .tree--cursor { background: $panel; color: $text; text-style: bold underline; }

Tabs { background: $surface; }
#editors Tab { padding: 0; margin: 0 1 0 0; }
Tab { background: $surface; color: $text; text-style: none; }
Tab:hover { background: $panel 50%; color: $text; }
Tab.-active { background: $panel; color: $text; text-style: bold; }
Tabs:focus Tab.-active { background: $panel; color: $text; text-style: bold; }
Tabs .underline--bar { color: $primary; background: $panel; }
Tabs:focus .underline--bar { color: $primary; background: $panel; }

DataTable { background: $surface; color: $text; }
DataTable > .datatable--header { background: $panel; color: $text; text-style: bold; }
DataTable > .datatable--odd-row { background: $panel 30%; }
DataTable > .datatable--even-row { background: $surface; }
DataTable > .datatable--cursor { background: $primary; color: $tdb-on-primary; text-style: bold; }
DataTable > .datatable--hover { background: $panel; }
DataTable > .grid--selection { background: $input-selection-background;
    color: $input-selection-foreground; }
#results DataTable > .datatable--cursor, DataPanel DataTable > .datatable--cursor {
    background: $panel; color: $text; }
#results DataTable:focus > .datatable--cursor, DataPanel DataTable:focus > .datatable--cursor {
    background: $primary; color: $tdb-on-primary; }
RichLog { background: $surface; color: $text; }

OptionList { background: $surface; }
OptionList > .option-list--option-highlighted { background: $primary; color: $tdb-on-primary;
    text-style: bold; }
OptionList > .option-list--option-hover { background: $panel; color: $text; }

FooterKey:hover { background: $panel; color: $text; }
ModeBadge { dock: right; width: 9; height: 1; content-align: center middle; text-style: bold;
    color: $surface; }
ModeBadge.-normal { background: $tdb-info; }
ModeBadge.-insert { background: $tdb-ok; }
ModeBadge.-visual { background: $tdb-orange; }
ModeBadge.-replace { background: $tdb-bad; }
ModeBadge.-command { background: $tdb-warn; }

ToastRack { margin-bottom: 2; }
Toast { background: $surface; color: $text; border: none; padding: 0 1; margin-top: 0;
    width: auto; min-width: 20; max-width: 60; height: 1; }
Toast.-information { border-left: outer $tdb-ok; }
Toast.-warning { border-left: outer $tdb-warn; }
Toast.-error { border-left: outer $tdb-bad; }
Toast .toast--title { text-style: bold; }

Button { border: none; background: $panel; color: $text; text-style: none; }
Button:hover { text-style: underline; background-tint: transparent; }
Button:focus { text-style: bold reverse; background-tint: transparent; }
Button.-active { text-style: bold reverse; }
Button.-primary { background: $primary; color: $tdb-on-primary; }
Button.-error { background: $error; color: $tdb-on-danger; }
Button:disabled { background: $background; color: $tdb-muted; text-opacity: 100%; opacity: 100%;
    text-style: italic; }

Input { background: $background; color: $text; border: round $panel; padding: 0 1; }
Input:focus { border: round $primary; }
Input > .input--placeholder { color: $tdb-muted; }
Select > SelectCurrent { background: $background; border: round $panel; }
Select:focus > SelectCurrent { border: round $primary; }
SelectCurrent .arrow { color: $tdb-muted; }
SelectOverlay { background: $surface; border: round $primary; }
Checkbox, RadioButton, RadioSet { background: transparent; }
ToggleButton > .toggle--button { color: $background; background: $background; }
ToggleButton.-on > .toggle--button { color: $tdb-on-primary; background: $primary; }

/* gestor de conexiones: va aquí porque el CSS de la app pisa al DEFAULT_CSS de los modales */
ConnectionForm > Vertical { width: 100; height: 100%; }
ConnectionForm TabbedContent { height: 1fr; }
ConnectionForm TabPane { padding: 0; height: 1fr; }
ConnectionForm .pane { height: 1fr; padding: 1 1 0 1; }
ConnectionForm .row { height: 1; }
ConnectionForm .lbl { width: 15; color: $tdb-muted; }
ConnectionForm .row Input { width: 1fr; height: 1; border: none; padding: 0 1;
    background: $panel; }
ConnectionForm .row Input:focus { border: none; background: $background; }
ConnectionForm .row Input:disabled { background: $surface; }
ConnectionForm .row Select { width: 1fr; height: 1; }
ConnectionForm .row Select > SelectCurrent { border: none; height: 1; padding: 0 1;
    background: $panel; }
ConnectionForm .row Select:focus > SelectCurrent { border: none; background: $background; }
ConnectionForm .row RadioSet { width: 1fr; height: 1; layout: horizontal; border: none;
    padding: 0; }
ConnectionForm .row RadioSet:focus { border: none; }
ConnectionForm .row RadioButton { padding: 0 2 0 0; height: 1; }
ConnectionForm .err { height: 1; padding: 0 0 0 15; color: $tdb-bad; }
ConnectionForm .hint { height: auto; padding: 0 0 0 15; color: $tdb-muted; }
ConnectionForm .section { height: 1; margin-top: 1; color: $tdb-info; text-style: bold; }
ConnectionForm .checks { height: 1; padding: 0 0 0 15; }
ConnectionForm .checks Checkbox { margin-right: 2; padding: 0; height: 1; width: auto; }
ConnectionForm #sec { height: auto; padding: 0 1; background: $background;
    border-left: thick $primary; }
ConnectionForm #probe { height: 2; padding: 0 1; }
ConnectionForm #probe.-ok { color: $tdb-ok; }
ConnectionForm #probe.-bad { color: $tdb-bad; }
ConnectionForm #probe.-busy { color: $tdb-info; }
ConnectionForm #forget { margin-left: 15; }
ConnectionForm .buttons { dock: bottom; height: 2; }
ConnectionForm .grow { width: 1fr; }
EnvironmentsModal > Vertical { width: 100; height: 100%; }
EnvironmentsModal #ev-main { height: 1fr; }
EnvironmentsModal #ev-list { width: 32; height: 100%; border: round $panel; }
EnvironmentsModal #ev-list:focus { border: round $primary; }
EnvironmentsModal #ev-form { width: 1fr; height: 100%; padding: 0 1; }
EnvironmentsModal .row { height: 1; margin-bottom: 1; }
EnvironmentsModal .lbl { width: 12; color: $tdb-muted; }
EnvironmentsModal .row Input { width: 1fr; height: 1; border: none; padding: 0 1;
    background: $panel; }
EnvironmentsModal .row Input:focus { border: none; background: $background; }
EnvironmentsModal .row Input:disabled { background: $surface; }
EnvironmentsModal .row Select { width: 1fr; height: 1; }
EnvironmentsModal .row Select > SelectCurrent { border: none; height: 1; padding: 0 1;
    background: $panel; }
EnvironmentsModal .row Select:focus > SelectCurrent { border: none; background: $background; }
EnvironmentsModal #ev-rules { height: auto; padding: 0 1; background: $background;
    border-left: thick $primary; }
EnvironmentsModal #ev-error { height: 2; color: $tdb-bad; }
EnvironmentsModal #ev-actions { height: 1; margin-top: 1; }
EnvironmentsModal #ev-actions Button { margin-right: 1; }
"""
