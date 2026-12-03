"""API de M5 · Operación (C3). Roles según la matriz del Anexo B §26.2; la separación de funciones la impone la base."""
from typing import Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, Field

from ..db import transaccion
from ..pedidos.api import _clave, _verificar_dueno
from ..pedidos import servicio as pedidos
from ..seguridad import ROLES_DE_TIENDA, Usuario, exigir_tienda, requiere_rol
from . import servicio

router = APIRouter(prefix="/v1", tags=["Operación (M5) · C3"])
OPERACION = ("PICKER", "SUPERVISOR", "ENCARGADO")


_TIENDA_DE = {
    "pedido": "SELECT tienda_id FROM pedidos.pedido WHERE pedido_id = %s",
    "linea": "SELECT p.tienda_id FROM pedidos.linea_pedido l JOIN pedidos.pedido p USING (pedido_id) WHERE l.linea_id = %s",
    "faltante": """SELECT p.tienda_id FROM operacion.reporte_faltante f JOIN pedidos.linea_pedido l USING (linea_id)
                     JOIN pedidos.pedido p USING (pedido_id) WHERE f.faltante_id = %s""",
    "ajuste": "SELECT tienda_id FROM operacion.ajuste_inventario WHERE ajuste_inv_id = %s",
}


def _misma_tienda(usuario: Usuario, tipo: str, ident: str) -> None:
    """Personal de tienda: el objeto (pedido, línea, faltante o ajuste) debe ser de su tienda. Si el identificador no es
    válido o no existe, la operación responde como siempre (404/422) dentro del servicio."""
    if usuario.tienda_id is None or not (set(usuario.roles) & ROLES_DE_TIENDA):
        return
    import uuid
    try:
        ident = str(uuid.UUID(str(ident)))
    except ValueError:
        return
    with transaccion() as conn:
        fila = conn.execute(_TIENDA_DE[tipo], (ident,)).fetchone()
    if fila:
        exigir_tienda(usuario, fila["tienda_id"])


class Surtido(BaseModel):
    cantidad: int = Field(gt=0, le=99)


class Faltante(BaseModel):
    encontradas: int = Field(ge=0, le=99)
    faltantes: int = Field(gt=0, le=99)
    motivo: Literal["NO_ENCONTRADO", "DANADO_EN_ANAQUEL", "CADUCADO", "UBICACION_INCORRECTA", "OTRO"]
    descripcion: str | None = Field(default=None, max_length=500)


class SurtidoVerificado(BaseModel):
    encontradas: int = Field(ge=0, le=99)
    motivo: Literal["NO_ENCONTRADO", "DANADO_EN_ANAQUEL", "CADUCADO", "UBICACION_INCORRECTA", "OTRO"] | None = None
    descripcion: str | None = Field(default=None, max_length=500)


class Validacion(BaseModel):
    valido: bool
    evidencia: str = Field(min_length=3, max_length=1000)


class Conteo(BaseModel):
    cantidad_fisica: int = Field(ge=0, le=100000)


class Autorizacion(BaseModel):
    aprobar: bool
    evidencia: str = Field(min_length=3, max_length=1000)


@router.post("/pedidos/{pedido_id}/preparacion", summary="API-OPS-01 IniciarPreparacion (PAGADO → EN_PREPARACION)")
def iniciar_preparacion(pedido_id: str, request: Request, usuario: Usuario = Depends(requiere_rol(*OPERACION))):
    _misma_tienda(usuario, "pedido", pedido_id)
    return servicio.iniciar_preparacion(pedido_id, usuario.usuario_id, request.state.correlacion_id)


@router.post("/lineas/{linea_id}/surtido", summary="API-OPS-02 SurtirLinea (descuenta vendible y comprometido, ADR-02)")
def surtir(linea_id: str, cuerpo: Surtido, request: Request, idempotency_key: str = Header(...),
           usuario: Usuario = Depends(requiere_rol("PICKER"))):
    _misma_tienda(usuario, "linea", linea_id)
    return servicio.surtir(linea_id, cuerpo.cantidad, usuario.usuario_id, _clave(idempotency_key), request.state.correlacion_id)


@router.post("/lineas/{linea_id}/surtido-verificado",
             summary="API-OPS-07 RegistrarSurtido (encontré N de las pendientes: surte N y reporta la diferencia como faltante)")
def surtido_verificado(linea_id: str, cuerpo: SurtidoVerificado, request: Request, idempotency_key: str = Header(...),
                       usuario: Usuario = Depends(requiere_rol("PICKER"))):
    _misma_tienda(usuario, "linea", linea_id)
    return servicio.registrar_surtido(linea_id, cuerpo.encontradas, cuerpo.motivo, cuerpo.descripcion, usuario.usuario_id,
                                      _clave(idempotency_key), request.state.correlacion_id)


@router.post("/lineas/{linea_id}/faltantes", status_code=201, summary="API-OPS-03 ReportarFaltante (bloquea la venta del SKU)")
def reportar_faltante(linea_id: str, cuerpo: Faltante, request: Request, idempotency_key: str = Header(...),
                      usuario: Usuario = Depends(requiere_rol("PICKER"))):
    _misma_tienda(usuario, "linea", linea_id)
    return servicio.reportar_faltante(linea_id, cuerpo.encontradas, cuerpo.faltantes, cuerpo.motivo, cuerpo.descripcion,
                                      usuario.usuario_id, _clave(idempotency_key), request.state.correlacion_id)


@router.post("/faltantes/{faltante_id}/validacion",
             summary="API-OPS-04 ValidarFaltante (supervisor ≠ picker; cancelación parcial y reembolso de la mercancía)")
def validar_faltante(faltante_id: str, cuerpo: Validacion, request: Request, idempotency_key: str = Header(...),
                     usuario: Usuario = Depends(requiere_rol("SUPERVISOR"))):
    _misma_tienda(usuario, "faltante", faltante_id)
    return servicio.validar_faltante(faltante_id, usuario.usuario_id, cuerpo.valido, cuerpo.evidencia,
                                     _clave(idempotency_key), request.state.correlacion_id)


@router.post("/tiendas/{tienda_id}/existencias/{sku}/conteos", status_code=201,
             summary="API-OPS-05 RegistrarConteo (diferencia → discrepancia, SKU bloqueado y ajuste por autorizar)")
def registrar_conteo(tienda_id: int, sku: str, cuerpo: Conteo, request: Request, idempotency_key: str = Header(...),
                     usuario: Usuario = Depends(requiere_rol(*OPERACION))):
    exigir_tienda(usuario, tienda_id)
    return servicio.registrar_conteo(tienda_id, sku, cuerpo.cantidad_fisica, usuario.usuario_id, _clave(idempotency_key),
                                     request.state.correlacion_id)


@router.post("/ajustes-inventario/{ajuste_id}/autorizacion", summary="API-OPS-06 AutorizarAjuste (autorizador ≠ solicitante)")
def autorizar_ajuste(ajuste_id: str, cuerpo: Autorizacion, request: Request, idempotency_key: str = Header(...),
                     usuario: Usuario = Depends(requiere_rol("SUPERVISOR", "ENCARGADO"))):
    _misma_tienda(usuario, "ajuste", ajuste_id)
    return servicio.autorizar_ajuste(ajuste_id, usuario.usuario_id, cuerpo.aprobar, cuerpo.evidencia,
                                     _clave(idempotency_key), request.state.correlacion_id)


@router.get("/existencias", summary="Existencias por Dark Store y SKU (solo lectura; matriz §26.2 «Consultar historial y tablero»)")
def existencias(tienda_id: int | None = Query(None, ge=1, le=99),
                usuario: Usuario = Depends(requiere_rol("AUDITOR", "SUPERVISOR", "ENCARGADO"))):
    """El auditor consulta las cinco tiendas o una; supervisor y encargado, solo la suya (sin tienda_id = la suya).
    No modifica nada: los cambios de inventario siguen por conteo → ajuste → autorización de otra persona (RF17, RN12)."""
    if "AUDITOR" not in usuario.roles:
        tienda_id = tienda_id or (int(usuario.tienda_id) if usuario.tienda_id is not None else None)
        if tienda_id is None:
            raise servicio.ErrorNegocio("NO_AUTORIZADO", "Tu cuenta no pertenece a una tienda")
        exigir_tienda(usuario, tienda_id)
    return servicio.existencias(tienda_id)


@router.get("/tiendas/{tienda_id}/existencias/{sku}/historial",
            summary="API-INV-12 HistorialExistencia (quién, qué, cuándo, por qué y pedido afectado)")
def historial_existencia(tienda_id: int, sku: str, limite: int = Query(200, ge=1, le=1000),
                         usuario: Usuario = Depends(requiere_rol("AUDITOR", "SUPERVISOR", "ENCARGADO"))):
    exigir_tienda(usuario, tienda_id)
    return servicio.historial_existencia(tienda_id, sku, limite)


@router.get("/pedidos/{pedido_id}/historial", summary="API-TRZ-01 HistorialPedido (impacto del inventario en el pedido)")
def historial_pedido(pedido_id: str, usuario: Usuario = Depends(requiere_rol("CLIENTE", "ATENCION", "SUPERVISOR", "AUDITOR"))):
    with transaccion() as conn:
        _verificar_dueno(conn, pedido_id, usuario)
        return {**pedidos.consultar(conn, pedido_id), **servicio.historial_pedido(conn, pedido_id)}


# ---------------------------------------------------------------- consultas para la interfaz (bandejas de trabajo)
@router.get("/tiendas/{tienda_id}/pedidos", summary="Bandeja del picker: pedidos pagados o en preparación de la tienda")
def pedidos_de_tienda(tienda_id: int, estado: list[str] = Query(["PAGADO", "EN_PREPARACION"]),
                      usuario: Usuario = Depends(requiere_rol(*OPERACION, "AUDITOR"))):
    exigir_tienda(usuario, tienda_id)
    with transaccion() as conn:
        return {"pedidos": conn.execute(
            """SELECT p.pedido_id, p.estado, p.hora_confirmacion, p.creado_en, p.total, p.codigo_postal, p.tienda_id,
                      count(l.*) AS lineas, sum(l.cantidad_pedida) AS unidades_pedidas,
                      sum(l.cantidad_pedida - l.cantidad_surtida - l.cantidad_cancelada) AS unidades_pendientes,
                      COALESCE(sum((SELECT sum(f.faltantes) FROM operacion.reporte_faltante f
                                     WHERE f.linea_id = l.linea_id AND f.estado = 'POR_VALIDAR')), 0) AS unidades_por_validar
                 FROM pedidos.pedido p JOIN pedidos.linea_pedido l USING (pedido_id)
                WHERE p.tienda_id = %s AND p.estado = ANY(%s)
                GROUP BY p.pedido_id ORDER BY p.hora_confirmacion NULLS LAST, p.creado_en LIMIT 50""",
            (tienda_id, estado)).fetchall()}


@router.get("/tiendas/{tienda_id}/faltantes", summary="Bandeja del supervisor: faltantes por validar")
def faltantes_de_tienda(tienda_id: int, usuario: Usuario = Depends(requiere_rol("SUPERVISOR", "ENCARGADO", "AUDITOR"))):
    exigir_tienda(usuario, tienda_id)
    with transaccion() as conn:
        return {"faltantes": conn.execute(
            """SELECT f.faltante_id, f.estado, f.motivo, f.encontradas, f.faltantes, f.descripcion AS descripcion_faltante,
                      f.picker_id, f.creado_en, l.sku, COALESCE(pr.descripcion, l.sku) AS descripcion, l.pedido_id
                 FROM operacion.reporte_faltante f JOIN pedidos.linea_pedido l USING (linea_id)
                 JOIN pedidos.pedido p USING (pedido_id) LEFT JOIN catalogo.producto pr ON pr.sku = l.sku
                WHERE p.tienda_id = %s AND f.estado = 'POR_VALIDAR' ORDER BY f.creado_en""", (tienda_id,)).fetchall()}


@router.get("/tiendas/{tienda_id}/ajustes-inventario", summary="Bandeja del supervisor: ajustes por autorizar")
def ajustes_de_tienda(tienda_id: int, usuario: Usuario = Depends(requiere_rol("SUPERVISOR", "ENCARGADO", "AUDITOR"))):
    exigir_tienda(usuario, tienda_id)
    with transaccion() as conn:
        return {"ajustes": conn.execute(
            """SELECT a.ajuste_inv_id AS ajuste_id, a.sku, a.tipo, a.cantidad, a.motivo, a.solicitante_id, a.creado_en,
                      d.cantidad_logica, d.cantidad_fisica
                 FROM operacion.ajuste_inventario a LEFT JOIN inventario.discrepancia d USING (discrepancia_id)
                WHERE a.tienda_id = %s AND a.estado = 'PENDIENTE_AUTORIZACION' ORDER BY a.creado_en""",
            (tienda_id,)).fetchall()}


@router.get("/clientes/me/pedidos", summary="Mis pedidos (cliente)")
def mis_pedidos(usuario: Usuario = Depends(requiere_rol("CLIENTE"))):
    with transaccion() as conn:
        return {"pedidos": conn.execute(
            """SELECT pedido_id, estado, tienda_id, total, creado_en, actualizado_en FROM pedidos.pedido
                WHERE cliente_id = %s ORDER BY creado_en DESC LIMIT 30""", (servicio._uuid(usuario.usuario_id),)).fetchall()}


@router.get("/tiendas/{tienda_id}/pedidos/{pedido_id}", summary="Detalle del pedido para el personal de la tienda")
def pedido_de_tienda(tienda_id: int, pedido_id: str, usuario: Usuario = Depends(requiere_rol(*OPERACION, "AUDITOR"))):
    exigir_tienda(usuario, tienda_id)
    with transaccion() as conn:
        p = pedidos.consultar(conn, servicio._uuid(pedido_id, "pedido_id"))
        if p["tienda_id"] != tienda_id:
            raise servicio.ErrorNegocio("NO_ENCONTRADO", "El pedido no pertenece a esta tienda")
        p.update(servicio.detalle_para_tienda(conn, p["pedido_id"]))
        p["faltantes_por_validar"] = conn.execute(
            """SELECT f.faltante_id, l.sku, f.faltantes FROM operacion.reporte_faltante f JOIN pedidos.linea_pedido l USING (linea_id)
                WHERE l.pedido_id = %s AND f.estado = 'POR_VALIDAR'""", (pedido_id,)).fetchall()
        return p
