"""C0 · Inicio de sesión del personal con correo y contraseña (ADR-25) y administración de cuentas.

- POST /v1/acceso/sesion       correo + contraseña → token de turno (8 h). 5 fallos seguidos bloquean 15 min.
- GET  /v1/acceso/yo           datos de la cuenta del token.
- POST /v1/acceso/clave        cambio de contraseña (obligatorio tras una contraseña temporal).
- POST /v1/acceso/salir        cierra todas las sesiones de la cuenta.
- /v1/acceso/usuarios          alta, lista, restablecimiento, baja y reactivación.
  ADMIN administra cualquier cuenta; ENCARGADO solo pickers y supervisores de su propia tienda.
Las contraseñas temporales se muestran una sola vez a quien da el alta o restablece; nunca se guardan en claro."""
import time
from typing import Literal

import jwt
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..config import ajustes
from ..db import transaccion
from ..errores import ErrorNegocio
from ..seguridad import ROLES_DE_TIENDA, Usuario, es_produccion, requiere_rol, usuario_actual
from . import claves

router = APIRouter(prefix="/v1/acceso", tags=["Acceso del personal (C0)"])

INTENTOS_MAXIMOS = 5
MINUTOS_BLOQUEO = 15
HORAS_TURNO = 8
ROLES_PERSONAL = Literal["PICKER", "SUPERVISOR", "ENCARGADO", "AUDITOR", "ATENCION", "FINANZAS", "ADMIN"]
ROLES_DEL_ENCARGADO = {"PICKER", "SUPERVISOR"}
_NO_VALIDAS = "Correo o contraseña incorrectos, o cuenta bloqueada temporalmente por intentos fallidos"


class Credenciales(BaseModel):
    correo: str = Field(min_length=3, max_length=120)
    clave: str = Field(min_length=1, max_length=128)


class CambioClave(BaseModel):
    actual: str = Field(min_length=1, max_length=128)
    nueva: str = Field(min_length=1, max_length=128)


class Alta(BaseModel):
    nombre: str = Field(min_length=2, max_length=80)
    correo: str = Field(min_length=3, max_length=120, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    rol: ROLES_PERSONAL
    tienda_id: int | None = Field(default=None, ge=1, le=99)


def _evento(conn, tipo: str, usuario_id=None, correo=None, actor=None, detalle=None):
    conn.execute("INSERT INTO acceso.evento_acceso (usuario_id, correo, tipo, actor, detalle) VALUES (%s, %s, %s, %s, %s)",
                 (usuario_id, correo, tipo, actor, detalle))


def _roles(conn, usuario_id) -> list[str]:
    return [r["rol"] for r in conn.execute("SELECT rol FROM acceso.usuario_rol WHERE usuario_id = %s ORDER BY rol",
                                           (usuario_id,)).fetchall()]


def _token(u: dict, roles: list[str]) -> dict:
    exp = int(time.time()) + HORAS_TURNO * 3600
    claims = {"sub": str(u["usuario_id"]), "roles": roles, "nombre": u["nombre"], "exp": exp, "cred": True,
              "ver": u["version_sesion"]}
    if u["tienda_id"] is not None:
        claims["tienda_id"] = u["tienda_id"]
    return {"token": "Bearer " + jwt.encode(claims, ajustes.jwt_secreto, algorithm="HS256"), "usuario_id": str(u["usuario_id"]),
            "nombre": u["nombre"], "roles": roles, "tienda_id": u["tienda_id"], "expira_en": exp,
            "debe_cambiar_clave": u["debe_cambiar_clave"]}


@router.get("/configuracion", summary="Qué accesos ofrece este ambiente (la pantalla oculta la demostración en producción)")
def configuracion():
    return {"credenciales": True, "demostracion": not es_produccion()}


@router.post("/sesion", summary="Inicio de sesión del personal con correo y contraseña")
def iniciar_sesion(c: Credenciales):
    correo = c.correo.strip().lower()
    respuesta = None
    # El intento fallido se registra y se confirma; el 401 se lanza después de cerrar la transacción.
    with transaccion() as conn:
        u = conn.execute("""SELECT usuario_id, nombre, correo, hash_clave, tienda_id, activo, intentos_fallidos,
                                   debe_cambiar_clave, version_sesion,
                                   COALESCE(bloqueado_hasta > clock_timestamp(), false) AS bloqueado
                              FROM acceso.usuario WHERE correo = %s FOR UPDATE""", (correo,)).fetchone()
        if u is None:
            claves.verificar(c.clave, claves.HASH_SEÑUELO)          # mismo costo: no revela si el correo existe
            _evento(conn, "INICIO_FALLIDO", correo=correo, detalle="correo no registrado")
        elif not u["activo"] or u["bloqueado"]:
            _evento(conn, "INICIO_FALLIDO", u["usuario_id"], correo, detalle="cuenta inactiva" if not u["activo"] else "cuenta bloqueada")
        elif not claves.verificar(c.clave, u["hash_clave"]):
            intentos = u["intentos_fallidos"] + 1
            if intentos >= INTENTOS_MAXIMOS:
                conn.execute("""UPDATE acceso.usuario SET intentos_fallidos = 0,
                                       bloqueado_hasta = clock_timestamp() + make_interval(mins => %s) WHERE usuario_id = %s""",
                             (MINUTOS_BLOQUEO, u["usuario_id"]))
                _evento(conn, "BLOQUEO", u["usuario_id"], correo, detalle=f"{INTENTOS_MAXIMOS} intentos fallidos")
            else:
                conn.execute("UPDATE acceso.usuario SET intentos_fallidos = %s WHERE usuario_id = %s", (intentos, u["usuario_id"]))
                _evento(conn, "INICIO_FALLIDO", u["usuario_id"], correo, detalle=f"intento {intentos}")
        else:
            conn.execute("""UPDATE acceso.usuario SET intentos_fallidos = 0, bloqueado_hasta = NULL, ultimo_acceso = clock_timestamp()
                             WHERE usuario_id = %s""", (u["usuario_id"],))
            _evento(conn, "INICIO_OK", u["usuario_id"], correo)
            respuesta = _token(u, _roles(conn, u["usuario_id"]))
    if respuesta is None:
        raise ErrorNegocio("NO_AUTENTICADO", _NO_VALIDAS)
    return respuesta


@router.get("/yo", summary="Cuenta de la sesión actual")
def yo(usuario: Usuario = Depends(usuario_actual)):
    if not usuario.credencial:
        return {"usuario_id": usuario.usuario_id, "nombre": usuario.nombre, "roles": usuario.roles,
                "tienda_id": usuario.tienda_id, "demostracion": True}
    with transaccion() as conn:
        u = conn.execute("""SELECT usuario_id, nombre, correo, tienda_id, debe_cambiar_clave, ultimo_acceso
                              FROM acceso.usuario WHERE usuario_id = %s""", (usuario.usuario_id,)).fetchone()
        return {**u, "roles": _roles(conn, usuario.usuario_id), "demostracion": False}


@router.post("/clave", summary="Cambiar la contraseña (obligatorio después de una contraseña temporal)")
def cambiar_clave(c: CambioClave, usuario: Usuario = Depends(usuario_actual)):
    if not usuario.credencial:
        raise ErrorNegocio("NO_AUTORIZADO", "Las sesiones de demostración no tienen contraseña")
    with transaccion() as conn:
        u = conn.execute("SELECT usuario_id, nombre, correo, hash_clave, tienda_id FROM acceso.usuario WHERE usuario_id = %s FOR UPDATE",
                         (usuario.usuario_id,)).fetchone()
        if not claves.verificar(c.actual, u["hash_clave"]):
            raise ErrorNegocio("NO_AUTENTICADO", "La contraseña actual no es correcta")
        if c.nueva == c.actual:
            raise ErrorNegocio("CLAVE_DEBIL", "La nueva contraseña debe ser distinta de la actual")
        problema = claves.problemas(c.nueva, u["correo"])
        if problema:
            raise ErrorNegocio("CLAVE_DEBIL", problema)
        u = conn.execute("""UPDATE acceso.usuario SET hash_clave = %s, debe_cambiar_clave = false, clave_cambiada_en = clock_timestamp(),
                                   version_sesion = version_sesion + 1
                             WHERE usuario_id = %s
                         RETURNING usuario_id, nombre, tienda_id, debe_cambiar_clave, version_sesion""",
                         (claves.generar_hash(c.nueva), usuario.usuario_id)).fetchone()
        _evento(conn, "CAMBIO_CLAVE", u["usuario_id"], actor=u["usuario_id"])
        return _token(u, _roles(conn, u["usuario_id"]))          # token nuevo: los anteriores quedan anulados


@router.post("/salir", summary="Cerrar sesión en todos los dispositivos")
def salir(usuario: Usuario = Depends(usuario_actual)):
    if usuario.credencial:
        with transaccion() as conn:
            conn.execute("UPDATE acceso.usuario SET version_sesion = version_sesion + 1 WHERE usuario_id = %s", (usuario.usuario_id,))
            _evento(conn, "SALIDA", usuario.usuario_id, actor=usuario.usuario_id)
    return {"estado": "SESION_CERRADA"}


# ------------------------------------------------------------------ administración de cuentas
ADMINISTRA = requiere_rol("ADMIN", "ENCARGADO")


def _puede_administrar(actor: Usuario, rol: str, tienda_id) -> None:
    if "ADMIN" in actor.roles:
        return
    if rol not in ROLES_DEL_ENCARGADO:
        raise ErrorNegocio("NO_AUTORIZADO", "El encargado solo administra pickers y supervisores")
    if tienda_id is None or actor.tienda_id is None or int(tienda_id) != int(actor.tienda_id):
        raise ErrorNegocio("NO_AUTORIZADO", f"El encargado solo administra cuentas de la tienda {actor.tienda_id}")


def _cuenta_objetivo(conn, actor: Usuario, usuario_id: str) -> dict:
    try:
        import uuid
        usuario_id = str(uuid.UUID(usuario_id))
    except ValueError as exc:
        raise ErrorNegocio("NO_ENCONTRADO", "Cuenta inexistente") from exc
    u = conn.execute("SELECT usuario_id, nombre, correo, tienda_id, activo FROM acceso.usuario WHERE usuario_id = %s FOR UPDATE",
                     (usuario_id,)).fetchone()
    if u is None:
        raise ErrorNegocio("NO_ENCONTRADO", "Cuenta inexistente")
    if str(u["usuario_id"]) == str(actor.usuario_id):
        raise ErrorNegocio("CUENTA_PROPIA", "No puedes administrar tu propia cuenta")
    for rol in _roles(conn, u["usuario_id"]):
        _puede_administrar(actor, rol, u["tienda_id"])
    return u


@router.get("/usuarios", summary="Cuentas del personal (el encargado ve las de su tienda)")
def listar(actor: Usuario = Depends(ADMINISTRA)):
    filtro, args = ("", ()) if "ADMIN" in actor.roles else ("WHERE u.tienda_id = %s", (actor.tienda_id,))
    with transaccion() as conn:
        return {"usuarios": conn.execute(
            f"""SELECT u.usuario_id, u.nombre, u.correo, u.tienda_id, u.activo, u.debe_cambiar_clave, u.ultimo_acceso,
                       u.bloqueado_hasta > clock_timestamp() AS bloqueado,
                       COALESCE(array_agg(r.rol ORDER BY r.rol) FILTER (WHERE r.rol IS NOT NULL), '{{}}') AS roles
                  FROM acceso.usuario u LEFT JOIN acceso.usuario_rol r USING (usuario_id) {filtro}
                 GROUP BY u.usuario_id ORDER BY u.tienda_id NULLS FIRST, u.nombre""", args).fetchall()}


@router.post("/usuarios", status_code=201, summary="Alta de una cuenta con contraseña temporal (se muestra una sola vez)")
def alta(a: Alta, actor: Usuario = Depends(ADMINISTRA)):
    if a.rol in ROLES_DE_TIENDA and a.tienda_id is None:
        raise ErrorNegocio("TIENDA_REQUERIDA", "Pickers, supervisores y encargados deben pertenecer a una tienda")
    tienda = a.tienda_id if a.rol in ROLES_DE_TIENDA else None
    _puede_administrar(actor, a.rol, tienda)
    temporal = claves.temporal()
    with transaccion() as conn:
        r = crear_cuenta(conn, a.nombre, a.correo, a.rol, tienda, claves.generar_hash(temporal), actor.usuario_id)
    return {**r, "clave_temporal": temporal,
            "aviso": "Entrega esta contraseña en persona. Se pedirá cambiarla en el primer acceso y no se volverá a mostrar."}


def crear_cuenta(conn, nombre: str, correo: str, rol: str, tienda_id, hash_clave: str, actor) -> dict:
    correo = correo.strip().lower()
    if tienda_id is not None and not conn.execute("SELECT 1 FROM inventario.dark_store WHERE tienda_id = %s", (tienda_id,)).fetchone():
        raise ErrorNegocio("NO_ENCONTRADO", f"No existe la tienda {tienda_id}")
    if conn.execute("SELECT 1 FROM acceso.usuario WHERE correo = %s", (correo,)).fetchone():
        raise ErrorNegocio("CORREO_EN_USO", "Ya existe una cuenta con ese correo")
    u = conn.execute("""INSERT INTO acceso.usuario (correo, nombre, hash_clave, tienda_id, creado_por)
                        VALUES (%s, %s, %s, %s, %s) RETURNING usuario_id, nombre, correo, tienda_id""",
                     (correo, nombre.strip(), hash_clave, tienda_id, actor)).fetchone()
    conn.execute("INSERT INTO acceso.usuario_rol (usuario_id, rol) VALUES (%s, %s)", (u["usuario_id"], rol))
    _evento(conn, "ALTA", u["usuario_id"], correo, actor, f"rol {rol}" + (f", tienda {tienda_id}" if tienda_id else ""))
    return {**u, "roles": [rol]}


@router.post("/usuarios/{usuario_id}/restablecer", summary="Nueva contraseña temporal; anula las sesiones abiertas")
def restablecer(usuario_id: str, actor: Usuario = Depends(ADMINISTRA)):
    temporal = claves.temporal()
    with transaccion() as conn:
        u = _cuenta_objetivo(conn, actor, usuario_id)
        conn.execute("""UPDATE acceso.usuario SET hash_clave = %s, debe_cambiar_clave = true, intentos_fallidos = 0,
                               bloqueado_hasta = NULL, version_sesion = version_sesion + 1 WHERE usuario_id = %s""",
                     (claves.generar_hash(temporal), u["usuario_id"]))
        _evento(conn, "RESTABLECER", u["usuario_id"], u["correo"], actor.usuario_id)
    return {"usuario_id": str(u["usuario_id"]), "nombre": u["nombre"], "correo": u["correo"], "clave_temporal": temporal,
            "aviso": "Entrega esta contraseña en persona; no se volverá a mostrar."}


@router.post("/usuarios/{usuario_id}/baja", summary="Desactivar una cuenta; anula sus sesiones de inmediato")
def baja(usuario_id: str, actor: Usuario = Depends(ADMINISTRA)):
    return _activar(usuario_id, actor, False)


@router.post("/usuarios/{usuario_id}/reactivar", summary="Reactivar una cuenta dada de baja")
def reactivar(usuario_id: str, actor: Usuario = Depends(ADMINISTRA)):
    return _activar(usuario_id, actor, True)


def _activar(usuario_id: str, actor: Usuario, activo: bool):
    with transaccion() as conn:
        u = _cuenta_objetivo(conn, actor, usuario_id)
        conn.execute("UPDATE acceso.usuario SET activo = %s, version_sesion = version_sesion + 1 WHERE usuario_id = %s",
                     (activo, u["usuario_id"]))
        _evento(conn, "REACTIVAR" if activo else "BAJA", u["usuario_id"], u["correo"], actor.usuario_id)
    return {"usuario_id": str(u["usuario_id"]), "activo": activo}


@router.get("/usuarios/{usuario_id}/eventos", summary="Bitácora de acceso de una cuenta administrada")
def eventos(usuario_id: str, actor: Usuario = Depends(ADMINISTRA)):
    with transaccion() as conn:
        u = _cuenta_objetivo(conn, actor, usuario_id)
        return {"eventos": conn.execute(
            """SELECT tipo, detalle, actor, creado_en FROM acceso.evento_acceso WHERE usuario_id = %s
                ORDER BY evento_id DESC LIMIT 100""", (u["usuario_id"],)).fetchall()}
