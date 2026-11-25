<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Documentación del servicio secrets: contraseñas y passphrases en el keyring del sistema. -->
# secrets

Guarda y lee contraseñas y passphrases en el keyring del sistema (servicio `tdb`, usuario = `SecretRef.ref`). Nunca en texto plano, nunca en logs ni historial. Se comunica con el resto solo vía `tdb_contracts.SecretRef`.

## API (`tdb_secrets`)

| Símbolo | Uso |
|---|---|
| `SecretStore(backend=None)` | `get(ref) -> Secret \| None`, `set(ref, value)`, `delete(ref)` (idempotente). `backend` inyectable (`keyring.backend.KeyringBackend`); por defecto el keyring del sistema. |
| `Secret` | Envoltorio. `reveal()` devuelve el valor. `repr`, `str` y `format` dan `Secret(***)`. No es picklable ni copiable, es inmutable, `==` compara por valor, no es hasheable. |
| `resolve(store, ref, prompt=None)` | Valor del store; si el store no está disponible o no hay valor y hay `prompt`, lo llama y devuelve el valor sin guardarlo. |
| `redact(text, secrets)` | Reemplaza cada secreto por `***`. Ignora vacíos; las apariciones solapadas se funden en un bloque. |
| `find_secrets_in_text(text, secrets)` | Offsets de inicio de cada aparición (incluye solapadas). |
| `SecretsError`, `SecretsUnavailable`, `SecretNotFound` | Errores. Nunca incluyen el valor y no encadenan la excepción original del backend. |

## Fallback

Sin keyring (`NoKeyringError`, backend `fail.Keyring` o `null.Keyring`) cualquier operación lanza `SecretsUnavailable`. Cualquier fallo del backend se convierte en `SecretsUnavailable` con solo el nombre del tipo de error. `resolve` con `prompt` pide el valor por conexión y no lo persiste. Sin `prompt` relanza `SecretsUnavailable` o `SecretNotFound`.

## Pruebas y eval

```
uv run pytest services/secrets -q            # puerta, sin red ni keyring real
uv run python services/secrets/evals/run_evals.py   # eval, umbral 100 %
```

El eval genera 200 secretos adversariales con semilla fija (comillas, saltos de línea, unicode, prefijos compartidos, cadenas largas), corre todo el ciclo con un backend en memoria y logging DEBUG capturado, y falla si algún valor aparece en logs, reprs, mensajes de excepción o texto redactado. Agrega una línea a `evals/results.jsonl` (ignorado por git).

## No objetivos

- Cifrar en disco o implementar un keyring propio.
- Cachear secretos en memoria o persistir lo que devuelve `prompt`.
- Garantizar que el proceso no retenga el valor en memoria (Python no permite borrado seguro).
- Elegir o instalar el backend del sistema (Secret Service, Keychain).
