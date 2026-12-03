#!/usr/bin/env bash
# Crea cuentas del personal (pide tu correo y contraseña de ADMIN o ENCARGADO).
#   bash infra/azure/cuentas.sh --demo                                   # las 5 cuentas de la demostración
#   bash infra/azure/cuentas.sh "Luis Hernández" luis@expressya.test PICKER 5
#   bash infra/azure/cuentas.sh "Auditoría" auditoria@expressya.test AUDITOR
# Roles: PICKER, SUPERVISOR, ENCARGADO (con tienda 1-5) y AUDITOR, ADMIN (sin tienda).
set -euo pipefail
source "$(dirname "$0")/comun.sh"
URL=$(az containerapp show -n core -g "$RG" --query properties.configuration.ingress.fqdn -o tsv)
echo "despertando core..."
for _ in $(seq 1 30); do curl -fsS "https://$URL/salud" >/dev/null 2>&1 && break; sleep 3; done
python3 "$(dirname "$0")/cuentas.py" --url "https://$URL" "$@"
