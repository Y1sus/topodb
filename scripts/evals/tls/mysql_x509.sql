-- Autor: Jesús Montalvo | jmontalvo_m@outlook.com
-- Usuario de evals (MySQL y MariaDB) que exige certificado de cliente.
CREATE USER 'tdb_x509'@'%' IDENTIFIED BY 'tdb_test_pw' REQUIRE X509;
GRANT ALL ON tdb_eval.* TO 'tdb_x509'@'%';
