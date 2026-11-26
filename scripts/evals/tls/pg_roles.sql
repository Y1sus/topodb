-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com
-- Rol de evals que exige certificado de cliente (CN = tdb_mtls).
CREATE ROLE tdb_mtls LOGIN PASSWORD 'tdb_test_pw';
GRANT ALL ON DATABASE tdb_eval TO tdb_mtls;
