# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Generador determinístico de proyectos DataGrip sintéticos (XML) con su oráculo de resultados.
from __future__ import annotations

import os
import random
from dataclasses import dataclass, field
from pathlib import Path

CANARY = "S3cr3t-CANARY-pw-9f2a"
HOSTS = ["localhost", "db.example.test", "10.0.0.5", "db-1.internal.example"]
SSH_HOSTS = ["bastion.example.test", "jump-1", "10.1.2.3"]
GROUPS = ["Local", "Develop", "Production", "Staging", "", "QA/Europa", "Producción ñ", "日本"]
HOSTILE_NAMES = [
    "Café Ñandú",
    "  espacios   internos  ",
    "../../etc/passwd",
    "<script>&\"'</script>",
    "emoji 🚀 prod",
    "日本語の名前",
    "a" * 100,
    "-" * 5 + "x",
    "UPPER_lower-123",
    "!!!",
    "tab\tname",
    "con.punto y (paréntesis)",
]
DEFECT_NAMES = ["", "   ", "linea1\nlinea2"]


@dataclass
class Cfg:
    id: str
    host: str
    port: str
    user: str
    auth: str
    key: str


@dataclass
class Item:
    name: str
    group: str
    driver: str
    url: str
    user: str
    ssh: str | None = None
    cfg_id: str = ""
    remark: bool = False
    ok: bool = True
    engine: str = "mysql"
    host: str = "localhost"
    port: int = 3306
    database: str | None = None
    uuid: str = ""
    cfg: Cfg | None = field(default=None, repr=False)


def esc(text: str) -> str:
    out = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    out = out.replace('"', "&quot;").replace("'", "&apos;")
    return out.replace("\n", "&#10;").replace("\t", "&#9;")


def expand_key(key: str, home: str) -> str:
    return (
        key.replace("$USER_HOME$", home).replace("~", home, 1)
        if key.startswith("~")
        else (key.replace("$USER_HOME$", home))
    )


def render(items: list[Item], cfgs: list[Cfg], *, canary: bool = True) -> tuple[str, str, str]:
    ds, loc = [], []
    for it in items:
        ds.append(
            f'<data-source source="LOCAL" name="{esc(it.name)}" group="{esc(it.group)}" '
            f'uuid="{it.uuid}"><driver-ref>{esc(it.driver)}</driver-ref>'
            f"<synchronize>true</synchronize><jdbc-driver>x.Driver</jdbc-driver>"
            f"<jdbc-url>{esc(it.url)}</jdbc-url><working-dir>$ProjectFileDir$</working-dir>"
            + ("<remarks>nota de prueba</remarks>" if it.remark else "")
            + (
                f'<jdbc-additional-properties><property name="password" value="{CANARY}"/>'
                "</jdbc-additional-properties>"
                if canary
                else ""
            )
            + "</data-source>"
        )
        ssh = ""
        if it.ssh == "noid":
            ssh = "<ssh-properties><enabled>true</enabled></ssh-properties>"
        elif it.ssh:
            ssh = (
                f"<ssh-properties><enabled>true</enabled><ssh-config-id>{it.cfg_id}"
                "</ssh-config-id></ssh-properties>"
            )
        loc.append(
            f'<data-source name="{esc(it.name)}" uuid="{it.uuid}">'
            f'<database-info product="x"/><user-name>{esc(it.user)}</user-name>'
            "<secret-storage>master_key</secret-storage>"
            + (f"<password>{CANARY}</password>" if canary else "")
            + ssh
            + "</data-source>"
        )
    head = '<?xml version="1.0" encoding="UTF-8"?>\n<project version="4">'
    ds_xml = (
        f'{head}<component name="DataSourceManagerImpl" format="xml">'
        f"{''.join(ds)}</component></project>"
    )
    loc_xml = f'{head}<component name="dataSourceStorageLocal">{"".join(loc)}</component></project>'
    cf = "".join(
        f'<sshConfig id="{c.id}" host="{esc(c.host)}" port="{c.port}" username="{esc(c.user)}" '
        + (f'authType="{c.auth}" ' if c.auth else "")
        + f'keyPath="{esc(c.key)}" useOpenSSHConfig="true" customName="c"'
        + (f' password="{CANARY}"' if canary else "")
        + " />"
        for c in cfgs
    )
    ssh_xml = (
        f'<application><component name="SshConfigs"><configs>{cf}'
        "</configs></component></application>"
    )
    return ds_xml, loc_xml, ssh_xml


def write_project(
    base: Path, items: list[Item], cfgs: list[Cfg], *, local_name: str = "dataSources.local.xml"
) -> tuple[Path, Path]:
    idea = base / ".idea"
    idea.mkdir(parents=True, exist_ok=True)
    ds, loc, ssh = render(items, cfgs)
    (idea / "dataSources.xml").write_text(ds, encoding="utf-8")
    (idea / local_name).write_text(loc, encoding="utf-8")
    ssh_path = base / "sshConfigs.xml"
    ssh_path.write_text(ssh, encoding="utf-8")
    return idea, ssh_path


def tunnel_expected(it: Item, home: str) -> dict | None:
    if not (it.ok and it.ssh == "ok" and it.cfg):
        return None
    c = it.cfg
    out: dict = {"host": c.host, "port": int(c.port) if c.port else 22}
    out["user"] = c.user or None
    key = expand_key(c.key, home) if (c.auth in ("KEY_PAIR", "") and c.key) else None
    out["identity_file"] = key
    return out


def _url(
    rng: random.Random, engine: str, host: str, port: int, defect: str
) -> tuple[str, int, str | None]:
    scheme = {"mysql": "mysql", "mariadb": "mariadb", "postgresql": "postgresql"}[engine]
    default = 5432 if engine == "postgresql" else 3306
    db = (
        rng.choice([None, None, "app", "postgres"])
        if engine != "postgresql"
        else rng.choice([None, "postgres", "app_db"])
    )
    if defect == "bad_url":
        return rng.choice(["", "garbage", f"jdbc:{scheme}://{host}:xx"]), port, db
    if defect == "bad_port":
        return f"jdbc:{scheme}://{host}:99999", port, db
    use_port = rng.random() < 0.8
    url = f"jdbc:{scheme}://{host}" + (f":{port}" if use_port else "")
    if db:
        url += f"/{db}"
    if rng.random() < 0.3:
        url += "?useSSL=false"
    return url, (port if use_port else default), db


def random_project(rng: random.Random, tag: int) -> tuple[list[Item], list[Cfg]]:
    cfgs: list[Cfg] = []
    for k in range(rng.randint(0, 4)):
        cfgs.append(
            Cfg(
                f"cfg-{tag}-{k}",
                rng.choice(SSH_HOSTS),
                rng.choice(["22", "2222", ""]),
                rng.choice(["deploy", "ubuntu", ""]),
                rng.choice(["KEY_PAIR", "OPEN_SSH", "", "PASSWORD"]),
                rng.choice(["$USER_HOME$/.ssh/id_x", "~/.ssh/k", "", "/abs/key"]),
            )
        )
    items: list[Item] = []
    for k in range(rng.randint(1, 12)):
        engine = rng.choice(["mysql", "mariadb", "postgresql"])
        driver = {
            "mysql": rng.choice(["mysql.8", "mysql"]),
            "mariadb": "mariadb",
            "postgresql": "postgresql",
        }[engine]
        defect = rng.choice([""] * 8 + ["bad_driver", "empty_user", "bad_url", "bad_port", "name"])
        name = rng.choice(HOSTILE_NAMES + [f"Conexion {rng.randint(1, 4)}"])
        if defect == "name":
            name = rng.choice(DEFECT_NAMES)
        if defect == "bad_driver":
            driver = rng.choice(["oracle", "sqlserver", "mongo"])
        host = rng.choice(HOSTS)
        port = rng.choice([3306, 3307, 5432, rng.randint(1, 65535)])
        url, eport, db = _url(rng, engine, host, port, defect)
        user = "" if defect == "empty_user" else rng.choice(["root", "app_user", "ñandú"])
        it = Item(
            name,
            rng.choice(GROUPS),
            driver,
            url,
            user,
            remark=rng.random() < 0.2,
            ok=defect == "",
            engine=engine,
            host=host,
            port=eport,
            database=db,
            uuid=f"uuid-{tag}-{k}",
        )
        mode = rng.choice([None, None, "ok", "ok", "missing", "noid"])
        if mode == "ok" and cfgs:
            cfg = rng.choice(cfgs)
            it.cfg_id, it.cfg = cfg.id, cfg
            it.ssh = "ok" if cfg.auth != "PASSWORD" else "password"
        elif mode == "missing":
            it.ssh, it.cfg_id = "missing", f"no-existe-{tag}-{k}"
        elif mode == "noid":
            it.ssh = "noid"
        items.append(it)
    return items, cfgs


def corpus_30() -> tuple[list[Item], list[Cfg]]:
    """30 conexiones: 25 mysql, 4 postgresql, 1 mariadb; grupos 17/7/6; 13 ssh sobre 8 configs."""
    cfgs = [
        Cfg(f"cfg-{i}", f"bastion-{i}.example.test", "22", "deploy", auth, "$USER_HOME$/.ssh/k")
        for i, auth in enumerate([""] * 5 + ["OPEN_SSH"] * 3)
    ]
    engines = ["mysql"] * 25 + ["postgresql"] * 4 + ["mariadb"]
    groups = ["Local"] * 17 + ["Develop"] * 7 + ["Production"] * 6
    rng = random.Random(7)
    rng.shuffle(engines)
    rng.shuffle(groups)
    ssh_idx = set(rng.sample(range(30), 13))
    items = []
    n_ssh = 0
    for i, (eng, grp) in enumerate(zip(engines, groups, strict=True)):
        port = {"mysql": 3306, "postgresql": 5432, "mariadb": 3307}[eng]
        driver = {"mysql": "mysql.8", "postgresql": "postgresql", "mariadb": "mariadb"}[eng]
        db = "/postgres" if eng == "postgresql" else ""
        it = Item(
            f"Servidor {i:02d} {grp}",
            grp,
            driver,
            f"jdbc:{eng}://localhost:{port}{db}",
            "root",
            remark=i % 5 == 0,
            engine=eng,
            port=port,
            database="postgres" if db else None,
            uuid=f"uuid-c-{i}",
        )
        if i in ssh_idx:
            cfg = cfgs[n_ssh % 8]
            n_ssh += 1
            it.ssh, it.cfg_id, it.cfg = "ok", cfg.id, cfg
        items.append(it)
    return items, cfgs


def with_home(home: str):
    class _Ctx:
        def __enter__(self):
            self.old = os.environ.get("HOME")
            os.environ["HOME"] = home

        def __exit__(self, *exc):
            if self.old is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = self.old

    return _Ctx()
