"""Contraseñas del personal: hash scrypt con sal aleatoria (biblioteca estándar, sin dependencias nuevas).
Formato guardado: scrypt$<n>$<r>$<p>$<sal base64>$<hash base64>. Nunca se guarda ni se registra la contraseña en claro."""
import base64
import hashlib
import hmac
import secrets

N, R, P, LARGO = 2 ** 14, 8, 1, 32
MINIMO = 10
_ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"   # sin 0/O, 1/l/I para dictarla sin errores


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def generar_hash(clave: str) -> str:
    sal = secrets.token_bytes(16)
    h = hashlib.scrypt(clave.encode(), salt=sal, n=N, r=R, p=P, dklen=LARGO)
    return f"scrypt${N}${R}${P}${_b64(sal)}${_b64(h)}"


def verificar(clave: str, guardado: str) -> bool:
    try:
        alg, n, r, p, sal, h = guardado.split("$")
        if alg != "scrypt":
            return False
        esperado = base64.b64decode(h)
        calc = hashlib.scrypt(clave.encode(), salt=base64.b64decode(sal), n=int(n), r=int(r), p=int(p), dklen=len(esperado))
        return hmac.compare_digest(calc, esperado)
    except (ValueError, TypeError):
        return False


# Hash fijo para comparar cuando el correo no existe: el tiempo de respuesta no revela si la cuenta existe.
HASH_SEÑUELO = generar_hash(secrets.token_urlsafe(16))


def temporal() -> str:
    """Contraseña temporal de 12 caracteres con letras y dígitos; el usuario debe cambiarla al primer acceso."""
    while True:
        c = "".join(secrets.choice(_ALFABETO) for _ in range(12))
        if problemas(c) is None:
            return c


def problemas(clave: str, correo: str | None = None) -> str | None:
    """Política mínima: 10 caracteres, al menos una letra y un dígito, y distinta del correo."""
    if len(clave) < MINIMO:
        return f"La contraseña debe tener al menos {MINIMO} caracteres"
    if len(clave) > 128:
        return "La contraseña no puede pasar de 128 caracteres"
    if not any(ch.isalpha() for ch in clave) or not any(ch.isdigit() for ch in clave):
        return "La contraseña debe combinar letras y números"
    if correo and clave.lower() in (correo.lower(), correo.split("@")[0].lower()):
        return "La contraseña no puede ser tu correo"
    return None
