# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Tema de la tui: contraste WCAG en los 4 Catppuccin, colores solo del tema, ambiente, theme.toml.
import ast
import re
from pathlib import Path

import pytest
import tdb_tui
import textual
from fake_session import FakeFactory
from tdb_config import ConfigError
from tdb_tui import theme as T
from tdb_tui.styles import APP_CSS
from textual.color import COLOR_NAME_TO_RGB, Color
from textual.theme import BUILTIN_THEMES
from tui_helpers import SIZE, make_app, open_conn, run, settle

SRC = Path(tdb_tui.__file__).parent
FLAVORS = T.CATPPUCCIN
HEX = re.compile(r"#[0-9a-fA-F]{8}\b|#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3,4}\b")
COLOR_PROPS = re.compile(
    r"^(color|background|border[a-z-]*|outline[a-z-]*|tint|background-tint|scrollbar[a-z-]*"
    r"|link-[a-z-]*)$"
)
NAMED = {n for n in COLOR_NAME_TO_RGB if n not in ("transparent",)}
STYLE_CALLS = {"stylize", "parse", "append", "Style", "Text"}


def theme(name):
    return T.canonical_theme(BUILTIN_THEMES[name])  # el tema tal como lo registra la app


def variables_of(t):
    merged = {**t.to_color_system().generate(), **t.variables, **T.tdb_variables(t)}
    return merged


def color_of(t, name, over=None):
    pal = T.palette_of(t)
    base = over or pal.background
    return T.blend_over(T.resolve(variables_of(t)[name], base), base)


# ----------------------------------------------------------------------------- contraste

TEXT_ON = (
    ("text", ("background", "surface", "panel")),
    ("text-muted", ("background", "surface")),
    ("tdb-muted", ("background", "surface", "panel")),
    ("tdb-ok", ("background", "surface")),
    ("tdb-warn", ("background", "surface")),
    ("tdb-orange", ("background", "surface")),
    ("tdb-bad", ("background", "surface")),
    ("tdb-info", ("background", "surface")),
    ("input-selection-foreground", ("input-selection-background",)),
    ("footer-key-foreground", ("footer-key-background",)),
    ("footer-description-foreground", ("footer-description-background",)),
    ("footer-foreground", ("footer-background",)),
    ("tdb-on-primary", ("primary",)),
    ("tdb-on-danger", ("error",)),
)


@pytest.mark.parametrize("name", FLAVORS)
def test_contraste_wcag_45_en_los_4_catppuccin(name):
    t = theme(name)
    fails = []
    for fg, bgs in TEXT_ON:
        for bg in bgs:
            bgc = color_of(t, bg)
            fgc = color_of(t, fg, bgc)
            ratio = T.contrast(fgc, bgc)
            if ratio < 4.5:
                fails.append(f"{fg} sobre {bg}: {ratio:.2f}")
    assert fails == []


@pytest.mark.parametrize("name", FLAVORS)
def test_filas_alternas_y_selector_de_tema_son_legibles(name):
    t = theme(name)
    pal = T.palette_of(t)
    odd = T.mix(pal.surface, pal.panel, 0.30)
    assert T.contrast(pal.text, odd) >= 4.5
    assert T.contrast(pal.text, T.cursor_line_bg(pal)) >= 4.5


@pytest.mark.parametrize("name", FLAVORS)
def test_colores_de_sintaxis_con_contraste_sobre_el_editor(name):
    t = theme(name)
    pal = T.palette_of(t)
    for role, color in T.syntax_colors(t, pal).items():
        for bg in (pal.surface, T.cursor_line_bg(pal)):
            assert T.contrast(color, bg) >= 4.5, (name, role)


def test_ensure_contrast_conserva_lo_que_ya_cumple_y_corrige_lo_demas():
    dark, light = Color.parse("#181825"), Color.parse("#eff1f5")
    ok = Color.parse("#f5e0dc")
    assert T.ensure_contrast(ok, dark) == ok.with_alpha(1)
    for hexa in ("#ff0000", "#00aa00", "#888888", "#0000ff", "#ffff00", "#cc2222", "#1a1a1a"):
        for bg in (dark, light):
            out = T.ensure_contrast(Color.parse(hexa), bg)
            assert T.contrast(out, bg) >= 4.5, (hexa, bg)


def test_ensure_contrast_con_varios_fondos_y_caso_imposible():
    bgs = [Color.parse("#181825"), Color.parse("#45475a")]
    assert T.contrast(T.ensure_contrast(Color.parse("#ff0000"), bgs), bgs[1]) >= 4.5
    gray = Color.parse("#777777")
    out = T.ensure_contrast(Color.parse("#777777"), gray)
    assert out in (T.WHITE, T.BLACK) or T.contrast(out, gray) >= 4.5


# ----------------------------------------------------------------------------- ambiente


@pytest.mark.parametrize("name", FLAVORS)
@pytest.mark.parametrize(
    "raw", ["#00aa00", "#ff0000", "#888888", "#ffff00", "#0000ff", "#fff", "zz"]
)
@pytest.mark.parametrize("role", [None, "ok", "warn", "bad"])
def test_color_de_ambiente_ajustado_cumple_contraste(name, raw, role):
    pal = T.palette_of(theme(name))
    tone = Color.parse(T.env_text(raw, role, pal))
    for bg in pal.backgrounds:
        assert T.contrast(tone, bg) >= 4.5
    bg, fg = T.env_badge(raw, role, pal)
    assert T.contrast(Color.parse(fg), Color.parse(bg)) >= 4.5


def test_ambiente_sin_color_propio_toma_verde_amarillo_rojo_del_tema():
    for name in FLAVORS:
        pal = T.palette_of(theme(name))
        for role, expected in (("ok", pal.success), ("warn", pal.warning), ("bad", pal.error)):
            assert T.env_base(T.NEUTRAL, role, pal) == expected
            assert T.env_base("no-es-color", role, pal) == expected
        assert T.env_base("#123456", "bad", pal, harmonize=False) == Color.parse("#123456")


@pytest.mark.parametrize(
    ("name", "policy", "prod", "role"),
    [
        ("local", "open", False, "ok"),
        ("develop", "open", False, "warn"),
        ("Desarrollo-dev", "x", False, "warn"),
        ("staging", "open", False, "warn"),
        ("production", "strict", False, "bad"),
        ("x", "x", True, "bad"),
        ("otro", "otra", False, None),
    ],
)
def test_rol_del_ambiente_por_nombre(name, policy, prod, role):
    assert T.env_role(name, policy, prod) == role


def test_color_propio_vs_relleno():
    assert T.has_own_color("#00aa00") and not T.has_own_color(T.NEUTRAL)
    assert not T.has_own_color("") and not T.has_own_color("rojo-no")


# ---------------------- solo variables del tema


def find_hex(text):
    return HEX.findall(text)


def css_blocks():
    """(origen, css) de la hoja global y de todo DEFAULT_CSS de las clases de la tui."""
    import importlib
    import inspect
    import pkgutil

    blocks = [("APP_CSS", APP_CSS)]
    for mod in pkgutil.iter_modules(tdb_tui.__path__):
        module = importlib.import_module(f"tdb_tui.{mod.name}")
        for cname, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ != module.__name__:
                continue
            css = cls.__dict__.get("DEFAULT_CSS") or cls.__dict__.get("CSS")
            if css:
                blocks.append((f"{mod.name}.{cname}", css))
    return blocks


def css_literal_colors(css):
    """Hex fijos, rgb()/hsl() y colores con nombre en propiedades de color de un CSS."""
    hits = [h for h in find_hex(re.sub(r"#[a-z][a-z0-9_-]*\s*[{,]", "", css))]
    hits += re.findall(r"\b(?:rgba?|hsla?)\(", css)
    for decl in re.findall(r"([a-z-]+)\s*:\s*([^;{}]+);", css):
        prop, value = decl[0], decl[1]
        if COLOR_PROPS.match(prop):
            hits += [w for w in re.split(r"[\s,]+", value) if w in NAMED]
    return hits


def test_el_css_solo_usa_variables_del_tema():
    blocks = css_blocks()
    assert len(blocks) >= 10
    found = {origin: css_literal_colors(css) for origin, css in blocks}
    assert {k: v for k, v in found.items() if v} == {}


def test_ningun_archivo_fuera_de_theme_py_tiene_hex_fijos():
    offenders = {}
    for path in sorted(SRC.glob("*.py")):
        if path.name == "theme.py":
            continue
        hits = find_hex(path.read_text(encoding="utf-8"))
        if hits:
            offenders[path.name] = hits
    assert offenders == {}


def style_literals(tree):
    """Cadenas de estilo de Rich en `style=`, `Style.parse(...)` y `stylize(...)`."""
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fname = getattr(node.func, "attr", getattr(node.func, "id", ""))
        args = [kw.value for kw in node.keywords if kw.arg == "style"]
        if fname in ("parse", "stylize") and node.args:
            args.append(node.args[0])
        for arg in args:
            for sub in ast.walk(arg):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    out.extend(sub.value.split())
    return out


def test_los_estilos_de_rich_no_usan_colores_con_nombre():
    bad = {}
    for path in sorted(SRC.glob("*.py")):
        if path.name == "theme.py":
            continue
        words = [
            w for w in style_literals(ast.parse(path.read_text(encoding="utf-8"))) if w in NAMED
        ]
        if words:
            bad[path.name] = words
    assert bad == {}


def test_el_escaner_detecta_un_hex_fijo_un_rgb_y_un_color_con_nombre():
    assert css_literal_colors("Foo { color: #ff0000; }") == ["#ff0000"]
    assert css_literal_colors("Foo { background: #abc; }") == ["#abc"]
    assert css_literal_colors("Foo { border: round rgb(1, 2, 3); }")
    assert css_literal_colors("Foo { color: white; }") == ["white"]
    assert css_literal_colors("#cafe { color: $text; } Foo { color: $primary 40%; }") == []


@pytest.mark.parametrize("name", sorted(BUILTIN_THEMES))
def test_toda_variable_del_css_existe_en_todos_los_temas(name):
    t = theme(name)
    available = set(variables_of(t)) | set(T.TDB_VARIABLES)
    used = set()
    for _, css in css_blocks():
        used |= set(re.findall(r"\$([a-z][a-z0-9-]*)", css))
    assert used - available == set()
    assert set(T.TDB_VARIABLES) <= set(T.tdb_variables(t))


def test_variables_tdb_se_pueden_parsear_salvo_ansi():
    for name in BUILTIN_THEMES:
        t = theme(name)
        for var, value in T.tdb_variables(t).items():
            if not t.ansi:
                Color.parse(value)
            assert value, (name, var)


# ----------------------------------------------------------------------------- resaltado

HIGHLIGHTS = Path(textual.__file__).parent / "tree-sitter" / "highlights"


def captures(lang):
    return set(re.findall(r"@([a-zA-Z_][a-zA-Z0-9_.]*)", (HIGHLIGHTS / f"{lang}.scm").read_text()))


@pytest.mark.parametrize("lang", ["sql", "javascript"])
def test_toda_captura_de_sql_y_javascript_tiene_estilo_o_se_ignora_a_proposito(lang):
    missing = {c for c in captures(lang) if c not in T.CAPTURE_ROLE and c not in T.IGNORED_CAPTURES}
    assert missing == set()


@pytest.mark.parametrize("name", FLAVORS)
def test_tema_del_editor_usa_la_paleta_catppuccin(name):
    ta = T.text_area_theme(theme(name))
    assert ta.name == f"tdb-{name}"
    flavor = T.FLAVORS[name]
    pal = T.palette_of(theme(name))
    colors = T.syntax_colors(theme(name), pal)
    assert ta.syntax_styles["keyword"].bold
    assert ta.syntax_styles["comment"].italic
    assert ta.syntax_styles["string"].color.name.lower() == colors["string"].hex6.lower()
    # el tono oficial se respeta si ya cumple 4.5:1; si no, solo se aclara u oscurece
    bgs = (pal.surface, T.cursor_line_bg(pal))
    for role, official in (
        ("keyword", "mauve"),
        ("string", "green"),
        ("number", "peach"),
        ("function", "blue"),
        ("operator", "sky"),
    ):
        raw = Color.parse(flavor[official])
        if min(T.contrast(raw, b) for b in bgs) >= 4.5:
            assert colors[role].hex6.lower() == raw.hex6.lower(), (name, role)
    if name == "catppuccin-mocha":  # el tema por defecto conserva los 5 tonos oficiales
        assert colors["keyword"].hex6.lower() == flavor["mauve"].lower()


# ----------------------------------------------------------------------------- theme.toml

VALID = set(BUILTIN_THEMES)


def read(tmp_path, text=None, env=None):
    if text is not None:
        (tmp_path / "theme.toml").write_text(text, encoding="utf-8")
    return T.read_theme_file(tmp_path, VALID, env or {})


def test_sin_archivo_valen_los_valores_de_fabrica(tmp_path):
    s = read(tmp_path)
    assert (s.theme, s.icons, s.error, s.ok) == ("catppuccin-mocha", "unicode", None, True)


def test_archivo_valido_elige_tema_e_iconos(tmp_path):
    s = read(tmp_path, 'theme = "catppuccin-latte"\nicons = "ascii"\n')
    assert (s.theme, s.icons, s.ok) == ("catppuccin-latte", "ascii", True)


@pytest.mark.parametrize(
    ("text", "line", "field"),
    [
        ('theme = "no-existe"\n', 1, "theme"),
        ('icons = "unicode"\ntheme = 5\n', 2, "theme"),
        ('icons = "emoji"\n', 1, "icons"),
        ('theme = "nord"\nextra = 1\n', 2, "extra"),
        ('theme = "nord"\n[roto\n', 2, ""),
    ],
)
def test_archivo_invalido_cae_a_fabrica_con_archivo_y_linea(tmp_path, text, line, field):
    s = read(tmp_path, text)
    assert not s.ok and (s.theme, s.icons) == ("catppuccin-mocha", "unicode")
    assert s.error.startswith("theme.toml") and f":{line}" in s.error
    if field:
        assert field in s.error
    assert "Traceback" not in s.error


def test_archivo_no_utf8_no_revienta(tmp_path):
    (tmp_path / "theme.toml").write_bytes(b"\xff\xfe\x00")
    s = T.read_theme_file(tmp_path, VALID, {})
    assert not s.ok and "no se pudo leer" in s.error


def test_variable_de_entorno_manda_sobre_el_archivo(tmp_path):
    s = read(tmp_path, 'icons = "unicode"\n', {"TDB_ICONS": "ASCII"})
    assert s.icons == "ascii" and s.ok
    bad = read(tmp_path, None, {"TDB_ICONS": "emoji"})
    assert bad.icons == "unicode" and "TDB_ICONS" in bad.error and not bad.ok


def test_iconos_unicode_y_ascii():
    for name in T.ICONS:
        assert T.icon(name, "unicode") and T.icon(name, "ascii").isascii()
    assert T.icon("run", "ascii") == ">" and T.icon("run") != ">"


def test_persistir_crea_el_archivo_con_permisos_0600(tmp_path):
    assert T.persist_theme(tmp_path, "catppuccin-latte", VALID) is None
    path = tmp_path / "theme.toml"
    assert path.read_text() == 'theme = "catppuccin-latte"\n'
    assert path.stat().st_mode & 0o777 == 0o600
    assert not list(tmp_path.glob(".theme.toml.tmp"))


def test_persistir_solo_cambia_la_linea_del_tema(tmp_path):
    original = '# mi tema\nicons = "ascii"\ntheme = "nord"   # favorito\n'
    (tmp_path / "theme.toml").write_text(original)
    assert T.persist_theme(tmp_path, "catppuccin-frappe", VALID) is None
    assert (tmp_path / "theme.toml").read_text() == (
        '# mi tema\nicons = "ascii"\ntheme = "catppuccin-frappe"\n'
    )


def test_persistir_agrega_el_tema_si_falta(tmp_path):
    (tmp_path / "theme.toml").write_text('icons = "ascii"\n')
    assert T.persist_theme(tmp_path, "catppuccin-mocha", VALID) is None
    assert T.read_theme_file(tmp_path, VALID, {}).theme == "catppuccin-mocha"
    assert T.read_theme_file(tmp_path, VALID, {}).icons == "ascii"


def test_persistir_no_toca_un_archivo_invalido(tmp_path):
    bad = 'theme = "no-existe"\n'
    (tmp_path / "theme.toml").write_text(bad)
    msg = T.persist_theme(tmp_path, "catppuccin-latte", VALID)
    assert msg and "solo esta sesión" in msg
    assert (tmp_path / "theme.toml").read_text() == bad


def test_persistir_con_directorio_no_escribible_informa_sin_excepcion(tmp_path):
    blocker = tmp_path / "archivo"
    blocker.write_text("x")
    msg = T.persist_theme(blocker / "sub", "catppuccin-latte", VALID)
    assert msg and "solo esta sesión" in msg


def test_ordered_themes_pone_catppuccin_primero():
    names = T.ordered_themes(BUILTIN_THEMES)
    assert names[:4] == list(T.CATPPUCCIN)
    assert names[4:] == sorted(names[4:])


def test_config_error_se_reusa_de_tdb_config():
    with pytest.raises(ConfigError):
        T.parse_theme("theme = 1\n", VALID)


def test_tema_por_defecto_es_exactamente_catppuccin_mocha():
    assert T.DEFAULT_THEME == "catppuccin-mocha" == T.CATPPUCCIN[0]
    assert T.read_theme_file(Path("/no/existe"), VALID, {}).theme == "catppuccin-mocha"
    assert TextAreaThemeName(T.text_area_theme(theme("catppuccin-mocha"))) == "tdb-catppuccin-mocha"


def TextAreaThemeName(ta):  # noqa: N802
    return ta.name


def test_scrollbars_usan_la_paleta_mocha():
    v = T.tdb_variables(theme("catppuccin-mocha"))
    pal = T.palette_of(theme("catppuccin-mocha"))
    assert v["scrollbar-background"].lower() == pal.surface.hex6.lower() == "#1e1e2e"
    assert v["scrollbar"].lower() == "#9399b2"
    assert v["scrollbar-hover"].lower() == "#b4befe"
    assert v["scrollbar-corner-color"].lower() == "#1e1e2e"


@pytest.mark.parametrize("name", FLAVORS)
def test_colores_puros_de_ambiente_se_armonizan_con_el_acento_del_tema(name):
    pal = T.palette_of(theme(name))
    flavor = T.FLAVORS[name]
    for raw, accent in (("#ffff00", "yellow"), ("#008000", "green"), ("#ff0000", "red")):
        assert T.env_base(raw, None, pal) == Color.parse(flavor[accent])
        assert T.env_base(raw, None, pal) == T.env_base(raw, None, pal)  # estable
        assert T.contrast(Color.parse(T.env_text(raw, None, pal)), pal.panel) >= T.MIN_CONTRAST
        bg, fg = T.env_badge(raw, None, pal)
        assert bg.lower() == flavor[accent] and T.contrast(Color.parse(fg), Color.parse(bg)) >= 4.5
        assert T.env_base(raw, None, pal, harmonize=False) == Color.parse(raw)


def test_environments_harmonize_en_theme_toml(tmp_path):
    assert read(tmp_path).harmonize is True
    assert read(tmp_path, "[environments]\nharmonize = false\n").harmonize is False
    state = read(tmp_path, "[environments]\nharmonize = 1\n")
    assert not state.ok and "environments.harmonize" in state.error
    assert not read(tmp_path, "[environments]\ncolor = true\n").ok


def test_tema_ansi_no_armoniza_y_recargar_harmonize_repinta(tmp_path):
    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            await open_conn(app, pilot, "prod")
            prod = app._env_of(app.connection("prod"))
            soft = app.env_badge(*prod)[0].lower()
            assert soft == T.FLAVORS["catppuccin-mocha"]["red"]
            (app.config_path / "theme.toml").write_text(
                "[environments]\nharmonize = false\n", encoding="utf-8"
            )
            app.load_theme(announce=True)
            await settle(app, pilot)
            assert app.status_text()[1].lower() == "#ff0000" != soft
            (app.config_path / "theme.toml").unlink()
            app.load_theme(announce=True)
            app.theme = "ansi-dark"
            await settle(app, pilot)
            assert app.env_badge(*prod)[0].lower() == "#ff0000"

    run(go())


@pytest.mark.parametrize("name", sorted(T.CANONICAL_LAYERS))
def test_cada_tema_pinta_el_contenido_sobre_su_fondo_original(tmp_path, name):
    content, side, bar = T.CANONICAL_LAYERS[name]

    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot)
            app.theme = name
            await settle(app, pilot)
            v = app.theme_variables
            got = (v["surface"], v["background"], v["panel"])
            assert tuple(c.lower() for c in got) == (content, side, bar)
            assert ed.background_colors[1].hex.lower() == content
            assert app.query_one("#tree").background_colors[1].hex.lower() == side

    run(go())


def test_un_tema_sin_capas_publicadas_baja_un_escalon_y_ansi_no_cambia():
    nord = BUILTIN_THEMES["nord"]
    flat = T.canonical_theme(nord)
    assert flat.surface.lower() == nord.background.lower()
    assert flat.panel == nord.surface
    base, side = Color.parse(flat.surface), Color.parse(flat.background)
    assert T.luminance(side) < T.luminance(base)
    ansi = BUILTIN_THEMES["ansi-dark"]
    assert T.canonical_theme(ansi) is ansi


@pytest.mark.parametrize("name", sorted(T.SYNTAX_PALETTES))
def test_la_sintaxis_usa_los_colores_publicados_del_tema_con_contraste(name):
    theme = T.canonical_theme(BUILTIN_THEMES[name])
    pal = T.palette_of(theme)
    colors = T.syntax_colors(theme, pal)
    for role in ("keyword", "string", "number"):
        official = Color.parse(T.SYNTAX_PALETTES[name][role])
        assert colors[role] == T.ensure_contrast(
            official, (pal.surface, T.statement_bg(pal), T.cursor_line_bg(pal))
        )
    assert all(T.contrast(c, pal.surface) >= T.MIN_CONTRAST for c in colors.values())


def test_los_numeros_sql_no_se_pintan_como_texto(tmp_path):
    sql = "SELECT 500000001, 1.5, 'abc 12', '123', -7 FROM t WHERE a = 200002"

    async def go():
        app = make_app(tmp_path, FakeFactory())
        async with app.run_test(size=SIZE) as pilot:
            ed = await open_conn(app, pilot)
            ed.text = sql
            await settle(app, pilot)
            found = {
                (name, sql[start:end])
                for start, end, name in ed._highlights[0]
                if name in ("number", "float", "string")
            }
            assert found == {
                ("number", "500000001"),
                ("float", "1.5"),
                ("number", "-7"),
                ("number", "200002"),
                ("string", "'abc 12'"),
                ("string", "'123'"),
            }

    run(go())
