# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Diseño de la tui: modales que caben en 60x20 y 200x60, botones planos, foco, Esc y tema en vivo.
from types import SimpleNamespace

import pytest
from fake_session import FakeFactory
from tdb_contracts import (
    Action,
    ColumnSchema,
    ForeignKeySchema,
    HistoryEntry,
    HistoryOutcome,
    IndexSchema,
    StatementKind,
    TableSchema,
)
from tdb_tui import theme as T
from tdb_tui.diff_screen import SchemaDiffScreen, SchemaPickModal
from tdb_tui.export_screen import ExportAllModal
from tdb_tui.flow import Gate, GateKind
from tdb_tui.history_screen import HistoryScreen
from tdb_tui.screens import (
    BaseModal,
    BlockedModal,
    ChoiceModal,
    ConfirmRunModal,
    HelpModal,
    PasswordModal,
)
from tdb_tui.table_screens import DdlModal, PropertiesModal
from tdb_tui.theme_screen import ThemeModal
from tdb_tui.ui import ActionButton
from tdb_tui.widgets import ResultsPanel, SqlEditor
from textual.containers import ScrollableContainer, Vertical
from textual.widgets import Button, DataTable, Input, OptionList
from tui_helpers import (
    SIZE,
    make_app,
    make_store,
    notices,
    open_conn,
    run,
    wait_for,
    wait_screen,
    write_config,
)

SIZES = [(60, 20), (200, 60)]
LONG = "motivo muy largo " * 12


class Risk:
    def __init__(self, value):
        self.value = value


def fake_plan(n=20):
    stmts = [
        SimpleNamespace(
            text=f"DELETE FROM tabla_con_nombre_muy_largo_{i} WHERE c_{i} = 'valor largo'",  # noqa: S608
            kind=StatementKind.DELETE,
            risks=[Risk("delete_without_where"), Risk("write")],
        )
        for i in range(n)
    ]
    return SimpleNamespace(statements=stmts)


def worst_case(kind, tmp_path):
    """Construye el modal con el contenido más grande posible y devuelve (pantalla, preparar)."""
    typing = Gate(GateKind.TYPING, "nombre-de-base-muy-largo", (LONG, LONG, LONG))
    if kind == "confirm":
        return ConfirmRunModal(
            fake_plan(), Gate(GateKind.CONFIRM, None, (LONG, LONG)), "production"
        )
    if kind == "confirm_typing":
        return ConfirmRunModal(fake_plan(), typing, "production")
    if kind == "password":
        return PasswordModal("Conexión con un nombre extremadamente largo " * 3)
    if kind == "blocked":
        return BlockedModal([LONG] * 8)
    if kind == "choice":
        return ChoiceModal("¿Sobrescribir?" * 4, "mensaje " * 120, "Sobrescribir", "Cancelar")
    if kind == "help":
        return HelpModal(error=LONG * 3)
    if kind == "export":
        return ExportAllModal(tmp_path / ("d" * 80), "nombre" * 10, "SELECT " + "columna, " * 80)
    if kind == "pick":
        return SchemaPickModal([("Conexión " + "x" * 60, "a"), ("Otra " + "y" * 60, "b")], "a")
    if kind == "diff":
        return SchemaDiffScreen(
            "linea larga " * 40 + "\n" * 5 + "x" * 300, "resumen " * 30, str, str
        )
    if kind == "theme":
        return ThemeModal()
    if kind == "ddl":
        return DdlModal(
            "base." + "tabla_larga" * 6, "CREATE TABLE t (\n" + "  c int,\n" * 80 + ");", str
        )
    if kind == "properties":
        return PropertiesModal("base.tabla", worst_schema())
    raise AssertionError(kind)


def worst_schema():
    cols = tuple(
        ColumnSchema(f"columna_{i}" * 3, "varchar(255)", False, "x" * 30) for i in range(40)
    )
    return TableSchema(
        "t",
        cols,
        (cols[0].name,),
        tuple(IndexSchema(f"idx_{i}" * 5, (cols[i].name,)) for i in range(10)),
        tuple(
            ForeignKeySchema(f"fk_{i}" * 5, (cols[i].name,), "otra_tabla" * 3, ("id",), "CASCADE")
            for i in range(10)
        ),
    )


KINDS = [
    "confirm",
    "confirm_typing",
    "password",
    "blocked",
    "choice",
    "help",
    "export",
    "pick",
    "diff",
    "theme",
    "ddl",
    "properties",
]


def card_of(screen):
    return next(c for c in screen.children if isinstance(c, Vertical))


def fit_problems(screen):
    """Incumplimientos: tarjeta fuera de pantalla, desborde horizontal o botones tapados."""
    problems = []
    card = card_of(screen)
    area = card.content_region
    if not screen.region.contains_region(card.region):
        problems.append(f"tarjeta {card.region} fuera de {screen.region}")
    if card.max_scroll_x:
        problems.append("la tarjeta se desplaza en horizontal")
    for w in card.walk_children():
        if not w.display or w.region.area == 0:
            continue
        scrolls = isinstance(w, ScrollableContainer) and not isinstance(w, (Input, DataTable))
        if scrolls and w.max_scroll_x:
            problems.append(f"{w} desplaza en horizontal")
        if w.region.x < area.x or w.region.right > area.right:
            problems.append(f"{w} sale por los lados: {w.region} vs {area}")
    for b in card.query(Button):
        if b.display and not area.contains_region(b.region):
            problems.append(f"botón {b.id} tapado: {b.region} vs {area}")
    return problems


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
@pytest.mark.parametrize("kind", KINDS)
def test_todo_modal_cabe_en_pantalla_sin_desbordar(tmp_path, kind, size):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            app.push_screen(worst_case(kind, tmp_path))
            await pilot.pause()
            await pilot.pause()
            assert isinstance(app.screen, BaseModal)
            assert fit_problems(app.screen) == []

    run(go())


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_historial_cabe_en_pantalla(tmp_path, size):
    async def go():
        store = make_store(tmp_path)
        app = make_app(tmp_path, FakeFactory(), history_store=store)
        for i in range(5):
            store.record(
                HistoryEntry(
                    ts=f"2026-03-0{1 + i}T10:00:00.000000Z",
                    connection_id="loc",
                    environment="local",
                    text="select * from tabla_larga where " + "x = 1 and " * 30,
                    kind=StatementKind.SELECT,
                    outcome=HistoryOutcome.COMPLETED,
                    action=Action.ALLOW,
                )
            )
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            await pilot.press("f9")
            screen = await wait_screen(app, pilot, HistoryScreen, "#h-table")
            await wait_for(lambda: screen.idle and screen.done_seq > 0, pilot)
            await pilot.pause()
            assert fit_problems(screen) == []

    run(go())


def test_el_escaner_de_ajuste_detecta_un_modal_que_no_cabe(tmp_path):
    """Sabotaje: un modal de ancho fijo 80 sin max-width desborda 60x20 y el chequeo lo ve."""

    class Ancho(BlockedModal):
        DEFAULT_CSS = "Ancho > Vertical { width: 80; max-width: 200; }"

    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=(60, 20)) as pilot:
            await pilot.pause()
            app.push_screen(Ancho(["x"]))
            await pilot.pause()
            await pilot.pause()
            assert fit_problems(app.screen) != []

    run(go())


# ------------------------------------------------------------------ botones, foco y Esc


def test_botones_planos_con_etiqueta_y_tecla_atenuada(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            app.push_screen(ConfirmRunModal(fake_plan(1), Gate(GateKind.CONFIRM, None, ("ojo",))))
            await pilot.pause()
            ok = app.screen.query_one("#confirm", ActionButton)
            cancel = app.screen.query_one("#cancel", ActionButton)
            assert ok.label.plain == "Ejecutar ⏎" and cancel.label.plain == "Cancelar esc"
            assert any("tdb-muted" in str(s.style) for s in cancel.label.spans)
            assert any("italic" in str(s.style) for s in ok.label.spans)
            assert ok.size.height == 1 and ok.styles.border_top[0] in ("", "none")

    run(go())


def test_el_boton_primario_nace_enfocado_y_esc_cierra(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            for modal, primary in (
                (
                    ConfirmRunModal(fake_plan(1), Gate(GateKind.CONFIRM, None, ("a",)), "x", False),
                    "confirm",
                ),
                (BlockedModal(["x"]), "close"),
                (HelpModal(), "close"),
            ):
                app.push_screen(modal)
                await pilot.pause()
                assert app.focused is not None and app.focused.id == primary
                await pilot.press("escape")
                await pilot.pause()
                assert not isinstance(app.screen, BaseModal)

    run(go())


def test_choice_modal_conserva_su_foco_y_esc_responde_no(tmp_path):
    """El foco inicial sigue en «No» (seguro): Enter nunca confirma un borrado por accidente."""

    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            answers = []
            app.push_screen(ChoiceModal("t", "m", "Sí", "No"), answers.append)
            await pilot.pause()
            assert app.focused.id == "no"
            await pilot.press("enter")
            await pilot.pause()
            assert answers == [False]
            app.push_screen(ChoiceModal("t", "m", "Sí", "No"), answers.append)
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            assert answers == [False, False]

    run(go())


def test_variantes_peligro_y_primario_por_accion(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            plan = fake_plan(1)
            gate = Gate(GateKind.CONFIRM, None, ("a",))
            app.push_screen(ConfirmRunModal(plan, gate, "local", False))
            await pilot.pause()
            assert app.screen.query_one("#confirm", Button).variant == "primary"
            app.pop_screen()
            app.push_screen(ConfirmRunModal(plan, gate, "production", True))
            await pilot.pause()
            assert app.screen.query_one("#confirm", Button).variant == "error"
            app.pop_screen()
            app.push_screen(ConfirmRunModal(plan, Gate(GateKind.TYPING, "x", ("a",)), "p"))
            await pilot.pause()
            btn = app.screen.query_one("#confirm", Button)
            assert btn.variant == "error" and btn.disabled

    run(go())


@pytest.mark.parametrize(
    ("kind", "css"),
    [
        (GateKind.ALLOW, "sev-allow"),
        (GateKind.CONFIRM, "sev-confirm"),
        (GateKind.TYPING, "sev-typing"),
        (GateKind.BLOCK, "sev-block"),
    ],
)
def test_motivo_del_guardia_lleva_el_color_de_su_severidad(tmp_path, kind, css):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            app.push_screen(ConfirmRunModal(fake_plan(1), Gate(kind, "t", ("razón",)), "x"))
            await pilot.pause()
            reason = app.screen.query_one(".reason")
            assert reason.has_class(css)
            expected = {
                "sev-allow": "tdb-ok",
                "sev-confirm": "tdb-warn",
                "sev-typing": "tdb-orange",
                "sev-block": "tdb-bad",
            }[css]
            assert reason.styles.color.hex.lower() == app.tdb_var(expected).lower()

    run(go())


def test_pantalla_bloqueada_y_modales_usan_borde_redondeado_y_scrim(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            app.push_screen(BlockedModal(["x"]))
            await pilot.pause()
            card = card_of(app.screen)
            assert card.styles.border_top[0] == "round"
            assert app.screen.styles.background.a < 1

    run(go())


# ------------------------------------------------------------------ tema


def test_por_defecto_usa_catppuccin_mocha_y_resalta_sql(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            assert app.theme == "catppuccin-mocha"
            ed = app.active_editor()
            assert ed.theme == "tdb-catppuccin-mocha"
            assert ed.language == "sql"
            assert app.theme_state.ok and notices(app, "error") == []

    run(go())


def test_theme_toml_elige_tema_e_iconos(tmp_path):
    cfg = write_config(tmp_path / "cfg")
    (cfg / "theme.toml").write_text('theme = "catppuccin-latte"\nicons = "ascii"\n')

    async def go():
        app = make_app(tmp_path, FakeFactory(), config_path=cfg, theme_env={})
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            assert (
                app.theme == "catppuccin-latte"
                and app.active_editor().theme == "tdb-catppuccin-latte"
            )
            assert app.icon("run") == ">" and app.current_theme.dark is False
            app.push_screen(HelpModal())
            await pilot.pause()
            assert str(app.screen.query_one(".title").render()).startswith("? ")

    run(go())


@pytest.mark.parametrize("text", ['theme = "no-existe"\n', "theme = \n", 'icons = "x"\n'])
def test_theme_toml_invalido_cae_a_fabrica_y_notifica_sin_traceback(tmp_path, text):
    cfg = write_config(tmp_path / "cfg")
    (cfg / "theme.toml").write_text(text)

    async def go():
        app = make_app(tmp_path, FakeFactory(), config_path=cfg, theme_env={})
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            assert app.theme == "catppuccin-mocha" and app.icon_mode == "unicode"
            errors = notices(app, "error")
            assert len(errors) == 1 and "theme.toml" in errors[0] and "Traceback" not in errors[0]

    run(go())


def test_iconos_ascii_por_variable_de_entorno(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory(), theme_env={"TDB_ICONS": "ascii"})
        async with app.run_test(size=SIZE) as pilot:
            app.push_screen(BlockedModal(["x"]))
            await pilot.pause()
            title = str(app.screen.query_one(".title").render())
            assert title.startswith("x ") and not any(g in title for g, _ in T.ICONS.values())

    run(go())


def test_cambiar_tema_vista_previa_esc_restaura_y_enter_guarda(tmp_path):
    cfg = write_config(tmp_path / "cfg")

    async def go():
        app = make_app(tmp_path, FakeFactory(), config_path=cfg, theme_env={})
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.action_change_theme()
            await wait_screen(app, pilot, ThemeModal, "#themes")
            box = app.screen.query_one("#themes", OptionList)
            assert box.highlighted == 0
            await pilot.press("down", "down", "down")
            await pilot.pause()
            assert app.theme == "catppuccin-latte"
            assert app.active_editor().theme == "tdb-catppuccin-latte"
            await pilot.press("escape")
            await pilot.pause()
            assert app.theme == "catppuccin-mocha" and not (cfg / "theme.toml").exists()
            assert app.active_editor().theme == "tdb-catppuccin-mocha"
            app.action_change_theme()
            await wait_screen(app, pilot, ThemeModal, "#themes")
            await pilot.press("down", "enter")
            await pilot.pause()
            assert app.theme == "catppuccin-macchiato"
            assert (cfg / "theme.toml").read_text() == 'theme = "catppuccin-macchiato"\n'
            assert any("guardado" in n for n in notices(app, "information"))

    run(go())


def test_cambiar_tema_con_archivo_invalido_vale_solo_la_sesion_y_avisa(tmp_path):
    cfg = write_config(tmp_path / "cfg")
    (cfg / "theme.toml").write_text('theme = "no-existe"\n')

    async def go():
        app = make_app(tmp_path, FakeFactory(), config_path=cfg, theme_env={})
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.action_change_theme()
            await wait_screen(app, pilot, ThemeModal, "#themes")
            await pilot.press("down", "enter")
            await pilot.pause()
            assert app.theme == "catppuccin-macchiato"
            assert (cfg / "theme.toml").read_text() == 'theme = "no-existe"\n'
            assert any("solo esta sesión" in n for n in notices(app, "warning"))

    run(go())


def test_la_paleta_ofrece_cambiar_tema_y_reemplaza_al_de_textual(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE):
            titles = [c.title for c in app.get_system_commands(app.screen)]
            assert titles.count("Cambiar tema") == 1 and "Theme" not in titles

    run(go())


def test_ambiente_se_repinta_al_cambiar_de_tema(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot, "prod")
            before = ed.styles.border_top[1].hex.lower()
            app.theme = "catppuccin-latte"
            await pilot.pause()
            await pilot.pause()
            after = ed.styles.border_top[1].hex.lower()
            expected = app.env_tone(*app._env_of(app.connection("prod"))).lower()
            assert after == expected and after != before
            pal = T.palette_of(app.current_theme)
            for bg in pal.backgrounds:
                assert T.contrast(T.Color.parse(after), bg) >= 4.5

    run(go())


def test_nulos_atenuados_y_cabecera_de_resultados(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            from tdb_contracts import Column

            panel = app.query_one(ResultsPanel)
            panel.set_result((Column("a", "int"),), [(None,), (1,)], False, None)
            await pilot.pause()
            table = panel.query_one("#res-table", DataTable)
            cell = table.get_cell_at((0, 0))
            assert cell.plain == "<null>" and "italic" in str(cell.style)
            assert app.tdb_var("tdb-muted").lower() in str(cell.style).lower()

    run(go())


def test_modo_textual_ansi_arranca_sin_romper_el_css(tmp_path):
    cfg = write_config(tmp_path / "cfg")
    (cfg / "theme.toml").write_text('theme = "ansi-dark"\n')

    async def go():
        app = make_app(tmp_path, FakeFactory(), config_path=cfg, theme_env={})
        async with app.run_test(size=SIZE) as pilot:
            await pilot.pause()
            app.push_screen(ConfirmRunModal(fake_plan(1), Gate(GateKind.TYPING, "x", ("a",))))
            await pilot.pause()
            assert app.theme == "ansi-dark" and notices(app, "error") == []
            assert isinstance(app.query_one(SqlEditor).theme, str)

    run(go())


def test_exportar_todo_no_mueve_los_botones_al_cambiar_el_foco(tmp_path):
    """Regresión: el foco del RadioSet lo agrandaba y el clic en «Exportar» caía en el vacío."""
    import asyncio

    from tdb_tui.app import TdbApp
    from tdb_tui.export_screen import ExportAllModal

    async def go():
        app = TdbApp(config_path=tmp_path / "cfg", export_dir=tmp_path)
        async with app.run_test(size=(140, 48)) as pilot:
            app.push_screen(ExportAllModal(tmp_path, "todo", "select 1"), lambda r: None)
            await pilot.pause()
            ok = app.screen.query_one("#ea-ok")
            antes = ok.region
            app.screen.query_one("#ea-fmt").focus()
            await pilot.pause()
            assert ok.region == antes
            ok.focus()
            await pilot.pause()
            assert ok.region == antes

    asyncio.run(go())
