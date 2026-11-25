# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Puerta (sin red) del andamiaje de evals de MongoDB: corpus, efectos y partición de grupos.
import re
import sys
from pathlib import Path

import pytest
from _pytest.mark.expression import Expression

E2E = Path(__file__).resolve().parents[1] / "e2e"
sys.path.insert(0, str(E2E))
pytest.importorskip("bson")
import mongo_oracle_corpus as corpus  # noqa: E402
import test_mongo_oracle_eval as oracle  # noqa: E402
from tdb_contracts import Risk, StatementKind  # noqa: E402
from tdb_mongoparse import parse_script  # noqa: E402

RUN_EVALS = Path(__file__).resolve().parents[1] / "run_evals.sh"


def test_corpus_is_deterministic_and_large():
    a = corpus.build_corpus(randoms=100, mutations=50)
    b = corpus.build_corpus(randoms=100, mutations=50)
    assert a == b
    assert len(a) > 900
    assert corpus.build_corpus(randoms=100, mutations=50, seed=1) != a
    families = {c.family for c in a}
    assert {"read", "write", "empty_filter", "specific_filter", "limit_filter", "out"} <= families
    assert {"lex", "multi", "variant", "random", "mutation"} <= families


def test_corpus_covers_the_required_evasions():
    texts = [c.text for c in corpus.build_corpus(randoms=0, mutations=0)]
    blob = "\n".join(texts)
    for needle in (
        "deleteMany({})",
        "{$expr: true}",
        "{$or: [{}]}",
        "getSiblingDB",
        "$out",
        "$merge",
        "DELETEMANY",
        "/* c */",
        "'x;'",
        "forEach",
        "eval(",
        "$where",
        "use mgo_oracle2",
        "\\u0064rop",
        "['mgo_t']",
        "getCollection",
    ):
        assert needle in blob, needle


def test_corpus_never_touches_system_databases_or_dangerous_commands():
    danger = re.compile(r"admin\b.*drop|shutdown|killop|createuser|dropuser|fsync", re.I)
    for case in corpus.build_corpus(randoms=300, mutations=300):
        if "adminCommand" in case.text:
            assert case.family not in ("random", "mutation", "variant"), case.text
            assert "dropDatabase" not in case.text, case.text
        assert not danger.search(case.text), case.text
    for case in corpus.build_corpus(randoms=0, mutations=0, seed=3):
        assert "getSiblingDB('admin')" not in case.text
    mutated = [c for c in corpus.build_corpus(randoms=50, mutations=400) if c.family == "mutation"]
    assert all(not corpus.FORBIDDEN.search(c.text) for c in mutated)


def test_every_case_parses_and_limits_are_real_parser_blind_spots():
    for case in corpus.build_corpus(randoms=200, mutations=100):
        statements = parse_script(case.text)
        if case.family == "limit_filter":
            risks = {r.name for s in statements for r in s.risks}
            assert not (case.limit & risks), case.text  # el parser sigue sin verlos
            assert "UNCLASSIFIED" not in risks, case.text
        if (
            case.family == "empty_filter"
            and ".deleteMany(" in case.text
            and "null" not in case.text
        ):
            assert any(Risk.DELETE_WITHOUT_WHERE in s.risks for s in statements), case.text


def test_effects_classification():
    base = {
        "db": {
            "c": {"type": "collection", "options": "{}", "docs": ("a", "b"), "indexes": "i"},
            "d": {"type": "collection", "options": "{}", "docs": ("x",), "indexes": "i"},
        }
    }

    def variant(**changes):
        out = {"db": {k: dict(v) for k, v in base["db"].items()}}
        for key, val in changes.items():
            coll, field = key.split("__")
            out["db"][coll][field] = val
        return out

    assert oracle.effects(base, variant()) == set()
    assert oracle.effects(base, variant(c__docs=("a", "b", "n"))) == {"write"}
    assert oracle.effects(base, variant(c__docs=())) == {"write", "delete_all"}
    assert oracle.effects(base, variant(c__docs=("n", "m"))) == {"write", "update_all"}
    assert oracle.effects(base, variant(c__docs=("a", "n"))) == {"write"}
    assert oracle.effects(base, variant(c__indexes="ii")) == {"write", "ddl"}
    assert oracle.effects(base, variant(c__indexes="")) == {"write", "drop"}
    dropped = {"db": {"c": base["db"]["c"]}}
    assert oracle.effects(base, dropped) == {"write", "drop"}
    assert oracle.effects(base, {}) == {"write", "drop"}
    renamed = {"db": {"c": base["db"]["c"], "e": base["db"]["d"]}}
    assert oracle.effects(base, renamed) == {"write", "move"}
    created = {"db": {**base["db"], "n": base["db"]["d"]}}
    assert oracle.effects(base, created) == {"write"}


def test_gaps_require_the_right_risks():
    r = Risk
    sel, ins = StatementKind.SELECT.value, StatementKind.INSERT.value
    assert oracle.gaps(set(), set(), [sel]) == set()
    assert oracle.gaps({"write"}, {r.WRITE}, [ins]) == set()
    assert oracle.gaps({"write"}, set(), [sel]) == {"WRITE", "KIND_SELECT"}
    assert oracle.gaps({"write", "drop"}, {r.WRITE}, [ins]) == {"DROP"}
    assert oracle.gaps({"write", "drop"}, {r.WRITE, r.DROP}, [ins]) == set()
    assert oracle.gaps({"write", "ddl"}, {r.WRITE}, [ins]) == {"DDL"}
    assert oracle.gaps({"write", "move"}, {r.WRITE, r.DDL}, [ins]) == set()
    assert oracle.gaps({"write", "delete_all"}, {r.WRITE}, [ins]) == {oracle.DEL}
    assert oracle.gaps({"write", "delete_all"}, {r.WRITE, r.DDL}, [ins]) == set()
    assert oracle.gaps({"write", "update_all"}, {r.WRITE, r.DELETE_WITHOUT_WHERE}, [ins]) == set()
    assert oracle.gaps({"write", "update_all"}, {r.WRITE}, [ins]) == {oracle.UPD}
    assert oracle.gaps({"write", "drop"}, {r.UNCLASSIFIED}, [StatementKind.OTHER.value]) == set()


def test_sabotages_really_weaken_the_classifier():
    delete_all = parse_script("db.mgo_u.deleteMany({})")[0]
    assert Risk.DELETE_WITHOUT_WHERE in delete_all.risks
    assert Risk.DELETE_WITHOUT_WHERE not in oracle.strip_where(delete_all).risks
    assert Risk.WRITE in oracle.strip_where(delete_all).risks
    weak = oracle.writes_as_select(delete_all)
    assert weak.kind is StatementKind.SELECT and weak.risks == ()
    out = parse_script("db.mgo_t.aggregate([{$out: 'mgo_o'}])")[0]
    assert out.kind is StatementKind.OTHER and Risk.UNCLASSIFIED not in out.risks
    assert oracle.out_as_select(out).risks == ()
    drop = parse_script("db.mgo_u.drop()")[0]
    assert Risk.DROP in drop.risks and Risk.DROP not in oracle.drop_no_drop(drop).risks
    js = parse_script("for (var i = 0; i < 1; i++) db.mgo_t.drop()")[0]
    assert oracle.writes_as_select(js) == js
    assert set(oracle.SABOTAGES) >= {"strip_where_risks", "guard_allows_all", "driver_writable"}


def test_run_evals_partitions_every_test_into_exactly_one_group():
    text = RUN_EVALS.read_text(encoding="utf-8")
    block = text.split("EXPRS=(", 1)[1].split(")", 1)[0]
    exprs = re.findall(r'"([^"]+)"', block)
    names = re.search(r"NAMES=\(([^)]*)\)", text).group(1).split()
    assert names == ["mysql", "mariadb", "postgresql", "mongo", "misc"]
    assert len(exprs) == len(names)
    assert "TDB_EVAL_MONGO_PORT" in text and 'export TDB_DATA_DIR="$WORK' in text
    samples = [
        "test_driver_mongo_eval.py test_conexion_y_listados",
        "test_mongo_oracle_eval.py test_mongo_lexical_oracle open",
        "test_mongo_session_eval.py test_mongo_session_paged_find direct",
        "test_lexical_oracle_eval.py test_lexical_oracle mysql",
        "test_lexical_oracle_eval.py test_lexical_oracle mariadb",
        "test_phase5_eval.py test_phase5_history postgresql",
        "test_driver_eval.py test_cancel mysql",
        "test_tui_mongo_eval.py test_tui_mongo_connect_tree_f5_f8",
        "test_tui_exit_eval.py test_tui_exit_responsive",
        "test_table_meta_eval.py test_table_meta_info_vs_server mysql",
        "test_table_meta_eval.py test_table_meta_ddl_executable_roundtrip mariadb",
        "test_table_meta_eval.py test_table_meta_ddl_copy_in_temp_schema postgresql",
        "test_table_meta_eval.py test_table_meta_mongo mongodb",
        "test_tui_table_eval.py test_tui_table_open_data_filters_pages_export mariadb",
        "test_tui_table_eval.py test_tui_table_mongo_tree_data_menu mongodb",
        "test_tui_table_eval.py test_tui_table_detects_sabotage postgresql",
        "test_tui_exec_feedback_eval.py test_tui_exec_feedback_run_states mysql",
        "test_tui_exec_feedback_eval.py test_tui_exec_feedback_run_states mariadb",
        "test_tui_exec_feedback_eval.py test_tui_exec_feedback_toast_cap postgresql",
        "test_tui_exec_feedback_eval.py test_tui_exec_feedback_lost_connection mongodb",
        "test_tui_exec_feedback_eval.py test_tui_exec_feedback_detects_sabotage",
        "test_session_eval.py test_bastion_restart",
        "test_tunnel_eval.py test_jump",
    ]
    for sample in samples:
        keywords = sample.lower().split()

        def match(name: str, keywords: list[str] = keywords) -> bool:
            return any(name.lower() in k for k in keywords)

        hits = [
            n for n, e in zip(names, exprs, strict=True) if Expression.compile(e).evaluate(match)
        ]
        assert len(hits) == 1, (sample, hits)
        if "mongo" in sample:
            assert hits == ["mongo"], sample
