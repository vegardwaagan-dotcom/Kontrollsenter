"""Atomisk filskriving med unike midlertidige filer, slik at parallelle tråder/prosesser ikke kolliderer."""
import json
import os
import tempfile


def write_text(path, text, encoding="utf-8", mode=None):
    """Skriv tekst atomisk via en unik midlertidig fil i samme mappe."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=os.path.basename(path) + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding=encoding) as f:
            f.write(text)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path, data, encoding="utf-8", mode=None, **dump_kw):
    """Skriv JSON atomisk via en unik midlertidig fil i samme mappe."""
    write_text(path, json.dumps(data, **dump_kw), encoding=encoding, mode=mode)
