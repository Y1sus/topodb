<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
# guard

Decide qué se hace con cada sentencia SQL según el ambiente y su política: `allow`, `confirm`, `confirm_typing_name` o `block`. Falla cerrado. Depende solo de `tdb_contracts` y no hace E/S ni guarda estado.

## API (`tdb_guard`)

```python
evaluate(statement: Statement, environment: Environment, policy: Policy) -> Decision
evaluate_script(statements: Sequence[Statement], environment: Environment, policy: Policy) -> ScriptDecision
```

- `PolicyMismatch` (`ValueError`): `policy.name != environment.policy`. Se revisa antes que nada, incluso con script vacío.
- `TypeError`: cualquier entrada con tipo incorrecto (Statement, Environment, Policy, riesgos, reglas). Nunca devuelve ALLOW por omisión.
- `Decision.risks` lista todos los riesgos (orden de `Risk`), `reason` explica en español qué regla decidió, `confirm_text` es `environment.name` solo con `confirm_typing_name`.

## Reglas

1. Acción base de cada riesgo: `policy.action_for(risk)` si existe. Destructivos sin regla (`delete_without_where`, `update_without_where`, `drop`, `truncate`) toman el piso `confirm`. Otros sin regla (`ddl`, `write`, `select_without_where_or_limit`) son `allow`. Con varios riesgos gana la acción más severa (`stricter`).
2. `unclassified`: acción más severa entre todas las acciones configuradas en la política y el piso `confirm`, aunque la política esté vacía. Con `read_only` es `block`. La regla explícita `unclassified` solo puede endurecer.
3. `read_only` es lista permitida: solo pasa `kind == select` con riesgos dentro de `{select_without_where_or_limit}`. Todo lo demás es `block`, incluso con reglas `allow` explícitas.
4. `confirm_typing_name` fija `confirm_text = environment.name`. Si el nombre está vacío no se puede confirmar y se bloquea.
5. Scripts: cada sentencia se evalúa antes de ejecutar ninguna. La acción del script es el máximo. Script vacío: `allow` sin decisiones. Una sola bloqueada bloquea todo el script.
6. Monotonía: agregar riesgos, endurecer una regla o activar `read_only` nunca baja la acción. Determinista.
7. Una regla explícita `allow` sobre un riesgo destructivo se respeta (es decisión del usuario); solo la ausencia de regla usa el piso.

## Ejemplo de políticas (`policies.toml`, ver docs/PLAN.md)

```toml
[production]
delete_without_where = "block"
update_without_where = "block"
drop = "block"
truncate = "block"
ddl = "confirm_typing_name"
select_without_where_or_limit = "confirm"

[local]
delete_without_where = "confirm"
```

## Tabla de decisión (política production y local)

| Riesgo | production | local | política vacía |
|---|---|---|---|
| delete/update_without_where | block | confirm (delete), confirm (update, piso) | confirm |
| drop, truncate | block | confirm (piso) | confirm |
| ddl | confirm_typing_name | allow | allow |
| select_without_where_or_limit | confirm | allow | allow |
| write | allow | allow | allow |
| unclassified | block | confirm | confirm |
| sin riesgos | allow | allow | allow |

## Límites

- Confía en el `Statement` que entrega `sqlparse`: si el parser omite un riesgo, el guard no lo ve. Por eso `unclassified` debe emitirse ante cualquier duda.
- No ejecuta ni confirma nada: el llamador (tui) pide la confirmación y no ejecuta con `block`.
- Solo SQL. MongoDB tendrá su clasificador propio (Fase 5).

## Pruebas y eval

```bash
uv run pytest services/guard -q          # puerta: ~1650 pruebas, <2 s cada una
uv run python services/guard/evals/run_evals.py   # eval, agrega línea a evals/results.jsonl
```

El eval (umbral 100 %) compara 122 880 casos (256 subconjuntos de riesgos x 6 kinds x 80 políticas, mitad `read_only`) contra un oráculo con otra lógica, más 5000 combinaciones aleatorias de propiedades (monotonía, falla cerrado, read_only) y 300 scripts aleatorios.
