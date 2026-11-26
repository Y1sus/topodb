# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de config: corpus TOML (v1 a v5 y policies), ida y vuelta y mutaciones con línea y ruta.
from __future__ import annotations

import json
import multiprocessing as mp
import random
import re
import stat
import sys
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parent.parent.parent / "contracts" / "src"))

from tdb_config import (  # noqa: E402
    Config,
    ConfigError,
    add_connection,
    config_lock,
    dumps,
    dumps_policies,
    folder_tree,
    load_dir,
    loads,
    loads_keymap,
    loads_policies,
    save,
    update,
    update_policies,
)
from tdb_contracts import (  # noqa: E402
    RULE_KEYS,
    SCHEMA_VERSION,
    Action,
    Connection,
    Environment,
    Policy,
)

THRESHOLD = 1.0
SEED = 20260101
N_ROUNDTRIP = 100
N_MUTATIONS = 60
N_POLICY_ROUNDTRIP = 60
N_POLICY_MUTATIONS = 30
N_KEYMAP_ROUNDTRIP = 100
N_KEYMAP_MUTATIONS = 30
N_LOCK_STRESS = 12
KEYMAP_ACTIONS = (
    "execute", "execute_all", "cancel_run", "new_tab", "close_tab", "toggle_sidebar",
    "reconnect", "next_page", "export_csv", "export_json", "help", "quit",
    "copy_cell", "copy_row", "sort_column",
)  # fmt: skip
KEY_POOL = (
    "ctrl+enter", "f5", "ctrl+e", "super+enter", "f6", "escape", "ctrl+n", "ctrl+w", "ctrl+b",
    "ctrl+r", "f8", "f2", "f3", "f1", "ctrl+q", "c", "o", "shift+tab", "ctrl+shift+p", "alt+1",
    "pageup", "ctrl+alt+delete", "f12", "x_y",
)  # fmt: skip

SQL_ENGINES = ("mysql", "mariadb", "postgresql")
ENGINES = (*SQL_ENGINES, "mongodb")
FOLDERS = ("", "Local", "Develop", "Production", "Production/Clientes", "Production/Clientes/Sur")
NAME_CHARS = "abcXYZ 01áéñü\"\\'#=[]{}.,\t-"
HEADER_RE = re.compile(r"^\[\[?([A-Za-z0-9_.]+)\]\]?$")


def _meta(text: str, key: str) -> str | None:
    m = re.search(rf"^# {key}: ?(.*)$", text, re.M)
    return m.group(1).strip() if m else None


def _name(rng: random.Random) -> str:
    return "".join(rng.choice(NAME_CHARS) for _ in range(rng.randint(1, 14))).strip() or "x"


def _gen_tls(rng: random.Random) -> dict[str, Any]:
    mode = rng.choice(("disabled", "required", "verify_ca", "verify_full"))
    tls: dict[str, Any] = {"mode": mode}
    if mode.startswith("verify"):
        tls["ca_file"] = rng.choice(("/etc/ssl/ca.pem", "~/certs/mi ca.pem", "relativo/ca.pem"))
    if mode != "disabled" and rng.random() < 0.5:
        tls["client_cert_file"] = "~/certs/client.pem"
        tls["client_key_file"] = "~/certs/client.key"
    return tls


def gen_config(rng: random.Random) -> Config:
    envs = tuple(
        Environment.from_dict(
            {
                "name": f"env{i}",
                "color": rng.choice(("green", "red", f"#{rng.randrange(1 << 24):06x}")),
                "policy": rng.choice(("relaxed", "strict", "confirm")),
            }
        )
        for i in range(rng.randint(1, 3))
    )
    conns = []
    for i in range(rng.randint(2, 6)):
        kind = rng.choice(("none", "ssh", "proxy"))
        tunnel: dict[str, Any] = {"kind": kind}
        if kind == "ssh":
            ssh: dict[str, Any] = {"host": f"bastion{i}.example.com", "port": rng.randint(1, 65535)}
            if rng.random() < 0.5:
                ssh["user"] = rng.choice(("deploy", "root", "ops"))
            if rng.random() < 0.3:
                ssh["jump"] = "jump1,jump2:2200"
            if rng.random() < 0.3:
                ssh["identity_file"] = "~/.ssh/id_ed25519"
            tunnel["ssh"] = ssh
        elif kind == "proxy":
            tunnel["proxy"] = {"host": "127.0.0.1", "port": rng.randint(1, 65535)}
            if rng.random() < 0.5:
                tunnel["proxy"].update(user="socks_user", secret_ref=f"tdb/c{i}-proxy")
        data: dict[str, Any] = {
            "id": f"c{i}-{rng.randrange(1000)}",
            "name": _name(rng),
            "folder": rng.choice(FOLDERS),
            "engine": rng.choice(ENGINES),
            "host": rng.choice(("localhost", "10.0.0.5", "db.example.com")),
            "port": rng.randint(1, 65535),
            "user": rng.choice(("root", "app", "dev")),
            "environment": rng.choice(envs).name,
            "tunnel": tunnel,
        }
        if rng.random() < 0.6:
            data["database"] = rng.choice(("app", "tdb_test", "Ventas 2024", "ñandú"))
        if rng.random() < 0.6:
            data["secret_ref"] = f"tdb/{data['id']}"
        if data["engine"] == "mongodb" and rng.random() < 0.5:
            data["auth_source"] = rng.choice(("admin", "$external", "auth.db"))
        if rng.random() < 0.5:
            data["tls"] = _gen_tls(rng)
        conns.append(Connection.from_dict(data))
    return Config(envs, tuple(conns))


def _roundtrip(cfg: Config) -> bool:
    text = dumps(cfg)
    again = loads(text)
    return again == cfg and dumps(again) == text and _tree_ok(cfg)


def _writes_current(cfg: Config) -> bool:
    """Todo archivo válido (legacy incluido) se reescribe en la versión vigente, sin estampas."""
    text = dumps(cfg)
    return (
        text.startswith(f"schema_version = {SCHEMA_VERSION}\n")
        and text.count("schema_version") == 1
    )


def _tree_ok(cfg: Config) -> bool:
    def count(node: Any) -> int:
        return len(node.connections) + sum(count(f) for f in node.folders)

    return count(folder_tree(cfg.connections)) == len(cfg.connections)


def _sections(lines: list[str]) -> list[tuple[str, int]]:
    """Por línea: (ruta de sección esperada, índice de la tabla [[connections]] vigente)."""
    out, section, conn = [], "", -1
    for line in lines:
        if m := HEADER_RE.match(line):
            section = m.group(1)
            if line.startswith("[[") and section == "connections":
                conn += 1
        out.append((section, conn))
    return out


def _path_of(section: str, conn: int, key: str, envs_seen: list[int]) -> str:
    if section == "environments":
        return f"environments[{envs_seen[0]}].{key}"
    rest = section.split(".")[1:]
    return ".".join([f"connections[{conn}]", *rest, key])


def _mutate(rng: random.Random, kind: str, cfg: Config) -> tuple[str, int, str] | None:
    """Devuelve (texto mutado, línea esperada, ruta esperada) o None si no aplica."""
    lines = dumps(cfg).split("\n")
    secs = _sections(lines)
    env_idx = []
    n = -1
    for line in lines:
        if line == "[[environments]]":
            n += 1
        env_idx.append(n)
    keyed = [i for i, ln in enumerate(lines) if re.match(r"^[a-z_]+ = ", ln)]

    def pick(key: str, section_prefix: str = "") -> int | None:
        hits = [
            i
            for i in keyed
            if lines[i].startswith(f"{key} = ") and secs[i][0].startswith(section_prefix)
        ]
        return rng.choice(hits) if hits else None

    def path(i: int) -> str:
        return _path_of(secs[i][0], secs[i][1], lines[i].split(" = ")[0], [env_idx[i]])

    if kind == "port":
        i = pick("port")
        if i is None:
            return None
        lines[i] = f"{lines[i].split(' = ')[0]} = {rng.choice(['0', '65536', '-3', '"x"', 'true'])}"
        return "\n".join(lines), i + 1, path(i)
    if kind == "engine":
        i = pick("engine")
        lines[i] = 'engine = "oracle"'
        return "\n".join(lines), i + 1, path(i)
    if kind == "slug":
        i = pick("id")
        lines[i] = 'id = "NOT valid"'
        return "\n".join(lines), i + 1, path(i)
    if kind == "environment":
        i = pick("environment")
        lines[i] = 'environment = "ghost"'
        return "\n".join(lines), i + 1, path(i)
    if kind == "dup_id":
        ids = [i for i in keyed if lines[i].startswith("id = ")]
        k = rng.randrange(1, len(ids))
        lines[ids[k]] = lines[ids[k - 1]]
        return "\n".join(lines), ids[k] + 1, path(ids[k])
    if kind == "database":
        i = pick("database")
        if i is None:
            return None
        lines[i] = f"database = {rng.choice(['""', '5', 'true', '[]'])}"
        return "\n".join(lines), i + 1, path(i)
    if kind in ("password", "unknown", "entry_version"):
        heads = [i for i, ln in enumerate(lines) if ln.startswith("[[connections")]
        if kind != "entry_version":
            heads += [i for i, ln in enumerate(lines) if ln.startswith("[connections.")]
        h = rng.choice(heads)
        key = (
            "schema_version"
            if kind == "entry_version"
            else "password"
            if kind == "password"
            else "typo"
        )
        value = "1" if kind == "entry_version" else '"x"'
        lines.insert(h + 1, f"{key} = {value}")
        secs = _sections(lines)
        return "\n".join(lines), h + 2, _path_of(secs[h + 1][0], secs[h + 1][1], key, [0])
    if kind == "syntax":
        i = pick("host")
        if i is None:
            i = pick("name")
        lines[i] = f'{lines[i].split(" = ")[0]} = "sin cerrar'
        return "\n".join(lines), i + 1, ""
    if kind == "dup_env":
        names = [
            i for i in keyed if lines[i].startswith("name = ") and secs[i][0] == "environments"
        ]
        if len(names) < 2:
            return None
        k = rng.randrange(1, len(names))
        lines[names[k]] = lines[names[k - 1]]
        return "\n".join(lines), names[k] + 1, path(names[k])
    if kind in ("tls_mode", "tls_ca", "proxy_secret"):
        key, section, bad = {
            "tls_mode": ("mode", "connections.tls", 'mode = "ssl"'),
            "tls_ca": ("ca_file", "connections.tls", 'ca_file = "-oProxyCommand=x"'),
            "proxy_secret": ("secret_ref", "connections.tunnel.proxy", 'secret_ref = "nope"'),
        }[kind]
        i = pick(key, section)
        if i is None:
            return None
        lines[i] = bad
        return "\n".join(lines), i + 1, path(i)
    if kind == "auth_source":
        plain = [i for i in keyed if lines[i] in (f'engine = "{e}"' for e in SQL_ENGINES)]
        if not plain:
            return None
        i = rng.choice(plain)
        lines.insert(i + 1, 'auth_source = "admin"')
        secs = _sections(lines)
        return "\n".join(lines), i + 2, _path_of(secs[i + 1][0], secs[i + 1][1], "auth_source", [0])
    if kind == "version":
        lines[0] = f"schema_version = {SCHEMA_VERSION + 1}"
        return "\n".join(lines), 1, "schema_version"
    return None


MUTATIONS = (
    "port",
    "engine",
    "slug",
    "environment",
    "dup_id",
    "password",
    "unknown",
    "syntax",
    "dup_env",
    "version",
    "database",
    "entry_version",
    "tls_mode",
    "tls_ca",
    "proxy_secret",
    "auth_source",
)


def _rejects(text: str, line: int, path: str) -> bool:
    try:
        loads(text)
    except ConfigError as exc:
        return exc.line == line and exc.path == path
    return False


def gen_policies(rng: random.Random) -> dict[str, Policy]:
    out: dict[str, Policy] = {}
    for i in range(rng.randint(0, 5)):
        name = f"p{i}-{rng.randrange(100)}"
        data: dict[str, Any] = {"name": name}
        if rng.random() < 0.6:
            data["read_only"] = rng.random() < 0.5
        for key in RULE_KEYS:
            if rng.random() < 0.5:
                data[key] = rng.choice(list(Action)).value
        out[name] = Policy.from_dict(data)
    return out


def _policy_roundtrip(pols: dict[str, Policy]) -> bool:
    text = dumps_policies(pols)
    again = loads_policies(text)
    return again == pols and list(again) == list(pols) and dumps_policies(again) == text


def _policy_mutate(
    rng: random.Random, kind: str, pols: dict[str, Policy]
) -> tuple[str, int, str] | None:
    """Devuelve (texto mutado, línea esperada, ruta esperada) para policies.toml."""
    lines = dumps_policies(pols).split("\n")
    heads = [i for i, ln in enumerate(lines) if ln.startswith("[policies.")]
    if kind == "version":
        lines[0] = f"schema_version = {SCHEMA_VERSION + 1}"
        return "\n".join(lines), 1, "schema_version"
    if not heads:
        return None
    h = rng.choice(heads)
    name = lines[h][len("[policies.") : -1]
    if kind in ("rule_typo", "action_unknown", "unknown_key"):
        key = {
            "rule_typo": rng.choice(RULE_KEYS) + "x",
            "unknown_key": "typo",
            "action_unknown": rng.choice(RULE_KEYS),
        }[kind]
        value = '"nuke"' if kind == "action_unknown" else '"block"'
        end = next((j for j in range(h + 1, len(lines)) if lines[j].startswith("[")), len(lines))
        existing = [j for j in range(h + 1, end) if lines[j].startswith(f"{key} = ")]
        if existing:
            lines[existing[0]] = f"{key} = {value}"
            return "\n".join(lines), existing[0] + 1, f"policies.{name}.{key}"
        lines.insert(h + 1, f"{key} = {value}")
        return "\n".join(lines), h + 2, f"policies.{name}.{key}"
    if kind == "name":
        lines[h] = f'[policies."Mal {name}"]'
        return "\n".join(lines), h + 1, f"policies.Mal {name}"
    if kind == "read_only":
        lines[h + 1] = 'read_only = "si"'
        return "\n".join(lines), h + 2, f"policies.{name}.read_only"
    if kind == "dangling":
        return None
    return None


POLICY_MUTATIONS = ("rule_typo", "action_unknown", "unknown_key", "version", "name", "read_only")


def _policy_rejects(text: str, line: int, path: str) -> bool:
    try:
        loads_policies(text)
    except ConfigError as exc:
        return exc.line == line and exc.path == path
    return False


def _dangling(rng: random.Random) -> bool:
    """Un ambiente que nombra una política ausente falla con la línea de su clave policy."""
    import tempfile

    cfg = gen_config(rng)
    pols = {e.policy: Policy(name=e.policy) for e in cfg.environments}
    victim = rng.choice(sorted(pols))
    del pols[victim]
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        text = dumps(cfg)
        (d / "connections.toml").write_text(text, encoding="utf-8")
        (d / "policies.toml").write_text(dumps_policies(pols), encoding="utf-8")
        idx = next(i for i, e in enumerate(cfg.environments) if e.policy == victim)
        lines = text.split("\n")
        # dumps emite un ambiente por línea dentro de `environments = [`.
        want = (
            next(i for i, ln in enumerate(lines, 1) if ln.startswith("environments = [")) + 1 + idx
        )
        try:
            load_dir(d)
        except ConfigError as exc:
            return (exc.file, exc.line, exc.path) == (
                "connections.toml",
                want,
                f"environments[{idx}].policy",
            )
    return False


def _refs_case(directory: Path) -> bool:
    text = (directory / "connections.toml").read_text(encoding="utf-8")
    line, path = _meta(text, "expect_line"), _meta(text, "expect_path")
    if line is None or path is None:
        return False
    try:
        load_dir(directory)
    except ConfigError as exc:
        return exc.file == "connections.toml" and exc.line == int(line) and exc.path == path
    return False


def _noise(rng: random.Random, key: str) -> str:
    out = key.upper() if rng.random() < 0.3 else key
    return f"{' ' * rng.randint(0, 2)}{out}{' ' * rng.randint(0, 2)}"


def gen_keymap(rng: random.Random) -> tuple[str, dict[str, tuple[str, ...]], dict[str, int]]:
    """Texto keymap.toml aleatorio válido, tabla esperada y línea (base 1) de cada acción."""
    actions = rng.sample(KEYMAP_ACTIONS, rng.randint(0, 8))
    pool = rng.sample(KEY_POOL, len(KEY_POOL))
    lines = ["# atajos"] if rng.random() < 0.5 else []
    if rng.random() < 0.5:
        lines.append(f"schema_version = {rng.randint(1, SCHEMA_VERSION)}")
    lines.append("[keys]")
    expected: dict[str, tuple[str, ...]] = {}
    where: dict[str, int] = {}
    for action in actions:
        keys = [pool.pop() for _ in range(rng.randint(1, 3))]
        expected[action] = tuple(keys)
        where[action] = len(lines) + 1
        shown = [_noise(rng, k) for k in keys]
        style = rng.choice(("inline", "multi", "str" if len(keys) == 1 else "inline"))
        if style == "str":
            lines.append(f'{action} = "{shown[0]}"')
        elif style == "inline":
            lines.append(f"{action} = [{', '.join(f'"{k}"' for k in shown)}]")
        else:
            lines.append(f"{action} = [")
            lines.extend(f'  "{k}",' for k in shown)
            lines.append("]")
        if rng.random() < 0.3:
            lines.append("")
    return "\n".join(lines) + "\n", expected, where


def _keymap_roundtrip(rng: random.Random) -> bool:
    text, expected, _ = gen_keymap(rng)
    try:
        return loads_keymap(text, KEYMAP_ACTIONS) == expected
    except ConfigError:
        return False


KEYMAP_MUTATIONS = (
    "unknown_action", "empty_list", "empty_key", "bad_syntax", "repeated", "conflict",
    "future_version", "root_key", "keys_not_table", "bad_value",
)  # fmt: skip
BAD_KEYS = ("ctrl+", "+f5", "ctrl++f5", "ctrl + f5", "ctrl-f5", "f 5", "")


def _keymap_mutate(rng: random.Random, kind: str) -> tuple[str, int, str]:
    """Keymap válido con un defecto; devuelve (texto, línea esperada, ruta esperada)."""
    text, expected, where = gen_keymap(rng)
    lines = text.split("\n")
    used = {k for keys in expected.values() for k in keys}
    free = [a for a in KEYMAP_ACTIONS if a not in expected]
    if kind == "future_version":
        body = [ln for ln in lines if not ln.startswith("schema_version")]
        head = f"schema_version = {SCHEMA_VERSION + rng.randint(1, 5)}"
        return "\n".join([head, *body]), 1, "schema_version"
    if kind == "root_key":
        lines.append(f"[{rng.choice(('otro', 'atajos', 'keymap'))}]")
        name = lines[-1][1:-1]
        lines.append("x = 1")
        return "\n".join(lines), len(lines) - 1, name
    if kind == "keys_not_table":
        return 'keys = "f1"\n', 1, "keys"
    append_line = len(lines)  # la línea vacía final se desplaza: se agrega antes
    if lines and lines[-1] == "":
        lines.pop()
        append_line = len(lines)
    new_line = append_line + 1
    if kind == "unknown_action":
        name = rng.choice(KEYMAP_ACTIONS) + rng.choice(("x", "s", "_"))
        lines.append(f'{name} = "f9"')
        return "\n".join(lines), new_line, f"keys.{name}"
    if not free:
        return _keymap_mutate(rng, kind)
    action = rng.choice(free)
    fresh = [k for k in KEY_POOL if k not in used]
    if kind == "empty_list":
        lines.append(f"{action} = []")
    elif kind == "empty_key":
        lines.append(f'{action} = ["{rng.choice(fresh)}", ""]')
    elif kind == "bad_syntax":
        lines.append(f'{action} = ["{rng.choice(BAD_KEYS[:-1])}"]')
    elif kind == "repeated":
        k = rng.choice(fresh)
        lines.append(f'{action} = ["{k}", "{k.upper()}"]')
    elif kind == "conflict" and used:
        lines.append(f'{action} = "{rng.choice(sorted(used)).upper()}"')
    elif kind == "bad_value":
        lines.append(f"{action} = {rng.choice(('5', 'true', '[1]', '{ a = 1 }'))}")
    else:
        return _keymap_mutate(rng, kind)
    return "\n".join(lines), new_line, f"keys.{action}"


def _keymap_rejects(text: str, line: int | None, path: str, word: str | None = None) -> bool:
    try:
        loads_keymap(text, KEYMAP_ACTIONS)
    except ConfigError as exc:
        return exc.line == line and exc.path == path and (word is None or word in exc.message)
    return False


def _lock_worker(directory: str, tag: str, ops: list[str]) -> None:
    """Aplica `ops` ('c' conexión, 'p' política) con leer-modificar-escribir bajo lock."""
    d = Path(directory)
    for n, op in enumerate(ops):
        name = f"{tag}-{n}"
        if op == "c":
            conn = Connection.from_dict(
                {
                    "id": name,
                    "name": name,
                    "engine": "mysql",
                    "host": "localhost",
                    "port": 3306,
                    "user": "u",
                    "environment": "dev",
                    "tunnel": {"kind": "none"},
                }
            )
            update(d / "connections.toml", lambda c, conn=conn: add_connection(c, conn))
        else:
            update_policies(d / "policies.toml", lambda ps, name=name: {**ps, name: Policy(name)})


def _lock_stress(rng: random.Random) -> bool:
    """Hilos y procesos mezclados escriben a la vez: ninguna operación se pierde ni se corrompe."""
    ctx = mp.get_context("fork")
    n_threads, n_procs = rng.randint(2, 4), rng.randint(1, 3)
    plans = {
        f"{kind}{i}": [rng.choice("cp") for _ in range(rng.randint(3, 7))]
        for kind, count in (("t", n_threads), ("p", n_procs))
        for i in range(count)
    }
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "cfg"
        save(
            d / "connections.toml",
            Config((Environment.from_dict({"name": "dev", "color": "green", "policy": "p"}),), ()),
        )
        workers: list[Any] = []
        for tag, ops in plans.items():
            args = (str(d), tag, ops)
            factory = threading.Thread if tag[0] == "t" else ctx.Process
            workers.append(factory(target=_lock_worker, args=args))
        for w in workers:
            w.start()
        for w in workers:
            w.join(30)
        if any(isinstance(w, mp.process.BaseProcess) and w.exitcode != 0 for w in workers):
            return False
        want_c = {f"{t}-{n}" for t, ops in plans.items() for n, o in enumerate(ops) if o == "c"}
        want_p = {f"{t}-{n}" for t, ops in plans.items() for n, o in enumerate(ops) if o == "p"}
        got_c = {
            c.id for c in loads((d / "connections.toml").read_text(encoding="utf-8")).connections
        }
        pol = d / "policies.toml"
        got_p = set(loads_policies(pol.read_text(encoding="utf-8"))) if pol.exists() else set()
        modes = {stat.S_IMODE(p.stat().st_mode) for p in d.iterdir()}
        leftovers = [p for p in d.iterdir() if p.name.endswith(".tmp")]
        return got_c == want_c and got_p == want_p and modes == {0o600} and not leftovers


def _lock_timeout_and_release() -> bool:
    """Un segundo contexto no obtiene el lock (error legible) y tras salir con excepción sí."""
    with tempfile.TemporaryDirectory() as tmp:
        ok = True
        with config_lock(tmp):
            seen: list[str] = []

            def other() -> None:
                try:
                    with config_lock(tmp, timeout=0.05):
                        seen.append("entro")
                except ConfigError as exc:
                    seen.append(str(exc))

            t = threading.Thread(target=other)
            t.start()
            t.join(5)
            ok = ok and len(seen) == 1 and "otra instancia" in seen[0]
        try:
            with config_lock(tmp):
                raise RuntimeError("x")
        except RuntimeError:
            pass
        with config_lock(tmp, timeout=0.2):
            return ok


def _editing_case() -> bool:
    """.bak una sola vez, ConfigChanged sin escribir y plantillas que pasan load_dir."""
    from tdb_config import (  # noqa: PLC0415
        ConfigChanged,
        apply_policy_template,
        fingerprint,
        policy_templates,
        save_policies,
    )

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        f = d / "connections.toml"
        env = Environment("develop", "green", "strict")
        save(f, Config(environments=(env,)))
        save_policies(d / "policies.toml", apply_policy_template({}, "strict", "strict"))
        fp = fingerprint(f)
        original = f.read_bytes()
        update(f, lambda c: c, backup=True, expected=fp)
        update(f, lambda c: c, backup=True)
        bak_ok = (d / "connections.toml.bak").read_bytes() == original
        bak_ok = bak_ok and not (d / "connections.toml.bak.1").exists()
        f.write_text(f.read_text() + "\n# manual\n")
        before = f.read_bytes()
        try:
            update(f, lambda c: c, expected=fp)
            changed = False
        except ConfigChanged:
            changed = f.read_bytes() == before
        load_dir(d)
        return bak_ok and changed and set(policy_templates()) == {"open", "strict", "read_only"}


def run() -> dict[str, Any]:
    cases: list[tuple[str, bool]] = []

    for f in sorted((HERE / "valid").glob("*.toml")):
        try:
            cfg = loads(f.read_text(encoding="utf-8"))
            ok = _roundtrip(cfg) and _writes_current(cfg)
        except ConfigError:
            ok = False
        cases.append((f"valid/{f.name}", ok))

    for f in sorted((HERE / "invalid").glob("*.toml")):
        text = f.read_text(encoding="utf-8")
        line, path = _meta(text, "expect_line"), _meta(text, "expect_path")
        ok = line is not None and path is not None and _rejects(text, int(line), path)
        cases.append((f"invalid/{f.name}", ok))

    rng = random.Random(SEED)  # noqa: S311
    for i in range(N_ROUNDTRIP):
        try:
            ok = _roundtrip(gen_config(rng))
        except Exception:  # noqa: BLE001
            ok = False
        cases.append((f"roundtrip/{i}", ok))

    done = attempts = 0
    while done < N_MUTATIONS and attempts < N_MUTATIONS * 10:
        kind = MUTATIONS[attempts % len(MUTATIONS)]
        attempts += 1
        mutated = _mutate(rng, kind, gen_config(rng))
        if mutated is None:
            continue
        text, line, path = mutated
        cases.append((f"mutate/{done}:{kind}", _rejects(text, line, path)))
        done += 1
    if done < N_MUTATIONS:
        cases.append(("mutate/insuficientes", False))

    for f in sorted((HERE / "valid_policies").glob("*.toml")):
        try:
            pols = loads_policies(f.read_text(encoding="utf-8"))
            ok = _policy_roundtrip(pols)
        except ConfigError:
            ok = False
        cases.append((f"valid_policies/{f.name}", ok))

    for f in sorted((HERE / "invalid_policies").glob("*.toml")):
        text = f.read_text(encoding="utf-8")
        line, path = _meta(text, "expect_line"), _meta(text, "expect_path")
        ok = line is not None and path is not None and _policy_rejects(text, int(line), path)
        cases.append((f"invalid_policies/{f.name}", ok))

    for d in sorted(p for p in (HERE / "invalid_refs").iterdir() if p.is_dir()):
        cases.append((f"invalid_refs/{d.name}", _refs_case(d)))

    for i in range(N_POLICY_ROUNDTRIP):
        try:
            ok = _policy_roundtrip(gen_policies(rng))
        except Exception:  # noqa: BLE001
            ok = False
        cases.append((f"policy_roundtrip/{i}", ok))

    done = attempts = 0
    while done < N_POLICY_MUTATIONS and attempts < N_POLICY_MUTATIONS * 10:
        kind = POLICY_MUTATIONS[attempts % len(POLICY_MUTATIONS)]
        attempts += 1
        mutated = _policy_mutate(rng, kind, gen_policies(rng))
        if mutated is None:
            continue
        text, line, path = mutated
        cases.append((f"policy_mutate/{done}:{kind}", _policy_rejects(text, line, path)))
        done += 1
    if done < N_POLICY_MUTATIONS:
        cases.append(("policy_mutate/insuficientes", False))

    for i in range(10):
        cases.append((f"dangling/{i}", _dangling(rng)))

    for f in sorted((HERE / "valid_keymaps").glob("*.toml")):
        text = f.read_text(encoding="utf-8")
        want = json.loads(_meta(text, "expect") or "null")
        try:
            got = loads_keymap(text, KEYMAP_ACTIONS)
            ok = want is not None and got == {k: tuple(v) for k, v in want.items()}
        except ConfigError:
            ok = False
        cases.append((f"valid_keymaps/{f.name}", ok))

    for f in sorted((HERE / "invalid_keymaps").glob("*.toml")):
        text = f.read_text(encoding="utf-8")
        line, path = _meta(text, "expect_line"), _meta(text, "expect_path")
        ok = (
            line is not None
            and path is not None
            and _keymap_rejects(text, int(line), path, _meta(text, "expect_msg"))
        )
        cases.append((f"invalid_keymaps/{f.name}", ok))

    krng = random.Random(SEED + 1)  # noqa: S311
    for i in range(N_KEYMAP_ROUNDTRIP):
        cases.append((f"keymap_roundtrip/{i}", _keymap_roundtrip(krng)))
    for i in range(N_KEYMAP_MUTATIONS):
        kind = KEYMAP_MUTATIONS[i % len(KEYMAP_MUTATIONS)]
        word = {"repeated": "repetida", "conflict": "conflicto"}.get(kind)
        cases.append(
            (f"keymap_mutate/{i}:{kind}", _keymap_rejects(*_keymap_mutate(krng, kind), word))
        )

    lrng = random.Random(SEED + 2)  # noqa: S311
    for i in range(N_LOCK_STRESS):
        try:
            ok = _lock_stress(lrng)
        except Exception:  # noqa: BLE001
            ok = False
        cases.append((f"lock_stress/{i}", ok))
    cases.append(("lock_timeout_y_liberacion", _lock_timeout_and_release()))
    cases.append(("edicion_bak_y_cambio_externo", _editing_case()))

    passed = sum(ok for _, ok in cases)
    return {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "schema_version": SCHEMA_VERSION,
        "total": len(cases),
        "passed": passed,
        "rate": passed / len(cases) if cases else 0.0,
        "threshold": THRESHOLD,
        "failed": [name for name, ok in cases if not ok],
    }


def main() -> int:
    report = run()
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(report, ensure_ascii=False) + "\n")
    print(f"config evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name in report["failed"]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())
