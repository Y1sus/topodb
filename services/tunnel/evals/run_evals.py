# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de tunnel: propiedades del comando ssh y del handshake SOCKS5 sobre casos sintéticos.
# ruff: noqa: S311
from __future__ import annotations

import json
import random
import string
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parents[2] / "contracts" / "src"))

from tdb_contracts import SCHEMA_VERSION, Connection  # noqa: E402
from tdb_tunnel import (  # noqa: E402
    Socks5Error,
    TunnelError,
    build_ssh_command,
    parse_socks5_reply,
    socks5_auth_request,
    socks5_connect_request,
    socks5_greeting,
)
from tdb_tunnel.jumpconf import build_jump_config, jump_aliases  # noqa: E402

THRESHOLD = 1.0
SEED = 20260101
SSH_CASES = 300
SOCKS_CASES = 300
JUMP_CASES = 100
PATH_CASES = 50
ALLOWED_FLAGS = {"-N", "-L", "-o", "-p", "-i", "-J", "-F", "-l", "--"}
CONFIG = "/run/tdb-eval/ssh_config"
ALNUM = string.ascii_letters + string.digits


def _word(rng: random.Random, lo: int = 1, hi: int = 12, extra: str = "") -> str:
    return rng.choice(ALNUM) + "".join(
        rng.choice(ALNUM + extra) for _ in range(rng.randint(lo - 1, hi))
    )


def _v6(rng: random.Random) -> str:
    groups = [f"{rng.randint(0, 65535):x}" for _ in range(rng.randint(1, 4))]
    return rng.choice(["::", "2001:db8::", "fd00::", "fe80::"]) + ":".join(groups)


def _host(rng: random.Random) -> str:
    return _v6(rng) if rng.random() < 0.3 else _word(rng, extra="._-")


def _hop(rng: random.Random) -> str:
    user = f"{_word(rng, extra='._-')}@" if rng.random() < 0.4 else ""
    port = f":{rng.randint(1, 65535)}" if rng.random() < 0.7 else ""
    host = f"[{_v6(rng)}]" if rng.random() < 0.3 else _word(rng, extra=".-")
    return f"{user}{host}{port}"


def _connection(rng: random.Random, identity: str | None = None) -> Connection:
    ssh: dict[str, Any] = {"host": _host(rng)}
    if rng.random() < 0.7:
        ssh["port"] = rng.choice([22, 2222, rng.randint(1, 65535)])
    if rng.random() < 0.6:
        ssh["user"] = _word(rng, extra="._-")
    if rng.random() < 0.4:
        ssh["jump"] = ",".join(_hop(rng) for _ in range(rng.randint(1, 3)))
    if identity is not None:
        ssh["identity_file"] = identity
    elif rng.random() < 0.5:
        ssh["identity_file"] = rng.choice(["~/.ssh/", "/home/u/keys/", "keys/"]) + _word(
            rng, extra="._-"
        )
    return Connection.from_dict(
        {
            "schema_version": SCHEMA_VERSION,
            "id": "eval",
            "name": "Eval",
            "engine": rng.choice(["mysql", "mariadb", "postgresql"]),
            "host": _host(rng),
            "port": rng.randint(1, 65535),
            "user": _word(rng),
            "environment": "develop",
            "tunnel": {"kind": "ssh", "ssh": ssh},
        }
    )


def _ssh_case(rng: random.Random, i: int) -> tuple[str, bool]:
    conn = _connection(rng)
    ssh = conn.tunnel.ssh
    assert ssh is not None
    local = rng.randint(1024, 65535)
    passphrase = "".join(rng.choice(ALNUM + "!#%&*") for _ in range(rng.randint(8, 24)))
    with_pass = i % 2 == 0
    argv = build_ssh_command(conn, local, has_passphrase=with_pass, config_path=CONFIG)
    dd = [k for k, a in enumerate(argv) if a == "--"]
    forwards = [k for k, a in enumerate(argv) if a == "-L"]
    values = {
        flag: argv[k + 1]
        for k, flag in enumerate(argv[:-1])
        if flag in {"-p", "-i", "-J", "-F", "-l"}
    }
    aliases = jump_aliases(conn)
    target = f"[{conn.host}]" if ":" in conn.host else conn.host
    checks = [
        argv[0] == "ssh",
        len(dd) == 1 and argv[dd[0] + 1 :] == [ssh.host],
        len(forwards) == 1 and argv[forwards[0] + 1] == f"127.0.0.1:{local}:{target}:{conn.port}",
        not any(passphrase in a for a in argv),
        all(a in ALLOWED_FLAGS for a in argv[1 : dd[0]] if a.startswith("-")),
        ("BatchMode=yes" in argv) is (not with_pass),
        values.get("-p") == (str(ssh.port) if ssh.port != 22 else None),
        values.get("-i") == ssh.identity_file,
        values.get("-J") == (",".join(aliases) if aliases else None),
        values.get("-F") == (CONFIG if aliases else None),
        ssh.jump is None or ssh.jump not in argv,
        values.get("-l") == ssh.user,
        all(not a.startswith("-") for a in argv[dd[0] + 1 :]),
    ]
    return f"ssh/{i}", all(checks)


HOSTILE_KEYS = [
    "k;id",
    "k$(id)",
    "k`id`",
    "k|x",
    "k&x",
    "k%h%u",
    "k'q",
    'k"q',
    "k\\q",
    "k#x",
    "k\x01x",
]
KEYWORDS = {"Host", "HostName", "Port", "User", "IdentityFile", "StrictHostKeyChecking"}
KEYWORDS |= {"ServerAliveInterval", "ServerAliveCountMax", "BatchMode", "Match", "Include"}


def _jump_config_case(rng: random.Random, i: int) -> tuple[str, bool]:
    """El ssh_config de saltos no admite líneas extra ni tokens sin escapar con llaves hostiles."""
    key = rng.choice(HOSTILE_KEYS) if i % 2 == 0 else None
    conn = _connection(rng, key)
    ssh = conn.tunnel.ssh
    assert ssh is not None
    if not ssh.jump:
        return f"jumpconf/{i}", True
    try:
        text = build_jump_config(conn, has_passphrase=i % 3 == 0)
    except TunnelError:
        return f"jumpconf/{i}", key is not None and any(c in key for c in '"\\\x01')
    lines = text.splitlines()
    hops = ssh.jump_hops
    keyed = [ln for ln in lines if ln.strip() and not ln.startswith("#")]
    names = [ln.split()[0] for ln in keyed]
    checks = [
        all(n in KEYWORDS for n in names),
        names.count("Host") == len(hops),
        [ln.split()[1] for ln in keyed if ln.startswith("  HostName")] == [h.host for h in hops],
        ("BatchMode" in names) is (i % 3 != 0) or len(hops) == 0,
        text.count("StrictHostKeyChecking accept-new") == len(hops),
        not ssh.identity_file
        or all(
            ln == f'  IdentityFile "{ssh.identity_file.replace("%", "%%")}"'
            for ln in lines
            if ln.startswith("  IdentityFile")
        ),
        text.endswith("Match all\nInclude ~/.ssh/config\nInclude /etc/ssh/ssh_config\n"),
    ]
    return f"jumpconf/{i}", all(checks)


def _config_path_case(rng: random.Random, i: int) -> tuple[str, bool]:
    """`-F <ruta>` llega sin comillas a un shell: solo se aceptan rutas inertes."""
    bad = i % 2 == 0
    base = "/run/user/1000/" + _word(rng, extra="._-") + "/ssh_config"
    path = (
        base.replace("/run", "/r" + rng.choice(" ;$()`|&<>*?'\"\n%~#!{}[]") + "n", 1)
        if bad
        else base
    )
    conn = _connection(rng)
    conn = (
        conn
        if jump_aliases(conn)
        else Connection.from_dict(
            {**conn.to_dict(), "tunnel": {"kind": "ssh", "ssh": {"host": "b", "jump": "j"}}}
        )
    )
    try:
        build_ssh_command(conn, 5000, config_path=path)
    except TunnelError:
        return f"configpath/{i}", bad
    return f"configpath/{i}", not bad


def _valid_reply(rng: random.Random) -> tuple[bytes, tuple[str, int]]:
    port = rng.randint(0, 65535)
    tail = port.to_bytes(2, "big")
    kind = rng.choice([1, 3, 4])
    if kind == 1:
        raw = bytes(rng.randint(0, 255) for _ in range(4))
        return bytes([5, 0, 0, 1]) + raw + tail, (".".join(map(str, raw)), port)
    if kind == 4:
        raw = bytes(rng.randint(0, 255) for _ in range(16))
        import ipaddress

        return bytes([5, 0, 0, 4]) + raw + tail, (str(ipaddress.ip_address(raw)), port)
    name = "".join(rng.choice(ALNUM) for _ in range(rng.choice([0, 1, 5, 255])))
    return bytes([5, 0, 0, 3, len(name)]) + name.encode() + tail, (name, port)


def _rejects(data: bytes) -> bool:
    try:
        parse_socks5_reply(data)
    except Socks5Error:
        return True
    return False


def _socks_request_case(rng: random.Random, i: int) -> tuple[str, bool]:
    n = rng.choice([0, 1, 2, 63, 254, 255, 256, 300, rng.randint(1, 255)])
    host = "".join(rng.choice(ALNUM + ".-") for _ in range(n))
    port = rng.choice([-1, 0, 1, 80, 3306, 65535, 65536, rng.randint(0, 70000)])
    valid = 1 <= n <= 255 and 1 <= port <= 65535
    try:
        req = socks5_connect_request(host, port)
    except Socks5Error:
        return f"socks/request/{i}", not valid
    ok = (
        valid
        and req[:5] == bytes([5, 1, 0, 3, n])
        and req[5 : 5 + n] == host.encode()
        and req[5 + n :] == port.to_bytes(2, "big")
        and len(req) == 7 + n
    )
    return f"socks/request/{i}", ok


def _socks_reply_ok_case(rng: random.Random, i: int) -> tuple[str, bool]:
    data, expected = _valid_reply(rng)
    try:
        return f"socks/reply_ok/{i}", parse_socks5_reply(data) == expected
    except Socks5Error:
        return f"socks/reply_ok/{i}", False


def _socks_reply_bad_case(rng: random.Random, i: int) -> tuple[str, bool]:
    data, _ = _valid_reply(rng)
    bad_ver = bytes([rng.choice([0, 1, 4, 6, 255])]) + data[1:]
    bad_rep = data[:1] + bytes([rng.randint(1, 255)]) + data[2:]
    bad_rsv = data[:2] + bytes([rng.randint(1, 255)]) + data[3:]
    bad_atyp = data[:3] + bytes([rng.choice([0, 2, 5, 9, 255])]) + data[4:]
    truncated = data[: rng.randint(0, len(data) - 1)]
    extended = data + bytes([rng.randint(0, 255)])
    mutants = [bad_ver, bad_rep, bad_rsv, bad_atyp, truncated, extended]
    if data[3] == 3 and data[4] < 255:
        mutants.append(data[:4] + bytes([data[4] + 1]) + data[5:])
    if data[3] == 3 and data[4] > 0:
        mutants.append(data[:4] + bytes([data[4] - 1]) + data[5:])
    return f"socks/reply_bad/{i}", socks5_greeting() == b"\x05\x01\x00" and all(
        map(_rejects, mutants)
    )


def _socks_auth_case(rng: random.Random, i: int) -> tuple[str, bool]:
    ulen = rng.choice([0, 1, 2, 254, 255, 256, 300, rng.randint(0, 300)])
    plen = rng.choice([0, 1, 2, 254, 255, 256, 300, rng.randint(0, 300)])
    user, pw = "u" * ulen, "p" * plen
    valid = 1 <= ulen <= 255 and 1 <= plen <= 255
    try:
        req = socks5_auth_request(user, pw)
    except Socks5Error as exc:
        return f"socks/auth/{i}", not valid and (plen < 8 or pw not in str(exc))
    ok = valid and req == bytes([1, ulen]) + user.encode() + bytes([plen]) + pw.encode()
    return f"socks/auth/{i}", ok and socks5_greeting(True) == b"\x05\x01\x02"


def _safe(case: Any, rng: random.Random, i: int) -> tuple[str, bool]:
    try:
        return case(rng, i)
    except Exception:  # noqa: BLE001
        return f"{case.__name__}/{i}", False


def run() -> dict[str, Any]:
    rng = random.Random(SEED)
    per = SOCKS_CASES // 3
    plan = [(_ssh_case, SSH_CASES), (_jump_config_case, JUMP_CASES)]
    plan.append((_config_path_case, PATH_CASES))
    plan += [(_socks_request_case, per), (_socks_reply_ok_case, per)]
    plan.append((_socks_reply_bad_case, SOCKS_CASES - 2 * per))
    plan.append((_socks_auth_case, 100))
    cases = [_safe(case, rng, i) for case, n in plan for i in range(n)]
    passed = sum(ok for _, ok in cases)
    return {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "schema_version": SCHEMA_VERSION,
        "total": len(cases),
        "passed": passed,
        "rate": passed / len(cases),
        "threshold": THRESHOLD,
        "failed": [name for name, ok in cases if not ok],
    }


def main() -> int:
    report = run()
    with (HERE / "results.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(report, ensure_ascii=False) + "\n")
    print(f"tunnel evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name in report["failed"][:20]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())
