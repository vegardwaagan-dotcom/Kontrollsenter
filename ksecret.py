"""Hemmeligheter (API-nøkler o.l.) lagret trygt – aldri i klartekst.

Linux: nøkkelringen (Secret Service / KWallet via libsecret). Windows: kryptert med DPAPI (bare din Windows-bruker kan
lese det) i ~/.config/systemmonitor/hemmeligheter.json.
"""
import base64
import json
import os
import sys

IS_WIN = sys.platform == "win32"
WIN_FILE = os.path.expanduser("~/.config/systemmonitor/hemmeligheter.json")


def _schema():
    import gi
    gi.require_version("Secret", "1")
    from gi.repository import Secret
    return Secret, Secret.Schema.new("no.waagan.Kontrollsenter.Secret", Secret.SchemaFlags.NONE,
                                     {"name": Secret.SchemaAttributeType.STRING})


def _dpapi(data, protect=True):
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    inp, out = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), BLOB()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("Windows kunne ikke kryptere/dekryptere")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _win_load():
    try:
        with open(WIN_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def get(name):
    try:
        if IS_WIN:
            v = _win_load().get(name)
            return _dpapi(base64.b64decode(v), protect=False).decode("utf-8") if v else None
        Secret, schema = _schema()
        return Secret.password_lookup_sync(schema, {"name": name}, None)
    except Exception:  # noqa: BLE001
        return None


def set(name, value, label=None):  # noqa: A001 – samme navn som i nøkkelringen
    """Lagre (eller slett med tom verdi)."""
    if IS_WIN:
        import atomic_io
        d = _win_load()
        if value:
            d[name] = base64.b64encode(_dpapi(value.encode("utf-8"))).decode()
        else:
            d.pop(name, None)
        atomic_io.write_json(WIN_FILE, d, mode=0o600)
        return
    Secret, schema = _schema()
    if value:
        Secret.password_store_sync(schema, {"name": name}, Secret.COLLECTION_DEFAULT,
                                   label or f"Kontrollsenter – {name}", value, None)
    else:
        Secret.password_clear_sync(schema, {"name": name}, None)
