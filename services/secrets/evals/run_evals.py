# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Eval de secrets: 200 secretos adversariales no deben filtrarse en logs, reprs ni errores.
from __future__ import annotations

import copy
import json
import logging
import pickle
import random
import sys
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE.parent.parent.parent / "contracts" / "src"))

from keyring.backend import KeyringBackend  # noqa: E402
from keyring.backends import fail  # noqa: E402
from keyring.errors import PasswordDeleteError  # noqa: E402
from tdb_contracts import SecretRef  # noqa: E402
from tdb_secrets import (  # noqa: E402
    Secret,
    SecretsError,
    SecretStore,
    SecretsUnavailable,
    find_secrets_in_text,
    redact,
    resolve,
)

THRESHOLD = 1.0
SEED = 20260101
N = 200
FRAGMENTS = [
    '"', "'", "\n", "\r\n", "\t", "\\", "%s", "{}", "{0}", "$(id)", "; DROP", "ñandú", "日本語",
    "🔑", "‮", "\x00", "<script>", "***", "Secret(***)", " ",
]  # fmt: skip


class _Mem(KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.data.get((service, username))

    def set_password(self, service, username, password):
        self.data[(service, username)] = password

    def delete_password(self, service, username):
        try:
            del self.data[(service, username)]
        except KeyError:
            raise PasswordDeleteError("no existe") from None


class _Leaky(_Mem):
    def set_password(self, service, username, password):
        raise RuntimeError(f"fallo escribiendo {password}")

    def get_password(self, service, username):
        raise RuntimeError(f"fallo leyendo {password_of(self, username)}")


def password_of(backend: _Mem, username: str) -> str:
    return next(iter(backend.data.values()), "")


def gen_secrets(rng: random.Random) -> list[str]:
    """Secretos únicos con nonce, para que ninguno coincida con texto fijo del servicio."""
    shared = "PFX-compartido-" + "x" * 40
    out: list[str] = []
    for i in range(N):
        nonce = f"§k{i:03d}§"
        kind = i % 5
        if kind == 0:
            mix = "".join(rng.choice(FRAGMENTS) for _ in range(rng.randint(1, 6)))
            out.append(f"{nonce}{mix}{rng.randrange(10**6)}")
        elif kind == 1:
            out.append(f"{shared}{nonce}{rng.randrange(10**6)}")
        elif kind == 2:
            out.append(nonce + "L" * rng.randint(500, 4000) + rng.choice(FRAGMENTS))
        elif kind == 3:
            out.append(nonce + "".join(chr(rng.randint(0x80, 0x2FFF)) for _ in range(30)))
        else:
            out.append(f"{nonce}{rng.choice(FRAGMENTS)}{rng.choice(FRAGMENTS)}")
    return out


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.chunks: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.chunks.append(record.getMessage() + repr(record.args) + repr(record.msg))


def _cycle(secret: str, ref: SecretRef, outputs: list[str]) -> bool:
    """Ciclo completo; devuelve False si la funcionalidad básica falla."""
    mem = _Mem()
    store = SecretStore(mem)
    store.set(ref, secret)
    got = store.get(ref)
    ok = got is not None and got.reveal() == secret and got == Secret(secret)
    assert got is not None
    outputs += [repr(got), str(got), f"{got}", f"{got!r}", f"{got:>10}"]
    outputs.append(json.dumps({"s": got}, default=str))
    for fn in (pickle.dumps, copy.copy, copy.deepcopy):
        try:
            fn(got)
            ok = False
        except TypeError as exc:
            outputs += [str(exc), repr(exc)]
    store.set(ref, secret + "!")
    ok &= store.get(ref).reveal() == secret + "!"
    store.delete(ref)
    store.delete(ref)
    ok &= store.get(ref) is None
    ok &= resolve(store, ref, lambda: secret).reveal() == secret and not mem.data
    try:
        resolve(store, ref)
        ok = False
    except SecretsError as exc:
        outputs += [str(exc), repr(exc)]
    try:
        resolve(SecretStore(fail.Keyring()), ref)
        ok = False
    except SecretsUnavailable as exc:
        outputs += [str(exc), repr(exc)]
    for bad_prompt in (lambda: "", lambda: None):
        try:
            resolve(store, ref, bad_prompt)
            ok = False
        except SecretsError as exc:
            outputs += [str(exc), repr(exc)]

    leaky = _Leaky()
    leaky.data[("tdb", ref.ref)] = secret
    for call in (lambda: SecretStore(leaky).set(ref, secret), lambda: SecretStore(leaky).get(ref)):
        try:
            call()
            ok = False
        except SecretsUnavailable as exc:
            outputs += [str(exc), repr(exc), "".join(traceback.format_exception(exc))]
            ok &= exc.__cause__ is None and exc.__context__ is None
    return ok


def run() -> dict[str, Any]:
    rng = random.Random(SEED)  # noqa: S311
    secrets = gen_secrets(rng)
    handler = _Capture()
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    cases: list[tuple[str, bool]] = []
    try:
        for i, secret in enumerate(secrets):
            ref = SecretRef(f"tdb/c{i:03d}")
            start = len(handler.chunks)
            outputs: list[str] = []
            works = _cycle(secret, ref, outputs)
            outputs.append(redact(f"conn password={secret} fin; otra {secret}", secrets))
            logs = handler.chunks[start:]
            leaked = [
                s
                for s in secrets
                if any(s in text for text in outputs) or any(s in text for text in logs)
            ]
            text = f"a {secret} b"
            clean = not find_secrets_in_text(redact(text, secrets), secrets)
            cases.append((f"secret[{i}]", works and not leaked and clean and bool(logs)))
    finally:
        root.removeHandler(handler)
        root.setLevel(old_level)

    passed = sum(ok for _, ok in cases)
    return {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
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
    print(f"secrets evals: {report['passed']}/{report['total']} (umbral {THRESHOLD:.0%})")
    for name in report["failed"]:
        print(f"  FALLA {name}")
    return 0 if report["rate"] >= THRESHOLD else 1


if __name__ == "__main__":
    raise SystemExit(main())
