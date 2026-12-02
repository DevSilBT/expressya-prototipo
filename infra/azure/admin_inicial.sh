#!/usr/bin/env bash
# Crea la primera cuenta ADMIN del ambiente de prueba (una sola vez).
# Uso: CORREO=tu-correo@dominio bash infra/azure/admin_inicial.sh
# - Genera aquí una contraseña temporal, la guarda como secreto de Container Apps y la muestra UNA vez en esta terminal.
# - core crea la cuenta al arrancar la nueva revisión solo si todavía no existe ningún ADMIN (alta.admin_inicial).
# - En el primer acceso en /app → «Personal de tienda» se pide cambiarla. Después el ADMIN da de alta a los encargados,
#   y cada encargado a los pickers y supervisores de su tienda, desde la misma pantalla.
set -euo pipefail
source "$(dirname "$0")/comun.sh"
: "${CORREO:?Indica el correo del administrador: CORREO=nombre@dominio bash infra/azure/admin_inicial.sh}"
NOMBRE="${NOMBRE:-Administración ExpressYa}"
CLAVE=$(python3 -c "import secrets;a='ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz';d='23456789';print(''.join(secrets.choice(a) for _ in range(9))+''.join(secrets.choice(d) for _ in range(3)))")
asegurar_extension
az containerapp secret set -n core -g "$RG" --secrets "admin-inicial-clave=$CLAVE" -o none
az containerapp update -n core -g "$RG" -o none \
  --set-env-vars "ADMIN_INICIAL_CORREO=$CORREO" "ADMIN_INICIAL_NOMBRE=$NOMBRE" ADMIN_INICIAL_CLAVE=secretref:admin-inicial-clave
URL=$(az containerapp show -n core -g "$RG" --query properties.configuration.ingress.fqdn -o tsv)
echo "esperando la nueva revisión..."
for _ in $(seq 1 30); do curl -fsS "https://$URL/salud" >/dev/null 2>&1 && break; sleep 5; done
echo
echo "Cuenta ADMIN: $CORREO"
echo "Contraseña temporal (se muestra una sola vez; cámbiala en el primer acceso): $CLAVE"
echo "Entra en https://$URL/app#tienda"
