#!/usr/bin/env bash
# Deja core y pagos siempre encendidos (sin espera al abrir la página). Úsalo solo para el ensayo y la presentación.
#   bash infra/azure/encender.sh
# Al terminar: bash infra/azure/apagar.sh  (dejarlo encendido todo el mes consume la cuota gratuita)
set -euo pipefail
source "$(dirname "$0")/comun.sh"
asegurar_extension
echo "encendiendo core y pagos (1 réplica mínima)..."
az containerapp update -n core  -g "$RG" --min-replicas 1 -o none
az containerapp update -n pagos -g "$RG" --min-replicas 1 -o none
URL=$(az containerapp show -n core -g "$RG" --query properties.configuration.ingress.fqdn -o tsv)
for _ in $(seq 1 30); do curl -fsS "https://$URL/salud" >/dev/null 2>&1 && break; sleep 5; done
echo "listo: clientes https://$URL/app · personal https://$URL/operacion"
echo "Recuerda apagarlo al terminar: bash infra/azure/apagar.sh"
