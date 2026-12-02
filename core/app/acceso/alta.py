"""Alta de cuentas desde la línea de comandos (primer administrador o encargado de cada tienda).

Uso dentro del contenedor de core:
  python -m app.acceso.alta --nombre "Rosa Pérez" --correo rosa@expressya.mx --rol ENCARGADO --tienda 5
Imprime la contraseña temporal UNA sola vez; la persona debe cambiarla en su primer acceso.
Con --clave-desde-entorno VARIABLE usa esa contraseña (solo pruebas automatizadas); no se imprime."""
import argparse
import os
import sys

import psycopg
from psycopg.rows import dict_row

from ..config import ajustes
from ..errores import ErrorNegocio
from . import claves
from .credenciales import crear_cuenta

ROLES = ["ADMIN", "ENCARGADO", "SUPERVISOR", "PICKER", "AUDITOR", "ATENCION", "FINANZAS"]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--nombre", required=True)
    p.add_argument("--correo", required=True)
    p.add_argument("--rol", required=True, choices=ROLES)
    p.add_argument("--tienda", type=int)
    p.add_argument("--clave-desde-entorno")
    a = p.parse_args(argv)
    if a.rol in ("PICKER", "SUPERVISOR", "ENCARGADO") and a.tienda is None:
        p.error("--tienda es obligatoria para PICKER, SUPERVISOR y ENCARGADO")
    if a.clave_desde_entorno:
        clave, mostrar = os.environ[a.clave_desde_entorno], False
        problema = claves.problemas(clave, a.correo)
        if problema:
            p.error(problema)
    else:
        clave, mostrar = claves.temporal(), True
    try:
        with psycopg.connect(ajustes.database_url, row_factory=dict_row) as conn:
            with conn.transaction():
                u = crear_cuenta(conn, a.nombre, a.correo, a.rol, a.tienda if a.rol in ("PICKER", "SUPERVISOR", "ENCARGADO") else None,
                                 claves.generar_hash(clave), None)
                if not mostrar:
                    conn.execute("UPDATE acceso.usuario SET debe_cambiar_clave = false WHERE usuario_id = %s", (u["usuario_id"],))
    except ErrorNegocio as e:
        print(f"error: {e.detalle}", file=sys.stderr)
        return 1
    print(f"cuenta creada: {u['nombre']} <{u['correo']}> rol {a.rol}" + (f" tienda {u['tienda_id']}" if u["tienda_id"] else ""))
    if mostrar:
        print(f"contraseña temporal (se muestra una sola vez): {clave}")
    return 0


def admin_inicial() -> str | None:
    """Primer administrador en un ambiente nuevo (Azure): si existen ADMIN_INICIAL_CORREO y ADMIN_INICIAL_CLAVE y todavía
    no hay ninguna cuenta ADMIN, la crea con esa contraseña marcada como temporal (se cambia en el primer acceso).
    Si ya hay un ADMIN no hace nada, así que dejar las variables puestas es inofensivo."""
    c, clave = os.environ.get("ADMIN_INICIAL_CORREO", "").strip().lower(), os.environ.get("ADMIN_INICIAL_CLAVE", "")
    if not c or not clave:
        return None
    nombre = os.environ.get("ADMIN_INICIAL_NOMBRE", "Administración ExpressYa")
    try:
        with psycopg.connect(ajustes.database_url, row_factory=dict_row) as conn:
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(hashtext('acceso.admin_inicial'))")   # varias réplicas a la vez
                if conn.execute("SELECT 1 FROM acceso.usuario_rol WHERE rol = 'ADMIN' LIMIT 1").fetchone():
                    return None
                crear_cuenta(conn, nombre, c, "ADMIN", None, claves.generar_hash(clave), None)
        return c
    except (ErrorNegocio, psycopg.Error) as e:
        print(f"admin inicial no creado: {e}", file=sys.stderr)
        return None


if __name__ == "__main__":
    sys.exit(main())
