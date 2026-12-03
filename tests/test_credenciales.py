"""C0 · Credenciales del personal: alta, primer acceso con contraseña temporal, bloqueo, tienda propia y baja."""
import os
import uuid

import psycopg
from fastapi.testclient import TestClient

from app.acceso import alta, claves
from app.config import ajustes
from app.main import app

cliente = TestClient(app)
CLAVE_ADMIN = "Admin-prueba-2026"


def correo(prefijo: str) -> str:
    return f"{prefijo}.{uuid.uuid4().hex[:8]}@expressya.test"


def entrar(c: str, clave: str):
    return cliente.post("/v1/acceso/sesion", json={"correo": c, "clave": clave})


def auth(r) -> dict:
    assert r.status_code == 200, r.text
    return {"Authorization": r.json()["token"]}


def admin() -> dict:
    c = correo("admin")
    os.environ["CLAVE_ADMIN_PRUEBA"] = CLAVE_ADMIN
    assert alta.main(["--nombre", "Administración", "--correo", c, "--rol", "ADMIN", "--clave-desde-entorno", "CLAVE_ADMIN_PRUEBA"]) == 0
    return auth(entrar(c, CLAVE_ADMIN))


def cuenta(quien: dict, rol: str, tienda: int | None, nombre="Persona de prueba") -> tuple[str, str, str]:
    c = correo(rol.lower())
    r = cliente.post("/v1/acceso/usuarios", headers=quien, json={"nombre": nombre, "correo": c, "rol": rol, "tienda_id": tienda})
    assert r.status_code == 201, r.text
    return c, r.json()["clave_temporal"], r.json()["usuario_id"]


def primer_acceso(c: str, temporal: str, nueva: str) -> dict:
    t = auth(entrar(c, temporal))
    r = cliente.post("/v1/acceso/clave", headers=t, json={"actual": temporal, "nueva": nueva})
    assert r.status_code == 200, r.text
    assert r.json()["debe_cambiar_clave"] is False
    return {"Authorization": r.json()["token"]}


def test_contrasena_se_guarda_como_hash():
    h = claves.generar_hash("Picker-2026")
    assert h.startswith("scrypt$") and "Picker-2026" not in h
    assert claves.verificar("Picker-2026", h) and not claves.verificar("picker-2026", h)
    assert claves.problemas("corta1") and claves.problemas("sinnumerosaqui") and claves.problemas("1234567890")
    t = claves.temporal()
    assert len(t) == 12 and claves.problemas(t) is None


def test_admin_inicial_por_variables_de_entorno(monkeypatch):
    """Primer arranque en Azure: crea un solo ADMIN con contraseña temporal; si ya existe, no hace nada."""
    c = correo("primer-admin")
    monkeypatch.setenv("ADMIN_INICIAL_CORREO", c)
    monkeypatch.setenv("ADMIN_INICIAL_CLAVE", "Temporal-Inicial-1")
    with psycopg.connect(ajustes.database_url) as conn:
        habia = conn.execute("SELECT count(*) FROM acceso.usuario_rol WHERE rol = 'ADMIN'").fetchone()[0]
    assert alta.admin_inicial() == (None if habia else c)
    assert alta.admin_inicial() is None                                             # idempotente
    if not habia:
        t = auth(entrar(c, "Temporal-Inicial-1"))
        assert cliente.get("/v1/acceso/yo", headers=t).json()["debe_cambiar_clave"] is True
        assert cliente.get("/v1/acceso/usuarios", headers=t).json()["code"] == "CAMBIO_DE_CLAVE_REQUERIDO"


def test_primer_acceso_exige_cambiar_la_contrasena_temporal():
    adm = admin()
    c, temporal, _ = cuenta(adm, "ENCARGADO", 5, "Rosa Encargada")
    t = auth(entrar(c, temporal))
    assert cliente.get("/v1/acceso/yo", headers=t).json()["debe_cambiar_clave"] is True
    r = cliente.get("/v1/tiendas/5/pedidos", headers=t)
    assert r.status_code == 403 and r.json()["code"] == "CAMBIO_DE_CLAVE_REQUERIDO"
    r = cliente.post("/v1/acceso/clave", headers=t, json={"actual": temporal, "nueva": "corta"})
    assert r.status_code == 422 and r.json()["code"] == "CLAVE_DEBIL"
    r = cliente.post("/v1/acceso/clave", headers=t, json={"actual": "otra-cosa-1", "nueva": "Encargada-2026"})
    assert r.status_code == 401
    nuevo = {"Authorization": cliente.post("/v1/acceso/clave", headers=t, json={"actual": temporal, "nueva": "Encargada-2026"}).json()["token"]}
    assert cliente.get("/v1/acceso/yo", headers=t).status_code == 401              # el token anterior quedó anulado
    assert cliente.get("/v1/tiendas/5/pedidos", headers=nuevo).status_code == 200
    assert entrar(c, temporal).status_code == 401 and entrar(c, "Encargada-2026").status_code == 200


def test_encargado_solo_administra_pickers_y_supervisores_de_su_tienda():
    adm = admin()
    c, temporal, _ = cuenta(adm, "ENCARGADO", 5)
    enc = primer_acceso(c, temporal, "Encargado-5-2026")
    cuenta(enc, "PICKER", 5, "Luis Picker")
    cuenta(enc, "SUPERVISOR", 5, "Marta Supervisora")
    r = cliente.post("/v1/acceso/usuarios", headers=enc, json={"nombre": "Otro", "correo": correo("x"), "rol": "PICKER", "tienda_id": 4})
    assert r.status_code == 403
    r = cliente.post("/v1/acceso/usuarios", headers=enc, json={"nombre": "Otro", "correo": correo("x"), "rol": "AUDITOR"})
    assert r.status_code == 403
    r = cliente.post("/v1/acceso/usuarios", headers=adm, json={"nombre": "Sin tienda", "correo": correo("x"), "rol": "PICKER"})
    assert r.status_code == 422 and r.json()["code"] == "TIENDA_REQUERIDA"
    lista = cliente.get("/v1/acceso/usuarios", headers=enc).json()["usuarios"]
    assert lista and all(u["tienda_id"] == 5 for u in lista)
    assert all("hash_clave" not in u for u in lista)
    duplicado = cliente.post("/v1/acceso/usuarios", headers=adm, json={"nombre": "Rosa", "correo": c, "rol": "ENCARGADO", "tienda_id": 5})
    assert duplicado.status_code == 409


def test_picker_opera_solo_su_tienda_y_la_baja_anula_su_sesion():
    adm = admin()
    c, temporal, uid = cuenta(adm, "PICKER", 5, "Luis Picker")
    pk = primer_acceso(c, temporal, "Picker-5-2026")
    yo = cliente.get("/v1/acceso/yo", headers=pk).json()
    assert yo["roles"] == ["PICKER"] and yo["tienda_id"] == 5 and yo["nombre"] == "Luis Picker"
    assert cliente.get("/v1/tiendas/5/pedidos", headers=pk).status_code == 200
    r = cliente.get("/v1/tiendas/4/pedidos", headers=pk)
    assert r.status_code == 403 and "tienda 5" in r.json()["detail"]
    assert cliente.get("/v1/acceso/usuarios", headers=pk).status_code == 403    # un picker no administra cuentas
    assert cliente.post(f"/v1/acceso/usuarios/{uid}/baja", headers=adm).json()["activo"] is False
    assert cliente.get("/v1/tiendas/5/pedidos", headers=pk).status_code == 401
    assert entrar(c, "Picker-5-2026").status_code == 401
    cliente.post(f"/v1/acceso/usuarios/{uid}/reactivar", headers=adm)
    assert cliente.get("/v1/tiendas/5/pedidos", headers=pk).status_code == 401  # hay que volver a entrar
    assert entrar(c, "Picker-5-2026").status_code == 200
    r = cliente.post(f"/v1/acceso/usuarios/{uid}/restablecer", headers=adm)
    assert r.status_code == 200 and entrar(c, "Picker-5-2026").status_code == 401
    assert entrar(c, r.json()["clave_temporal"]).json()["debe_cambiar_clave"] is True
    tipos = [e["tipo"] for e in cliente.get(f"/v1/acceso/usuarios/{uid}/eventos", headers=adm).json()["eventos"]]
    assert {"ALTA", "INICIO_OK", "BAJA", "REACTIVAR", "RESTABLECER", "CAMBIO_CLAVE", "INICIO_FALLIDO"} <= set(tipos)


def test_cinco_intentos_fallidos_bloquean_la_cuenta():
    adm = admin()
    c, temporal, uid = cuenta(adm, "SUPERVISOR", 5)
    for _ in range(5):
        assert entrar(c, "incorrecta-1").status_code == 401
    r = entrar(c, temporal)
    assert r.status_code == 401                                                     # bloqueada aunque la contraseña sea correcta
    assert r.json()["detail"] == entrar(correo("nadie"), "x").json()["detail"]      # mismo mensaje: no revela si existe
    with psycopg.connect(ajustes.database_url) as conn:
        assert conn.execute("SELECT count(*) FROM acceso.evento_acceso WHERE usuario_id = %s AND tipo = 'BLOQUEO'", (uid,)).fetchone()[0] == 1
        conn.execute("UPDATE acceso.usuario SET bloqueado_hasta = clock_timestamp() - interval '1 minute' WHERE usuario_id = %s", (uid,))
    assert entrar(c, temporal).status_code == 200


def test_nadie_administra_su_propia_cuenta_ni_quedan_sesiones_demo_en_produccion(monkeypatch):
    adm = admin()
    yo = cliente.get("/v1/acceso/yo", headers=adm).json()
    assert cliente.post(f"/v1/acceso/usuarios/{yo['usuario_id']}/baja", headers=adm).status_code == 409
    demo = {"Authorization": cliente.post("/v1/demo/sesion", json={"nombre": "Luis", "rol": "PICKER", "tienda_id": 5}).json()["token"]}
    assert cliente.get("/v1/acceso/configuracion").json()["demostracion"] is True
    monkeypatch.setattr(ajustes, "ambiente", "produccion")
    assert cliente.get("/v1/acceso/configuracion").json()["demostracion"] is False
    assert cliente.get("/v1/tiendas/5/pedidos", headers=demo).status_code == 401
    assert cliente.get("/v1/tiendas/5/pedidos", headers=adm).status_code == 403   # ADMIN no opera la tienda
    assert cliente.get("/v1/acceso/usuarios", headers=adm).status_code == 200


def test_la_bitacora_muestra_el_nombre_de_la_cuenta():
    from app.db import transaccion
    from app.operacion import servicio
    adm = admin()
    _, _, uid = cuenta(adm, "PICKER", 3, "Paula Picker")
    with transaccion() as conn:
        n = servicio.nombres(conn, [uid])
    assert n[uid]["nombre"] == "Paula Picker" and n[uid]["rol"] == "PICKER" and n[uid]["tienda_id"] == 3


def test_supervisor_no_ve_pedidos_de_otra_tienda_y_el_auditor_si(pagos_falso):
    import uuid as _u
    adm = admin()
    ana = {"Authorization": cliente.post("/v1/demo/sesion", json={"nombre": "Ana", "rol": "CLIENTE"}).json()["token"]}
    r = cliente.post("/v1/pedidos", headers={**ana, "Idempotency-Key": f"K1-{_u.uuid4()}"},
                     json={"codigo_postal": "53200", "lineas": [{"sku": "SKU-A", "cantidad": 1}], "envio": 35, "propina": 0})
    assert r.status_code == 201 and r.json()["tienda_id"] == 3, r.text
    pid = r.json()["pedido_id"]
    c5, t5, _ = cuenta(adm, "SUPERVISOR", 5)
    c3, t3, _ = cuenta(adm, "SUPERVISOR", 3)
    ca, ta, _ = cuenta(adm, "AUDITOR", None)
    sup5, sup3, aud = primer_acceso(c5, t5, "Supervisor-5-2026"), primer_acceso(c3, t3, "Supervisor-3-2026"), primer_acceso(ca, ta, "Auditor-2026x")
    for ruta in (f"/v1/pedidos/{pid}", f"/v1/pedidos/{pid}/historial", f"/v1/pedidos/{pid}/bitacora?vista=personal"):
        assert cliente.get(ruta, headers=sup5).status_code == 404, ruta
        assert cliente.get(ruta, headers=sup3).status_code == 200, ruta
        assert cliente.get(ruta, headers=aud).status_code == 200, ruta
    for t in (1, 2, 3, 4, 5):
        assert cliente.get(f"/v1/tiendas/{t}/pedidos", headers=aud).status_code == 200


def test_existencias_auditor_ve_las_cinco_tiendas_y_supervisor_solo_la_suya():
    """Matriz §26.2 «Consultar historial y tablero»: auditor (todas), supervisor y encargado (su tienda). Solo lectura."""
    adm = admin()
    c5, t5, _ = cuenta(adm, "SUPERVISOR", 5)
    ca, ta, _ = cuenta(adm, "AUDITOR", None)
    cp, tp, _ = cuenta(adm, "PICKER", 5)
    sup5, aud = primer_acceso(c5, t5, "Supervisor-5-2026"), primer_acceso(ca, ta, "Auditor-2026x")
    pick = primer_acceso(cp, tp, "Picker-5-2026x")
    todas = cliente.get("/v1/existencias", headers=aud)
    assert todas.status_code == 200 and todas.json()["alcance"] == "TODAS", todas.text
    assert {f["tienda_id"] for f in todas.json()["existencias"]} == {1, 2, 3, 4, 5}
    f = todas.json()["existencias"][0]
    assert {"vendible", "reservado", "comprometido", "disponible", "estado", "descripcion", "tienda"} <= set(f)
    assert {f["tienda_id"] for f in cliente.get("/v1/existencias?tienda_id=2", headers=aud).json()["existencias"]} == {2}
    propia = cliente.get("/v1/existencias", headers=sup5)
    assert propia.status_code == 200 and {f["tienda_id"] for f in propia.json()["existencias"]} == {5}, propia.text
    assert cliente.get("/v1/existencias?tienda_id=3", headers=sup5).status_code == 403
    assert cliente.get("/v1/existencias", headers=pick).status_code == 403      # el picker no está en esa fila de la matriz
    assert cliente.get("/v1/existencias", headers=adm).status_code == 403       # ADMIN solo administra cuentas
    assert cliente.get("/v1/existencias").status_code == 401
    assert cliente.post("/v1/existencias", headers=aud).status_code == 405      # no hay forma de editar desde aquí
