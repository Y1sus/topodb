<!-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com -->
<!-- Servicio importer: importa conexiones de DataGrip a connections.toml y policies.toml. -->
# importer

Importa las conexiones de un proyecto DataGrip a topodb. Depende de `contracts` y `config`. Todo el XML se lee con `defusedxml` (sin DTD, entidades ni recursos externos).

## Uso

```bash
# Ensayo en seco (por defecto): imprime el reporte y no escribe nada
python -m tdb_importer --idea-dir ~/DataGripProjects/proyecto/.idea

# Escribir en ~/.config/tdb (o --config-dir)
python -m tdb_importer --idea-dir DIR --apply
# Agregar a un connections.toml existente sin pisar nada
python -m tdb_importer --idea-dir DIR --apply --merge
```

Opciones: `--ssh-configs FILE` (por defecto el `sshConfigs.xml` más reciente de `~/.config/JetBrains/*/options/`), `--local-file NOMBRE` (variante `dataSources.local-<Equipo>.xml`), `--config-dir DIR`, `--no-policies`, `--json`. Códigos de salida: 0 bien, 2 error controlado (XML ilegible, conflicto al escribir).

El reporte solo muestra por conexión nombre, motor, grupo y si tiene túnel; nunca hosts, usuarios, rutas ni secretos.

API:

```python
res = import_datagrip(idea_dir, ssh_configs=None, local_file="dataSources.local.xml")
apply_import(res, config_dir, merge=False, write_policies=True)
```

## Mapeo

| DataGrip | topodb |
|---|---|
| `name` | `name`; `id` = slug (minúsculas, sin acentos, no `[a-z0-9]` -> `-`, máx. 64), único con `-2`, `-3` |
| `group` | `folder` tal cual; `environment` = slug del grupo (Local, Develop, Production -> `local`, `develop`, `production`) |
| `driver-ref` | `mysql*` -> mysql, `mariadb` -> mariadb, `postgresql*` -> postgresql; otro driver se salta |
| `jdbc-url` | `host`, `port` (por defecto 3306 o 5432), `database` solo si la URL trae ruta |
| `user-name` (local) | `user`; vacío se salta |
| (secreto) | `secret_ref = tdb/<id>` |
| `ssh-properties` | `tunnel` ssh según `sshConfigs.xml` |
| `remarks` | no se importa, solo se cuenta |

Ambientes: uno por grupo distinto, colores `green`/`yellow`/`red` para local/develop/production y `cyan` para el resto. Sin grupo: ambiente `default`.

SSH: `KEY_PAIR` usa `keyPath` (con `$USER_HOME$` y `~` expandidos); `OPEN_SSH` usa el host como alias de `~/.ssh/config` sin `identity_file`. `PASSWORD`: sin túnel y con advertencia (la contraseña SSH no se importa). Config inexistente o sin id: sin túnel y con advertencia. Un `sshConfig` sin `authType` es `KEY_PAIR` (DataGrip omite el valor por defecto al serializar). Tipo de autenticación desconocido: la conexión se salta (falla cerrado). Con SSH habilitado, host y puerto del jdbc-url son el destino visto desde el servidor SSH.

## Escritura (`apply_import`)

- Nunca sobrescribe en silencio. Si existe `connections.toml` y no hay `merge`, aborta con `ImportError`.
- Con `merge=True` agrega solo ids inexistentes (las duplicadas van al reporte) y une ambientes por nombre.
- Antes de escribir copia `connections.toml` y `policies.toml` existentes a `.bak` (0600); si ya hay un `.bak`, usa `.bak.2`, `.bak.3`. Sin novedades no escribe ni respalda.
- Crea `policies.toml` solo si no existe, con una política por ambiente: local suave, develop con confirmaciones, production estricta. Un grupo desconocido recibe la política estricta (falla cerrado). Nunca modifica un `policies.toml` existente; si le falta la política de un ambiente, aborta antes de escribir.
- Escritura atómica 0600 con `tdb_config.save`; al final verifica con `tdb_config.load_dir`.

## Límites

- Las contraseñas no son importables: DataGrip las guarda cifradas (`master_key`) fuera de los XML. Hay que capturarlas una vez y guardarlas en el keyring bajo `secret_ref`.
- Variante por equipo: por defecto se lee `dataSources.local.xml`; otra con `--local-file`.
- `remarks` no se importa.
- `--no-policies` sin un `policies.toml` previo deja ambientes que apuntan a políticas inexistentes: `apply_import` lo avisa y topodb no abre ese directorio hasta crearlo.
- Los nombres se imprimen con los caracteres de control sustituidos por `?`.
- IPv6 literal en el jdbc-url (`[::1]`) se importa con el host sin corchetes. URLs con varios hosts se saltan.
- Con `OPEN_SSH` el puerto de la config SSH de DataGrip se pasa explícito y puede pisar el `Port` de `~/.ssh/config`.
- Con jump host de `~/.ssh/config` se usa el alias tal cual; topodb no lo interpreta.

## Pruebas y evals

```bash
uv run pytest services/importer -q -n 8          # puerta, sin red
uv run python services/importer/evals/run_evals.py   # eval: 300 proyectos sintéticos, mutaciones y corpus fijo de 30
uv run python services/importer/evals/local_real.py  # local, contra los archivos reales: solo conteos
```

`local_real.py` no corre en la puerta, no escribe nada y solo imprime conteos y OK/FALLA.
