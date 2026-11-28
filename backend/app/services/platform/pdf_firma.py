"""Detección pasiva determinista de firma electrónica en PDF (Ley 19.799 / PAdES)."""
from __future__ import annotations

import re
from typing import Any

from cryptography.hazmat.primitives.serialization import pkcs7

_RE_BYTERANGE = re.compile(r"/ByteRange\s*\[\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*\]")
_RE_CONTENTS = re.compile(r"/Contents\s*<([0-9A-Fa-f\s]+)>")


def _extraer_certs_der(der_bytes: bytes) -> list[dict[str, Any]]:
    certs_out: list[dict[str, Any]] = []
    if not der_bytes:
        return certs_out
    try:
        certs = pkcs7.load_der_pkcs7_certificates(der_bytes)
    except Exception:
        return certs_out
    for c in certs:
        certs_out.append({
            "subject": c.subject.rfc4514_string(),
            "issuer": c.issuer.rfc4514_string(),
            "serial_number": format(c.serial_number, "x"),
            "not_valid_before": c.not_valid_before_utc.isoformat(),
            "not_valid_after": c.not_valid_after_utc.isoformat(),
        })
    return certs_out


def inspeccionar_firmas_pdf(datos: bytes) -> dict[str, Any]:
    """Inspecciona diccionarios /Sig + /ByteRange + certificados PKCS#7 sin lanzar errores."""
    if not isinstance(datos, (bytes, bytearray)) or not bytes(datos).startswith(b"%PDF-"):
        return {"es_pdf": False, "tiene_firma_digital": False, "firmas": []}

    raw = bytes(datos)
    firmas: list[dict[str, Any]] = []
    vistos: set[tuple[int, ...]] = set()

    try:
        import pymupdf as fitz
    except ImportError:  # pragma: no cover
        import fitz

    try:
        doc = fitz.open(stream=raw, filetype="pdf")
    except Exception:
        return {"es_pdf": True, "tiene_firma_digital": False, "firmas": []}

    try:
        objetos_texto: list[str] = []
        for xref in range(1, doc.xref_length()):
            try:
                obj = doc.xref_object(xref, compressed=False) or ""
            except Exception:
                continue
            if "/ByteRange" in obj and ("/Type /Sig" in obj or "/FT /Sig" in obj or "/SubFilter" in obj or "/Contents" in obj):
                objetos_texto.append(obj)

        for pag in doc:
            for w in pag.widgets() or []:
                if getattr(w, "field_type_string", "") == "Sig":
                    try:
                        obj_w = doc.xref_object(w.xref, compressed=False) or ""
                        if obj_w and obj_w not in objetos_texto:
                            objetos_texto.append(obj_w)
                    except Exception:
                        pass

        for obj in objetos_texto:
            m_br = _RE_BYTERANGE.search(obj)
            if not m_br:
                continue
            br = tuple(int(g) for g in m_br.groups())
            if br in vistos:
                continue
            b0, b1, b2, b3 = br
            if b0 != 0 or b1 < 0 or b2 <= b1 or b2 + b3 > len(raw):
                continue
            vistos.add(br)
            covers_whole = (b2 + b3) == len(raw)

            certs: list[dict[str, Any]] = []
            m_cnt = _RE_CONTENTS.search(obj)
            if m_cnt:
                hex_clean = re.sub(r"\s+", "", m_cnt.group(1))
                if len(hex_clean) % 2 == 0 and hex_clean:
                    try:
                        der = bytes.fromhex(hex_clean).rstrip(b"\x00")
                        certs = _extraer_certs_der(der)
                    except Exception:
                        certs = []

            firmas.append({
                "byte_range": list(br),
                "covers_whole_document": covers_whole,
                "certificates": certs,
                "ley_19799_fea_candidata": bool(certs) or covers_whole,
            })
    except Exception:
        return {"es_pdf": True, "tiene_firma_digital": False, "firmas": []}
    finally:
        doc.close()

    return {
        "es_pdf": True,
        "tiene_firma_digital": len(firmas) > 0,
        "firmas": firmas,
    }
