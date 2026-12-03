#!/usr/bin/env bash
# Regresa core y pagos a apagado automático (0 réplicas cuando nadie los usa; costo mínimo).
#   bash infra/azure/apagar.sh
set -euo pipefail
source "$(dirname "$0")/comun.sh"
asegurar_extension
az containerapp update -n core  -g "$RG" --min-replicas 0 -o none
az containerapp update -n pagos -g "$RG" --min-replicas 0 -o none
echo "core y pagos vuelven a apagarse solos cuando nadie los usa."
