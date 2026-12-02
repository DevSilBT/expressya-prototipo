"""C0 · Autenticación (JWT HS256 emitido por el módulo de acceso) y autorización por rol (matriz §26.2 de S2)."""
import hmac
import logging
import time
import uuid

import jwt
from fastapi import Depends, Header, Request

from .config import ajustes
from .errores import ErrorNegocio


_log = logging.getLogger("http")


class Usuario:
    def __init__(self, usuario_id: str, roles: list[str], tienda_id: int | None, nombre: str | None = None,
                 credencial: bool = False):
        self.usuario_id, self.roles, self.tienda_id = usuario_id, roles, tienda_id
        self.nombre, self.credencial = nombre, credencial


# Roles ligados a una sola Dark Store: solo operan en la tienda de su cuenta.
ROLES_DE_TIENDA = {"PICKER", "SUPERVISOR", "ENCARGADO"}
# Con contraseña temporal solo se permite consultar la cuenta, cambiar la contraseña y salir.
_RUTAS_CON_CLAVE_TEMPORAL = {"/v1/acceso/yo", "/v1/acceso/clave", "/v1/acceso/salir"}


def es_produccion() -> bool:
    return ajustes.ambiente.lower() in ("produccion", "producción", "prod")


def usuario_actual(request: Request, authorization: str = Header(default="")) -> Usuario:
    if not authorization.startswith("Bearer "):
        raise ErrorNegocio("NO_AUTENTICADO", "Falta el token Bearer")
    try:
        datos = jwt.decode(authorization[7:], ajustes.jwt_secreto, algorithms=["HS256"])
    except jwt.PyJWTError as e:
        raise ErrorNegocio("NO_AUTENTICADO", str(e)) from e
    if datos.get("demo") and es_produccion():
        raise ErrorNegocio("NO_AUTENTICADO", "Las sesiones de demostración no son válidas en producción")
    if datos.get("cred"):
        # Cuenta con credenciales: se comprueba en cada solicitud que siga activa y que el token no haya sido anulado
        # (baja, restablecimiento o cambio de contraseña incrementan version_sesion).
        from .db import pool
        with pool.connection() as conn:
            fila = conn.execute("SELECT activo, version_sesion, debe_cambiar_clave FROM acceso.usuario WHERE usuario_id = %s",
                                (datos["sub"],)).fetchone()
        if not fila or not fila["activo"] or fila["version_sesion"] != datos.get("ver"):
            raise ErrorNegocio("NO_AUTENTICADO", "La sesión ya no es válida; vuelve a iniciar sesión")
        if fila["debe_cambiar_clave"] and request.url.path not in _RUTAS_CON_CLAVE_TEMPORAL:
            raise ErrorNegocio("CAMBIO_DE_CLAVE_REQUERIDO", "Cambia tu contraseña temporal antes de continuar")
    return Usuario(datos["sub"], datos.get("roles", []), datos.get("tienda_id"), datos.get("nombre"), bool(datos.get("cred")))


def requiere_rol(*roles: str):
    def dependencia(usuario: Usuario = Depends(usuario_actual)) -> Usuario:
        if not set(roles) & set(usuario.roles):
            raise ErrorNegocio("NO_AUTORIZADO", f"Se requiere uno de los roles {roles}")
        return usuario
    return dependencia


def exigir_tienda(usuario: Usuario, tienda_id: int | None) -> None:
    """El personal de una tienda (picker, supervisor, encargado) solo opera su propia tienda. Auditor, Atención y
    administración no están ligados a una tienda."""
    if tienda_id is None or usuario.tienda_id is None or not (set(usuario.roles) & ROLES_DE_TIENDA):
        return
    if int(usuario.tienda_id) != int(tienda_id):
        raise ErrorNegocio("NO_AUTORIZADO", f"Tu cuenta pertenece a la tienda {usuario.tienda_id}")


def requiere_servicio(x_servicio_token: str = Header(default="")) -> str:
    """Llamadas internas pagos -> core. Comparación en tiempo constante."""
    if not hmac.compare_digest(x_servicio_token, ajustes.token_servicio):
        raise ErrorNegocio("NO_AUTORIZADO", "Token de servicio inválido")
    return "SERVICIO_PAGOS"


async def middleware_correlacion(request: Request, call_next):
    """Asigna o propaga X-Correlation-Id (RNF07) y lo devuelve en la respuesta."""
    corr = request.headers.get("X-Correlation-Id") or str(uuid.uuid4())
    request.state.correlacion_id = corr
    t0 = time.perf_counter()
    respuesta = await call_next(request)
    ms = (time.perf_counter() - t0) * 1000
    respuesta.headers["X-Correlation-Id"] = corr
    # Tiempo dentro del servidor: el total que mide el cliente menos este valor = red + arranque en frío + TLS
    respuesta.headers["Server-Timing"] = f"app;dur={ms:.1f}"
    _log.info("solicitud metodo=%s ruta=%s estado=%s ms=%.1f corr=%s", request.method, request.url.path,
              respuesta.status_code, ms, corr)
    return respuesta
