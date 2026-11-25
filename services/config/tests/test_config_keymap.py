# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Pruebas de puerta de keymap.toml: normalización, validaciones y línea exacta de cada error.
import pytest
from tdb_config import ConfigError, keymap_path, load_keymap, loads_keymap
from tdb_contracts import SCHEMA_VERSION

ACTIONS = ("execute", "execute_all", "cancel_run", "new_tab", "quit", "help")


def err(text: str) -> ConfigError:
    with pytest.raises(ConfigError) as info:
        loads_keymap(text, ACTIONS)
    return info.value


def test_path(tmp_path):
    assert keymap_path(tmp_path) == tmp_path / "keymap.toml"


def test_missing_file_is_empty(tmp_path):
    assert load_keymap(keymap_path(tmp_path), ACTIONS) == {}


def test_empty_text_and_empty_table():
    assert loads_keymap("", ACTIONS) == {}
    assert loads_keymap("[keys]\n", ACTIONS) == {}


def test_load_from_disk(tmp_path):
    path = keymap_path(tmp_path)
    path.write_text('[keys]\nexecute = ["ctrl+enter", "f5"]\n', encoding="utf-8")
    assert load_keymap(path, ACTIONS) == {"execute": ("ctrl+enter", "f5")}


def test_list_string_and_normalization():
    text = '[keys]\nexecute = [" Ctrl+Enter ", "F5"]\nquit = "CTRL+Q"\nhelp = ["f1"]\n'
    assert loads_keymap(text, ACTIONS) == {
        "execute": ("ctrl+enter", "f5"),
        "quit": ("ctrl+q",),
        "help": ("f1",),
    }


def test_valid_actions_any_collection():
    assert loads_keymap('[keys]\na = "f1"\n', {"a"}) == {"a": ("f1",)}
    assert loads_keymap('[keys]\na = "f1"\n', frozenset({"a"})) == {"a": ("f1",)}


@pytest.mark.parametrize("version", [3, SCHEMA_VERSION])
def test_version_present_and_current(version):
    text = f"schema_version = {version}\n[keys]\nquit = 'f4'\n"
    assert loads_keymap(text, ACTIONS) == {"quit": ("f4",)}


def test_version_mayor_a_la_vigente_falla():
    e = err(f"schema_version = {SCHEMA_VERSION + 1}\n[keys]\n")
    assert (e.line, e.path) == (1, "schema_version")


def test_future_version():
    e = err("schema_version = 99\n[keys]\n")
    assert (e.line, e.path, e.file) == (1, "schema_version", "keymap.toml")
    assert "más nueva" in e.message


@pytest.mark.parametrize("value", ['"3"', "0", "true", "1.5"])
def test_bad_version(value):
    e = err(f"\nschema_version = {value}\n")
    assert (e.line, e.path) == (2, "schema_version")


def test_unknown_action_lists_valid_ones():
    e = err('[keys]\nexecute = "f5"\nexecte = "f6"\n')
    assert (e.line, e.path) == (3, "keys.execte")
    assert "acción desconocida" in e.message
    for action in ACTIONS:
        assert action in e.message


def test_empty_list():
    e = err("[keys]\nexecute = []\n")
    assert (e.line, e.path) == (2, "keys.execute")
    assert "vacía" in e.message


@pytest.mark.parametrize("raw", ['""', '"   "'])
def test_empty_key(raw):
    e = err(f"[keys]\nexecute = [{raw}]\n")
    assert (e.line, e.path) == (2, "keys.execute")
    assert "tecla vacía" in e.message


@pytest.mark.parametrize(
    "raw",
    [
        '"ctrl+"',
        '"+"',
        '"+ctrl"',
        '"ctrl++enter"',
        '"ctrl + enter"',
        '"ctrl enter"',
        '"ctrl+ñ"',
        '"ctrl-enter"',
        '"ctrl+enter+"',
        '"a b"',
    ],
)
def test_invalid_syntax(raw):
    e = err(f"[keys]\nexecute = [{raw}]\n")
    assert (e.line, e.path) == (2, "keys.execute")
    assert "sintaxis inválida" in e.message


def test_inner_newline_is_syntax_error_not_trimmed_inside():
    e = err('[keys]\nexecute = ["ctrl+\\nenter"]\n')
    assert e.line == 2


@pytest.mark.parametrize("raw", ["1", "true", "[1]", '[["f1"]]', "{ a = 1 }", "[true]"])
def test_not_text_or_list(raw):
    e = err(f"[keys]\nexecute = {raw}\n")
    assert (e.line, e.path) == (2, "keys.execute")


def test_repeated_key_in_action_after_normalization():
    e = err('[keys]\nquit = ["ctrl+q"]\nexecute = ["f5", "F5"]\n')
    assert (e.line, e.path) == (3, "keys.execute")
    assert "repetida" in e.message


def test_conflict_between_actions_reports_both_and_second_line():
    e = err('[keys]\nexecute = ["f5"]\nquit = ["ctrl+q"]\nhelp = ["F5"]\n')
    assert (e.line, e.path) == (4, "keys.help")
    assert "'execute'" in e.message
    assert "'help'" in e.message
    assert "f5" in e.message


def test_conflict_with_multiline_lists():
    text = (
        '[keys]\nexecute = [\n  "ctrl+enter",\n  "f5",\n]\n\nexecute_all = [\n  "f6",\n  "F5",\n]\n'
    )
    e = err(text)
    assert (e.line, e.path) == (7, "keys.execute_all")


def test_line_of_error_in_later_multiline_action():
    text = '[keys]\nexecute = [\n  "f5",\n]\nquit = [\n  "ctrl+q",\n  "bad key",\n]\n'
    e = err(text)
    assert (e.line, e.path) == (5, "keys.quit")


def test_unknown_root_key():
    e = err('[keys]\nquit = "f4"\n\n[otro]\nx = 1\n')
    assert (e.line, e.path) == (4, "otro")
    assert e.message == "campo desconocido"


def test_unknown_root_scalar():
    e = err("foo = 1\n[keys]\n")
    assert (e.line, e.path) == (1, "foo")


@pytest.mark.parametrize("raw", ['keys = "f1"', "keys = [1]", "keys = 3"])
def test_keys_not_table(raw):
    e = err(f"# c\n{raw}\n")
    assert (e.line, e.path) == (2, "keys")
    assert "tabla" in e.message


def test_nested_table_under_keys_is_not_list():
    e = err("[keys.execute]\nx = 1\n")
    assert (e.line, e.path) == (1, "keys.execute")


def test_inline_keys_table_points_to_line_of_keys():
    e = err("keys = { execute = [] }\n")
    assert e.line == 1


def test_invalid_toml_has_line_and_file():
    e = err('[keys]\nexecute = ["f5"\n')
    assert e.file == "keymap.toml"
    assert e.line is not None
    assert e.path == ""


def test_load_error_carries_file_name(tmp_path):
    path = tmp_path / "keymap.toml"
    path.write_text("[keys]\nzzz = 'f1'\n", encoding="utf-8")
    with pytest.raises(ConfigError) as info:
        load_keymap(path, ACTIONS)
    assert str(info.value).startswith("keymap.toml:2: keys.zzz: acción desconocida")


def test_not_utf8(tmp_path):
    path = tmp_path / "keymap.toml"
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(ConfigError):
        load_keymap(path, ACTIONS)


def test_same_key_two_actions_no_conflict_when_distinct():
    text = '[keys]\nexecute = ["ctrl+enter", "f5"]\nexecute_all = ["f6"]\n'
    assert loads_keymap(text, ACTIONS) == {"execute": ("ctrl+enter", "f5"), "execute_all": ("f6",)}


def test_dotted_keys_form():
    e = err("keys.execute = []\n")
    assert (e.line, e.path) == (1, "keys.execute")
