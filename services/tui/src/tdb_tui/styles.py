# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Hoja de estilos global de la tui: solo variables del tema, botones planos y widgets de Textual.
"""Todo color sale de variables del tema (`$surface`, `$primary`, `$tdb-*`...); sin hex fijos."""

APP_CSS = """
Screen { layers: default overlay; }
#main { height: 1fr; }
#sidebar { width: 34; background: $surface; }
#sidebar Tree { height: 1fr; }
#notice { padding: 1; color: $tdb-warn; display: none; }
#center { width: 1fr; }
#work { height: 1fr; }
#left { width: 1fr; }
#editors { height: 1fr; }
#results { height: 1fr; background: $surface; }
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
DataPanel #d-status { height: 1; padding: 0 1; color: $tdb-muted; background: $surface; }
#res-info { height: 1; padding: 0 1; color: $tdb-muted; background: $surface; }
SqlEditor { height: 1fr; border: round $panel; }
SqlEditor:focus { border: round $primary; }

Tree { background: $surface; }
Tree > .tree--guides { color: $panel; }
Tree > .tree--guides-hover { color: $tdb-muted; }
Tree > .tree--guides-selected { color: $primary; }
Tree > .tree--cursor { background: $panel; color: $text; text-style: bold; }
Tree:focus > .tree--cursor { background: $panel; color: $text; text-style: bold underline; }

Tabs { background: $surface; }
Tab { background: $surface; color: $tdb-muted; }
Tab:hover { color: $text; }
Tab.-active { background: $surface; color: $text; text-style: bold; }
Tabs .underline--bar { color: $primary; background: $panel; }

DataTable { background: $surface; color: $text; }
DataTable > .datatable--header { background: $panel; color: $text; text-style: bold; }
DataTable > .datatable--odd-row { background: $panel 30%; }
DataTable > .datatable--even-row { background: $surface; }
DataTable > .datatable--cursor { background: $primary; color: $tdb-on-primary; text-style: bold; }
DataTable > .datatable--hover { background: $panel; }
RichLog { background: $surface; color: $text; }

OptionList { background: $surface; }
OptionList > .option-list--option-highlighted { background: $primary; color: $tdb-on-primary;
    text-style: bold; }
OptionList > .option-list--option-hover { background: $panel; color: $text; }

FooterKey:hover { background: $panel; color: $text; }

Toast { background: $surface; color: $text; border: round $primary; padding: 0 1; }
Toast.-information { border: round $tdb-ok; }
Toast.-warning { border: round $tdb-warn; }
Toast.-error { border: round $tdb-bad; }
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
"""
