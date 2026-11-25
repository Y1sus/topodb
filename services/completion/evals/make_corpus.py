# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Genera el corpus etiquetado (evals/corpus/*.toml) con un oráculo propio e independiente del motor.
# ruff: noqa: S608, E501
from __future__ import annotations

import random
import sys
from pathlib import Path

import tomli_w

HERE = Path(__file__).parent
CORPUS = HERE / "corpus"
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parents[2] / "contracts" / "src"))

from sqlglot.dialects.mysql import MySQL  # noqa: E402
from sqlglot.dialects.postgres import Postgres  # noqa: E402
from sqlglot.expressions import FUNCTION_BY_NAME  # noqa: E402

SEED = 20260713
ENGINES = ("mysql", "mariadb", "postgresql")

CATALOGS: dict[str, dict] = {
    "tienda": {
        "default": "tienda",
        "db": {
            "tienda": {
                "clientes": ["id", "razon_social", "rfc", "email", "fecha_alta", "estatus"],
                "pedidos": ["id", "cliente_id", "total", "fecha_pedido", "estatus"],
                "pedido_items": ["id", "pedido_id", "producto_id", "cantidad", "precio"],
                "productos": ["id", "nombre", "sku", "precio", "existencia"],
            },
            "rh": {
                "empleados": ["id", "nombre", "puesto", "salario"],
                "vacaciones": ["id", "dias"],
            },
            "reportes": {},
        },
    },
    "erp": {
        "default": "erp",
        "db": {
            "erp": {
                "empleados": [
                    "id",
                    "nombre_completo",
                    "fecha_ingreso",
                    "salario_base",
                    "departamento_id",
                ],
                "departamentos": ["id", "nombre", "jefe_id", "presupuesto_anual"],
                "nominas": [
                    "id",
                    "empleado_id",
                    "periodo",
                    "monto_bruto",
                    "monto_neto",
                    "isr_retenido",
                ],
                "facturas": [
                    "id",
                    "folio_fiscal",
                    "proveedor_id",
                    "importe_total",
                    "moneda",
                    "vencimiento",
                ],
                "proveedores": ["id", "razon_social", "rfc", "contacto_nombre", "telefono_oficina"],
            },
            "almacen": {
                "inventario": ["sku", "descripcion", "existencia", "costo_unitario", "ubicacion"],
                "movimientos": ["id", "sku", "tipo_movimiento", "cantidad", "fecha_movimiento"],
            },
            "bi": {},
        },
    },
    "escuela": {
        "default": "escuela",
        "db": {
            "escuela": {
                "alumnos": [
                    "matricula",
                    "apellido_paterno",
                    "apellido_materno",
                    "carrera_id",
                    "ingreso",
                ],
                "materias": ["clave", "titulo", "creditos", "semestre"],
                "calificaciones": [
                    "alumno_matricula",
                    "materia_clave",
                    "parcial_uno",
                    "parcial_dos",
                    "final",
                ],
                "grupos": ["id", "materia_clave", "profesor_id", "aula", "horario"],
            },
            "admin": {
                "profesores": ["id", "nombre", "grado_academico"],
                "aulas": ["clave", "capacidad"],
            },
        },
    },
    "mixto": {
        "default": "mixto",
        "db": {
            "mixto": {
                "ordenes": [
                    "id",
                    "Fecha Alta",
                    "order",
                    "Total Neto",
                    "año",
                    "usuario_id",
                    "grupo",
                ],
                "Órdenes Venta": ["id", "monto", "select", "user"],
                "usuarios": ["id", "User", "Nombre Completo", "rol", "key"],
            },
            "Datos Raros": {"hechos": ["id", "valor"]},
        },
    },
}

_RES_MY = frozenset(
    "order group select table key index from where join limit check column default range rank".split()
)
_RES_PG = frozenset(
    "order group select table user from where join limit check column default desc asc".split()
)


def plain_ok(name: str, engine: str) -> bool:
    pg = engine == "postgresql"
    if not name.isidentifier() or name != name.replace(" ", ""):
        return False
    if pg and name != name.lower():
        return False
    return name.lower() not in (_RES_PG if pg else _RES_MY)


def q(name: str, engine: str, force: bool = False) -> str:
    if not force and plain_ok(name, engine):
        return name
    ch = '"' if engine == "postgresql" else "`"
    return ch + name.replace(ch, ch + ch) + ch


def _words(dialect_tok) -> set[str]:
    return {w.split()[0].lower() for w in dialect_tok.KEYWORDS}


def universe(engine: str) -> set[str]:
    from tdb_completion import _words as w

    pg = engine == "postgresql"
    base = _words(Postgres.Tokenizer if pg else MySQL.Tokenizer)
    base |= {f.lower() for f in FUNCTION_BY_NAME}
    base |= {k.lower() for k in w.keywords(pg)} | {f.lower() for f in w.functions(pg)}
    base |= {s.split()[0].lower() for s in w.start_statements(pg)}
    for lst in w.FOLLOW.values():
        base |= {s.split()[0].lower() for s in lst}
    return base


def unique_prefix(target: str, others: set[str], min_len: int = 3) -> str | None:
    t = target.lower()
    for k in range(min_len, len(t) + 1):
        p = t[:k]
        if not any(o != t and o.startswith(p) for o in others):
            return p
    return None


def vary_case(p: str, rng: random.Random) -> str:
    return rng.choice([p, p, p.upper(), p.capitalize()])


class Gen:
    def __init__(self) -> None:
        self.rng = random.Random(SEED)
        self.cases: list[dict] = []
        self.n = 0

    def add(self, group, mode, engine, cat, text, expect):
        i = text.index("|")
        self.n += 1
        self.cases.append(
            {
                "id": f"c{self.n:04d}",
                "group": group,
                "mode": mode,
                "engine": engine,
                "catalog": cat,
                "text": text[:i] + text[i + 1 :],
                "cursor": i,
                "expect": expect,
            }
        )


def _tables(cat: str):
    d = CATALOGS[cat]
    for db, tabs in d["db"].items():
        for t, cols in tabs.items():
            yield db, t, cols


def build() -> tuple[dict, list[dict]]:
    g = Gen()
    rng = g.rng
    for cat in ("tienda", "erp", "escuela"):
        default = CATALOGS[cat]["default"]
        dbs = list(CATALOGS[cat]["db"])
        deftabs = CATALOGS[cat]["db"][default]
        for ti, (tname, cols) in enumerate(deftabs.items()):
            for ci, c in enumerate(cols):
                e = ENGINES[(ti + ci) % 3]
                uni = universe(e)
                others = uni | {x.lower() for x in cols} | {tname.lower()}
                p = unique_prefix(c, others)
                if p is None:
                    continue
                pv = vary_case(p, rng)
                alias = "xyz"[ci % 3]
                tpl = ci % 8
                if tpl == 0:
                    g.add("inequivoco", "top1", e, cat, f"SELECT {pv}| FROM {tname}", [q(c, e)])
                elif tpl == 1:
                    g.add(
                        "inequivoco",
                        "top1",
                        e,
                        cat,
                        f"SELECT * FROM {tname} WHERE {pv}|",
                        [q(c, e)],
                    )
                elif tpl == 2:
                    g.add(
                        "inequivoco",
                        "top1",
                        e,
                        cat,
                        f"SELECT {alias}.{pv}| FROM {tname} {alias}",
                        [q(c, e)],
                    )
                elif tpl == 3:
                    g.add(
                        "inequivoco",
                        "top1",
                        e,
                        cat,
                        f"SELECT * FROM {tname} AS {alias} ORDER BY {alias}.{pv}|",
                        [q(c, e)],
                    )
                elif tpl == 4:
                    g.add(
                        "inequivoco",
                        "top1",
                        e,
                        cat,
                        f"SELECT 1 FROM {tname} GROUP BY {pv}|",
                        [q(c, e)],
                    )
                elif tpl == 5:
                    g.add("inequivoco", "top1", e, cat, f"UPDATE {tname} SET {pv}|", [q(c, e)])
                elif tpl == 6:
                    g.add(
                        "inequivoco",
                        "top1",
                        e,
                        cat,
                        f"INSERT INTO {tname} ({cols[0]}, {pv}|",
                        [q(c, e)],
                    )
                else:
                    g.add(
                        "inequivoco",
                        "top1",
                        e,
                        cat,
                        f"DELETE FROM {tname} WHERE {cols[0]} = 1 AND {pv}|",
                        [q(c, e)],
                    )
            # sin prefijo: orden por longitud y alfabeto
            e = ENGINES[(ti + 1) % 3]
            order = sorted(cols, key=lambda x: (len(x), x.lower(), x))
            g.add(
                "inequivoco",
                "ordered",
                e,
                cat,
                f"SELECT | FROM {tname}",
                [q(c, e) for c in order][:5],
            )
            g.add(
                "inequivoco",
                "ordered",
                e,
                cat,
                f"SELECT {tname}.| FROM {tname}",
                [q(c, e) for c in order][:5],
            )
            if len(deftabs) > 1:
                t_b = list(deftabs)[(ti + 1) % len(deftabs)]
                merged = sorted(set(cols) | set(deftabs[t_b]), key=lambda x: (len(x), x.lower(), x))
                g.add(
                    "inequivoco",
                    "ordered",
                    e,
                    cat,
                    f"SELECT | FROM {tname}, {t_b}",
                    [q(c, e) for c in merged][:5],
                )
            # alias y joins
            others_t = [t for t in deftabs if t != tname]
            if others_t:
                t2 = others_t[ti % len(others_t)]
                cols2 = deftabs[t2]
                for c2 in cols2[:2]:
                    p = unique_prefix(c2, {x.lower() for x in cols2} | universe(e))
                    if p:
                        g.add(
                            "inequivoco",
                            "top1",
                            e,
                            cat,
                            f"SELECT * FROM {tname} a JOIN {t2} AS b ON a.{cols[0]} = b.{vary_case(p, rng)}|",
                            [q(c2, e)],
                        )
                        g.add(
                            "inequivoco",
                            "top1",
                            e,
                            cat,
                            f"SELECT * FROM {tname} a, {t2} b WHERE b.{p}|",
                            [q(c2, e)],
                        )
                order2 = sorted(cols2, key=lambda x: (len(x), x.lower(), x))
                g.add(
                    "inequivoco",
                    "ordered",
                    e,
                    cat,
                    f"SELECT * FROM {tname} a JOIN {t2} b ON a.id = b.|",
                    [q(c, e) for c in order2][:5],
                )
            # tablas
            e = ENGINES[(ti + 2) % 3]
            tab_others = {t.lower() for t in deftabs} | {d.lower() for d in dbs}
            p = unique_prefix(tname, tab_others, 2)
            if p:
                g.add(
                    "inequivoco",
                    "top1",
                    e,
                    cat,
                    f"SELECT * FROM {vary_case(p, rng)}|",
                    [q(tname, e)],
                )
                g.add(
                    "inequivoco",
                    "top1",
                    e,
                    cat,
                    f"SELECT * FROM {deftabs and list(deftabs)[0]} z JOIN {p}|",
                    [q(tname, e)],
                )
                g.add("inequivoco", "top1", e, cat, f"INSERT INTO {p}|", [q(tname, e)])
                g.add("inequivoco", "top1", e, cat, f"TRUNCATE TABLE {p}|", [q(tname, e)])
        for db in dbs:
            tabs = CATALOGS[cat]["db"][db]
            e = ENGINES[len(db) % 3]
            p = unique_prefix(db, {d.lower() for d in dbs} | {t.lower() for t in deftabs}, 1)
            if p:
                g.add("inequivoco", "top1", e, cat, f"USE {p}|", [q(db, e)])
                g.add("inequivoco", "top1", e, cat, f"SELECT * FROM {p}|", [q(db, e)])
            for tn, tcols in tabs.items():
                p = unique_prefix(tn, {t.lower() for t in tabs}, 2)
                if p:
                    g.add("inequivoco", "top1", e, cat, f"SELECT * FROM {db}.{p}|", [q(tn, e)])
                    pc = unique_prefix(tcols[-1], {c.lower() for c in tcols} | universe(e), 3)
                    if pc:
                        g.add(
                            "inequivoco",
                            "top1",
                            e,
                            cat,
                            f"SELECT * FROM {db}.{tn} t WHERE t.{pc}|",
                            [q(tcols[-1], e)],
                        )
    _mixed(g)
    _empties(g)
    _keywords(g)
    _ambiguous(g)
    return CATALOGS, g.cases


def _mixed(g: Gen) -> None:
    for e in ENGINES:
        cols = CATALOGS["mixto"]["db"]["mixto"]["ordenes"]
        for c, p in (
            ("Fecha Alta", "fec"),
            ("order", "ord"),
            ("Total Neto", "tot"),
            ("año", "añ"),
            ("grupo", "gru"),
        ):
            g.add("inequivoco", "top1", e, "mixto", f"SELECT {p}| FROM ordenes", [q(c, e)])
            g.add(
                "inequivoco",
                "top1",
                e,
                "mixto",
                f"SELECT {'`' if e != 'postgresql' else chr(34)}{p}| FROM ordenes",
                [q(c, e, True)],
            )
        g.add(
            "inequivoco",
            "top1",
            e,
            "mixto",
            "SELECT * FROM `Ó|" if e != "postgresql" else 'SELECT * FROM "Ó|',
            [q("Órdenes Venta", e, True)],
        )
        g.add("inequivoco", "top1", e, "mixto", "SELECT * FROM mixto.ór|", [q("Órdenes Venta", e)])
        g.add("inequivoco", "top1", e, "mixto", "SELECT * FROM dat|", [q("Datos Raros", e)])
        g.add(
            "inequivoco",
            "top1",
            e,
            "mixto",
            "SELECT u.nom| FROM usuarios u",
            [q("Nombre Completo", e)],
        )
        g.add("inequivoco", "top1", e, "mixto", "SELECT u.ro| FROM usuarios u", ["rol"])
        g.add("inequivoco", "top1", e, "mixto", "SELECT u.us| FROM usuarios u", [q("User", e)])
        g.add("inequivoco", "top1", e, "mixto", "SELECT u.ke| FROM usuarios u", [q("key", e)])
        g.add(
            "inequivoco",
            "top1",
            e,
            "mixto",
            "SELECT cols.sel| FROM mixto.`Órdenes Venta` cols".replace(
                "`", '"' if e == "postgresql" else "`"
            ),
            [q("select", e)],
        )
        _ = cols


def _empties(g: Gen) -> None:
    rng = g.rng
    junk = [
        "SELECT",
        "FROM x",
        "; DROP",
        "--",
        "/*",
        "*/",
        "a b c",
        "ñandú",
        "`",
        '"',
        "(",
        ")",
        "$$",
    ]
    for i in range(36):
        e = ENGINES[i % 3]
        cat = ("tienda", "erp", "escuela")[i % 3]
        t = next(iter(CATALOGS[cat]["db"][CATALOGS[cat]["default"]]))
        j = " ".join(rng.choice(junk) for _ in range(rng.randint(0, 3))).replace("'", "")
        j = j.replace("$$", "") if e != "postgresql" else j.replace("$$", "")
        forms = [
            f"SELECT * FROM {t} WHERE nombre = '{j}|'",
            f"SELECT * FROM {t} WHERE nombre = '{j}|",
            f"SELECT * FROM {t} -- {j}|",
            f"SELECT * FROM {t} /* {j}|",
            f"SELECT * FROM {t} /* {j}| */ WHERE 1",
            f"INSERT INTO {t} VALUES ('a', '{j}|')",
        ]
        if e == "postgresql":
            forms.append(f"SELECT $tag$ {j}| $tag$ FROM {t}")
        else:
            forms.append(f"SELECT * FROM {t} # {j}|")
        form = forms[i % len(forms)]
        g.add("inequivoco", "empty", e, cat, form, [])


def _keywords(g: Gen) -> None:
    starts = [
        ("sel", "SELECT"),
        ("ins", "INSERT INTO"),
        ("upd", "UPDATE"),
        ("del", "DELETE FROM"),
        ("exp", "EXPLAIN"),
        ("sho", "SHOW"),
        ("descr", "DESCRIBE"),
        ("tru", "TRUNCATE TABLE"),
        ("alt", "ALTER TABLE"),
        ("dro", "DROP TABLE"),
        ("cre", "CREATE TABLE"),
        ("beg", "BEGIN"),
        ("comm", "COMMIT"),
        ("roll", "ROLLBACK"),
    ]
    for i, (p, kw) in enumerate(starts):
        e = ENGINES[i % 3]
        g.add("inequivoco", "top1", e, "tienda", f"{p}|", [kw])
        g.add("inequivoco", "top1", e, "tienda", f"SELECT 1; {p.upper()}|", [kw])
    follow = [
        ("SELECT * FROM clientes WH|", "WHERE"),
        ("SELECT * FROM clientes c LEF|", "LEFT JOIN"),
        ("SELECT * FROM clientes GRO|", "GROUP BY"),
        ("SELECT * FROM clientes ORD|", "ORDER BY"),
        ("SELECT * FROM clientes LIM|", "LIMIT"),
        ("SELECT * FROM clientes ORDER BY id DE|", "DESC"),
        ("SELECT * FROM clientes WHERE id = 1 AN|", "AND"),
        ("SELECT * FROM clientes WHERE id = 1 OR|", "OR"),
        ("SELECT id FR|", "FROM"),
        ("UPDATE clientes SE|", "SET"),
        ("INSERT INTO clientes VAL|", "VALUES"),
        ("SELECT * FROM clientes HAV|", "HAVING"),
        ("SELECT * FROM clientes c INN|", "INNER JOIN"),
        ("SELECT * FROM clientes c CRO|", "CROSS JOIN"),
    ]
    for i, (t, kw) in enumerate(follow):
        for e in ENGINES[i % 2 : i % 2 + 2]:
            g.add("inequivoco", "top1", e, "tienda", t, [kw])


def _ambiguous(g: Gen) -> None:
    rng = g.rng
    for cat in ("tienda", "erp", "escuela"):
        default = CATALOGS[cat]["default"]
        deftabs = CATALOGS[cat]["db"][default]
        for ti, (tname, cols) in enumerate(deftabs.items()):
            for ci, c in enumerate(cols):
                e = ENGINES[(ti + ci) % 3]
                for k in (1, 2):
                    p = c[:k].lower()
                    same = [x for x in cols if x.lower().startswith(p)]
                    if len(same) < 2 or len(same) > 4:
                        continue
                    tpl = rng.choice(
                        [
                            f"SELECT {p}| FROM {tname}",
                            f"SELECT * FROM {tname} WHERE {p}|",
                            f"SELECT * FROM {tname} t ORDER BY t.{p}|",
                            f"UPDATE {tname} SET {p}|",
                        ]
                    )
                    g.add("ambiguo", "top5", e, cat, tpl, [q(c, e)])
                    break
        names = list(deftabs) + list(CATALOGS[cat]["db"])
        for n in names:
            e = ENGINES[len(n) % 3]
            p = n[0].lower()
            same = [x for x in names if x.lower().startswith(p)]
            if 1 < len(same) <= 4:
                g.add("ambiguo", "top5", e, cat, f"SELECT * FROM {p}|", [q(n, e)])
    for e in ENGINES:
        for p, kw in (
            ("s", "SELECT"),
            ("i", "INSERT INTO"),
            ("u", "UPDATE"),
            ("d", "DELETE FROM"),
            ("e", "EXPLAIN"),
            ("w", "WITH"),
        ):
            g.add("ambiguo", "top5", e, "tienda", f"{p}|", [kw])


HEADER = "# Autor: Jesús Montalvo | jmontalvo_m@outlook.com\n# {}\n"


def render() -> dict[str, str]:
    cats, cases = build()
    out = {
        "catalogs.toml": HEADER.format("Catálogos de metadatos del corpus de completion.")
        + tomli_w.dumps({"catalog": cats})
    }
    chunks: dict[str, list[dict]] = {}
    for c in cases:
        key = "unequivocal" if c["group"] == "inequivoco" else "ambiguous"
        chunks.setdefault(key, []).append(c)
    for key, lst in chunks.items():
        name = "inequivocos.toml" if key == "unequivocal" else "ambiguos.toml"
        desc = (
            "Casos inequívocos (top-1, orden o vacío)."
            if key == "unequivocal"
            else "Casos ambiguos (esperado dentro del top-5)."
        )
        out[name] = HEADER.format(desc) + tomli_w.dumps({"case": lst})
    return out


def main() -> int:
    CORPUS.mkdir(exist_ok=True)
    files = render()
    for name, content in files.items():
        (CORPUS / name).write_text(content, encoding="utf-8")
    cases = sum(c.count("[[case]]") for c in files.values())
    print(f"corpus: {cases} casos en {len(files)} archivos")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
