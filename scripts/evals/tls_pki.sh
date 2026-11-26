#!/usr/bin/env bash
# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# PKI efímera de los evals TLS: dos CA, certificado de servidor (SAN por nombre) y de cliente (CN tdb_mtls).
# Se carga con `source` desde run_evals.sh; todo vive en $WORK y nada sale de ahí.

# make_tls_pki <dir_servidor> <dir_cliente> <dir_privado>
#   servidor (montado en los contenedores): ca.pem, server.pem, server.key, server-mongo.pem
#   cliente (lo leen los evals): ca.pem, ca2.pem, client.{pem,key}, client-mongo.pem, bad{client,}...
#   privado: llaves de las CA (nunca se montan)
make_tls_pki() {
  local srv="$1" cli="$2" priv="$3" days=2
  mkdir -p "$srv" "$cli" "$priv"
  chmod 755 "$srv"
  chmod 700 "$cli" "$priv"
  local ca
  for ca in ca ca2; do
    openssl req -x509 -newkey rsa:2048 -nodes -days "$days" -subj "/CN=tdb-eval-$ca" \
      -keyout "$priv/$ca.key" -out "$priv/$ca.pem" \
      -addext "basicConstraints=critical,CA:TRUE" \
      -addext "keyUsage=critical,keyCertSign,cRLSign" \
      -addext "subjectKeyIdentifier=hash" 2>/dev/null
  done
  # leaf <ca> <cn> <san|""> <eku> <salida sin extensión>
  leaf() {
    local issuer="$1" cn="$2" san="$3" eku="$4" out="$5" ext
    ext="$(mktemp "$priv/ext.XXXXXX")"
    {
      echo "basicConstraints=critical,CA:FALSE"
      echo "keyUsage=critical,digitalSignature,keyEncipherment"
      echo "extendedKeyUsage=$eku"
      echo "subjectKeyIdentifier=hash"
      echo "authorityKeyIdentifier=keyid"
      [[ -n "$san" ]] && echo "subjectAltName=$san"
    } >"$ext"
    openssl req -newkey rsa:2048 -nodes -subj "/CN=$cn" -keyout "$out.key" -out "$out.csr" 2>/dev/null
    openssl x509 -req -in "$out.csr" -CA "$priv/$issuer.pem" -CAkey "$priv/$issuer.key" \
      -CAcreateserial -CAserial "$priv/$issuer.srl" -days "$days" -extfile "$ext" -out "$out.pem" 2>/dev/null
    rm -f "$out.csr" "$ext"
  }
  local san="DNS:localhost,DNS:mysql-tls,DNS:mariadb-tls,DNS:postgres-tls,DNS:mongo-tls"
  leaf ca server "$san" "serverAuth,clientAuth" "$srv/server"
  cat "$srv/server.pem" "$srv/server.key" >"$srv/server-mongo.pem"
  cp "$priv/ca.pem" "$srv/ca.pem"
  chmod 644 "$srv"/*
  cp "$priv/ca.pem" "$priv/ca2.pem" "$cli/"
  leaf ca tdb_mtls "" "clientAuth" "$cli/client"
  cat "$cli/client.pem" "$cli/client.key" >"$cli/client-mongo.pem"
  leaf ca2 tdb_mtls "" "clientAuth" "$cli/badclient"
  cat "$cli/badclient.pem" "$cli/badclient.key" >"$cli/badclient-mongo.pem"
  chmod 600 "$cli"/*
  unset -f leaf
}
