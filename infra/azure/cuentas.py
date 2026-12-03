"""Alta de cuentas del personal desde Cloud Shell, con la API de core y una sesión de ADMIN o ENCARGADO.
Pide el correo y la contraseña de quien da de alta (la contraseña no se muestra ni se guarda).
Imprime la contraseña temporal de cada cuenta nueva una sola vez; la persona la cambia en su primer acceso."""
import argparse, getpass, json, os, sys, urllib.error, urllib.request

DEMO = [  # cuentas de la demostración (correos inventados: el sistema no envía correos)
    ("Rosa", "rosa@expressya.test", "ENCARGADO", 5),
    ("Marta", "marta@expressya.test", "SUPERVISOR", 5),
    ("Luis", "luis@expressya.test", "PICKER", 5),
    ("Pedro", "pedro@expressya.test", "PICKER", 4),
    ("Auditoría", "auditoria@expressya.test", "AUDITOR", None),
]


def llamar(url, ruta, cuerpo, token=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = token
    req = urllib.request.Request(url + ruta, data=json.dumps(cuerpo).encode(), headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", required=True)
    p.add_argument("--demo", action="store_true", help="crea las cinco cuentas de la demostración")
    p.add_argument("nombre", nargs="?")
    p.add_argument("correo", nargs="?")
    p.add_argument("rol", nargs="?", type=str.upper)
    p.add_argument("tienda", nargs="?", type=int)
    a = p.parse_args()
    if a.demo:
        cuentas = DEMO
    elif a.nombre and a.correo and a.rol:
        cuentas = [(a.nombre, a.correo, a.rol, a.tienda)]
    else:
        p.error('indica --demo o: "Nombre" correo ROL [tienda]')

    quien = os.environ.get("ADMIN_CORREO") or input("Tu correo (ADMIN o ENCARGADO): ").strip()
    clave = getpass.getpass("Tu contraseña (no se muestra): ")
    s, d = llamar(a.url, "/v1/acceso/sesion", {"correo": quien, "clave": clave})
    if s != 200:
        sys.exit("No se pudo iniciar sesión: correo o contraseña incorrectos, o cuenta bloqueada 15 minutos.")
    token = d["token"]

    print()
    for nombre, correo, rol, tienda in cuentas:
        s, d = llamar(a.url, "/v1/acceso/usuarios", {"nombre": nombre, "correo": correo, "rol": rol, "tienda_id": tienda}, token)
        lugar = f"tienda {tienda}" if tienda else "todas las tiendas"
        if s == 201:
            print(f"  ✔ {nombre:<10} {rol:<11} {lugar:<17} {correo:<28} contraseña temporal: {d['clave_temporal']}")
        elif d.get("code") == "CAMBIO_DE_CLAVE_REQUERIDO":
            sys.exit("Primero cambia tu contraseña temporal en /app → Personal de tienda, y vuelve a correr este comando.")
        elif d.get("code") == "CORREO_EN_USO":
            print(f"  · {nombre:<10} ya existe ({correo}); no se cambió.")
        else:
            print(f"  ✘ {nombre:<10} {d.get('detail') or d.get('code') or s}")
    print("\nCada persona entra en /app → Personal de tienda con su correo y la contraseña temporal, y la cambia.")
    print("Estas contraseñas no se vuelven a mostrar; si se pierden, el ADMIN o el encargado las restablece en «Personal y credenciales».")


if __name__ == "__main__":
    main()
