"""Emisión y verificación de reportes propios en PDF/A-2b (ISO 19005-2).

Opera exclusivamente con PyMuPDF (ya instalado en el stack) sin binarios
externos: incrusta fuentes subsetted (Type0 CID con ToUnicode), adjunta un
perfil de color ICC v2.1 sRGB en `OutputIntents` (`/GTS_PDFA1`) y sincroniza
metadatos XMP (`pdfaid:part=2`, `pdfaid:conformance=B`) con `/Info`.

Nunca debe aplicarse sobre PDFs originales subidos por contratistas porque
alteraría sus bytes, su hash SHA-256 y sus firmas electrónicas PAdES.
"""
from __future__ import annotations

import functools
import re
import struct
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any
from xml.sax.saxutils import escape as _xml_escape

FONT_SANS = "F_HELV"
FONT_MONO = "F_COUR"

_RE_XML_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff]")
_RE_XREF_REF = re.compile(r"(\d+)\s+0\s+R")
_PDFAID_NS = "http://www.aiim.org/pdfa/ns/id/"
_XML_ESCAPE_ATTRS = {'"': "&quot;", "'": "&apos;"}


def _limpiar_meta(valor: Any, *, defecto: str = "", max_len: int = 512) -> str:
    """Elimina caracteres de control inválidos en XML 1.0 y normaliza espacios."""
    limpio = _RE_XML_CONTROL.sub("", str(valor or ""))
    limpio = re.sub(r"[\r\n\t]+", " ", limpio).strip()
    if not limpio:
        limpio = defecto
    return limpio[:max_len]


@functools.lru_cache(maxsize=1)
def construir_icc_srgb_v2() -> bytes:
    """Construye un perfil ICC v2.1.0 sRGB IEC61966-2.1 válido para OutputIntent."""

    def _s15f16(v: float) -> bytes:
        return struct.pack(">i", int(round(v * 65536)))

    def _xyz(x: float, y: float, z: float) -> bytes:
        return b"XYZ \x00\x00\x00\x00" + _s15f16(x) + _s15f16(y) + _s15f16(z)

    def _desc(texto: str) -> bytes:
        raw = texto.encode("ascii") + b"\x00"
        # ICC.1 textDescriptionType: 4(uniCode)+4(uniCount)+2(scriptCode)+1(macCount)+67(macName) = 78 bytes
        return b"desc\x00\x00\x00\x00" + struct.pack(">I", len(raw)) + raw + b"\x00" * 78

    def _text(texto: str) -> bytes:
        return b"text\x00\x00\x00\x00" + texto.encode("ascii") + b"\x00"

    def _curv_srgb(n: int = 256) -> bytes:
        pts = [
            int(
                round(
                    (u / 12.92 if u <= 0.04045 else ((u + 0.055) / 1.055) ** 2.4)
                    * 65535
                )
            )
            for u in (i / (n - 1) for i in range(n))
        ]
        return b"curv\x00\x00\x00\x00" + struct.pack(">I", n) + struct.pack(f">{n}H", *pts)

    trc = _curv_srgb(256)
    unique_tags = [
        (b"desc", _desc("sRGB IEC61966-2.1")),
        (b"cprt", _text("Public Domain")),
        (b"wtpt", _xyz(0.95045, 1.00000, 1.08905)),
        (b"bkpt", _xyz(0.0, 0.0, 0.0)),
        (b"rXYZ", _xyz(0.43607, 0.22249, 0.01392)),
        (b"gXYZ", _xyz(0.38515, 0.71687, 0.09708)),
        (b"bXYZ", _xyz(0.14307, 0.06061, 0.71410)),
    ]
    tag_count = len(unique_tags) + 3  # + rTRC, gTRC, bTRC compartiendo curva sRGB
    offset = 128 + 4 + tag_count * 12
    entries: list[tuple[bytes, int, int]] = []
    body = bytearray()

    for sig, data in unique_tags:
        entries.append((sig, offset, len(data)))
        pad = (4 - len(data) % 4) % 4
        body += data + b"\x00" * pad
        offset += len(data) + pad

    trc_offset = offset
    pad = (4 - len(trc) % 4) % 4
    body += trc + b"\x00" * pad
    for sig in (b"rTRC", b"gTRC", b"bTRC"):
        entries.append((sig, trc_offset, len(trc)))

    total_size = 128 + 4 + tag_count * 12 + len(body)
    hdr = bytearray(128)
    struct.pack_into(">I", hdr, 0, total_size)
    hdr[4:8] = b"lcms"
    hdr[8:12] = b"\x02\x10\x00\x00"  # ICC v2.1.0 (compatible PDF/A-1 y PDF/A-2)
    hdr[12:16] = b"mntr"
    hdr[16:20] = b"RGB "
    hdr[20:24] = b"XYZ "
    struct.pack_into(">6H", hdr, 24, 2026, 1, 1, 0, 0, 0)
    hdr[36:40] = b"acsp"
    hdr[40:44] = b"APPL"
    struct.pack_into(
        ">3i",
        hdr,
        68,
        int(round(0.9642 * 65536)),
        65536,
        int(round(0.8249 * 65536)),
    )

    table = struct.pack(">I", tag_count) + b"".join(
        struct.pack(">4sII", s, o, l) for s, o, l in entries
    )
    return bytes(hdr) + table + bytes(body)


@functools.lru_cache(maxsize=2)
def _font_buffer(clave: str) -> bytes:
    import pymupdf

    return bytes(pymupdf.Font(clave).buffer)


def registrar_fuentes_pdfa(page: Any, *, incluir_mono: bool = False) -> None:
    """Registra en `page` las fuentes embebibles para garantizar incrustación PDF/A."""
    page.insert_font(fontname=FONT_SANS, fontbuffer=_font_buffer("helv"))
    if incluir_mono:
        page.insert_font(fontname=FONT_MONO, fontbuffer=_font_buffer("cour"))


def _construir_xmp_pdfa2b(
    *,
    titulo: str,
    autor: str,
    asunto: str,
    creador: str,
    productor: str,
    iso_fecha: str,
) -> str:
    t = _xml_escape(titulo, _XML_ESCAPE_ATTRS)
    a = _xml_escape(autor, _XML_ESCAPE_ATTRS)
    s = _xml_escape(asunto, _XML_ESCAPE_ATTRS)
    c = _xml_escape(creador, _XML_ESCAPE_ATTRS)
    p = _xml_escape(productor, _XML_ESCAPE_ATTRS)
    f = _xml_escape(iso_fecha, _XML_ESCAPE_ATTRS)
    return (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        '  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '    <rdf:Description rdf:about=""'
        ' xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/"'
        ' xmlns:dc="http://purl.org/dc/elements/1.1/"'
        ' xmlns:xmp="http://ns.adobe.com/xap/1.0/"'
        ' xmlns:pdf="http://ns.adobe.com/pdf/1.3/">\n'
        "      <pdfaid:part>2</pdfaid:part>\n"
        "      <pdfaid:conformance>B</pdfaid:conformance>\n"
        f'      <dc:title><rdf:Alt><rdf:li xml:lang="x-default">{t}</rdf:li></rdf:Alt></dc:title>\n'
        f"      <dc:creator><rdf:Seq><rdf:li>{a}</rdf:li></rdf:Seq></dc:creator>\n"
        f'      <dc:description><rdf:Alt><rdf:li xml:lang="x-default">{s}</rdf:li></rdf:Alt></dc:description>\n'
        f"      <xmp:CreatorTool>{c}</xmp:CreatorTool>\n"
        f"      <xmp:CreateDate>{f}</xmp:CreateDate>\n"
        f"      <xmp:ModifyDate>{f}</xmp:ModifyDate>\n"
        f"      <pdf:Producer>{p}</pdf:Producer>\n"
        "    </rdf:Description>\n"
        "  </rdf:RDF>\n"
        "</x:xmpmeta>\n"
        '<?xpacket end="w"?>'
    )


def finalizar_pdfa2b(
    doc: Any,
    *,
    titulo: str,
    autor: str = "Acredittia",
    asunto: str = "Reporte de acreditación documental",
    creador: str = "Acredittia",
    productor: str = "Acredittia PDF/A-2b (PyMuPDF)",
) -> bytes:
    """Completa un documento PyMuPDF como PDF/A-2b (fuentes, ICC sRGB y XMP) y devuelve bytes."""
    ahora = datetime.now(timezone.utc)
    iso_fecha = ahora.strftime("%Y-%m-%dT%H:%M:%SZ")
    pdf_fecha = ahora.strftime("D:%Y%m%d%H%M%SZ")

    titulo_ok = _limpiar_meta(titulo, defecto="Reporte Acredittia")
    autor_ok = _limpiar_meta(autor, defecto="Acredittia")
    asunto_ok = _limpiar_meta(asunto, defecto="Reporte de acreditación documental")
    creador_ok = _limpiar_meta(creador, defecto="Acredittia")
    productor_ok = _limpiar_meta(productor, defecto="Acredittia PDF/A-2b (PyMuPDF)")

    doc.set_metadata(
        {
            "title": titulo_ok,
            "author": autor_ok,
            "subject": asunto_ok,
            "creator": creador_ok,
            "producer": productor_ok,
            "creationDate": pdf_fecha,
            "modDate": pdf_fecha,
        }
    )

    xmp = _construir_xmp_pdfa2b(
        titulo=titulo_ok,
        autor=autor_ok,
        asunto=asunto_ok,
        creador=creador_ok,
        productor=productor_ok,
        iso_fecha=iso_fecha,
    )
    doc.set_xml_metadata(xmp)

    # OutputIntent sRGB con perfil ICC v2.1 para cumplimiento PDF/A-2b
    icc_bytes = construir_icc_srgb_v2()
    icc_xref = doc.get_new_xref()
    doc.update_object(icc_xref, "<< /N 3 /Alternate /DeviceRGB >>")
    doc.update_stream(icc_xref, icc_bytes)

    oi_xref = doc.get_new_xref()
    doc.update_object(
        oi_xref,
        "<< /Type /OutputIntent /S /GTS_PDFA1 "
        "/OutputConditionIdentifier (sRGB IEC61966-2.1) "
        "/Info (sRGB IEC61966-2.1) "
        "/RegistryName (http://www.color.org) "
        f"/DestOutputProfile {icc_xref} 0 R >>",
    )
    cat = doc.pdf_catalog()
    doc.xref_set_key(cat, "OutputIntents", f"[{oi_xref} 0 R]")
    # Limpia /Info no estándar que PyMuPDF inyecta en /Catalog para mantener consistencia con trailer /Info.
    doc.xref_set_key(cat, "Info", "null")

    doc.subset_fonts()
    # shortcut: sin veraPDF externo, se valida estructura PDF/A-2b por programa; añadir veraPDF en CI si un mandante exige certificación externa.
    return bytes(doc.tobytes(garbage=3, deflate=True))


def _xmp_declara_pdfa2b(xmp: str) -> bool:
    """Valida que el XML XMP esté bien formado y declare pdfaid:part=2 y conformance=B."""
    if not xmp or _PDFAID_NS not in xmp:
        return False
    # Elimina processing instructions <?xpacket ...?> antes de parsear el bloque x:xmpmeta
    inicio = xmp.find("<x:xmpmeta")
    fin = xmp.rfind("</x:xmpmeta>")
    if inicio == -1 or fin == -1:
        return False
    try:
        root = ET.fromstring(xmp[inicio : fin + len("</x:xmpmeta>")])
    except ET.ParseError:
        return False

    part_tag = f"{{{_PDFAID_NS}}}part"
    conf_tag = f"{{{_PDFAID_NS}}}conformance"
    parte = None
    conf = None
    for elem in root.iter():
        if elem.tag == part_tag and elem.text:
            parte = elem.text.strip()
        elif elem.tag == conf_tag and elem.text:
            conf = elem.text.strip()
        if part_tag in elem.attrib:
            parte = elem.attrib[part_tag].strip()
        if conf_tag in elem.attrib:
            conf = elem.attrib[conf_tag].strip()
    return parte == "2" and conf == "B"


def _tiene_output_intent_pdfa_valido(doc: Any) -> bool:
    """Desreferencia `/OutputIntents` del catálogo y verifica `/S /GTS_PDFA1` + stream ICC."""
    cat = doc.pdf_catalog()
    oi_tipo, oi_val = doc.xref_get_key(cat, "OutputIntents")
    if oi_tipo == "xref":
        m = _RE_XREF_REF.search(oi_val or "")
        if not m:
            return False
        oi_val = doc.xref_object(int(m.group(1)), compressed=False) or ""
    elif oi_tipo != "array":
        return False

    refs = [int(x) for x in _RE_XREF_REF.findall(oi_val or "")]
    for oi_xref in refs[:16]:
        try:
            obj = doc.xref_object(oi_xref, compressed=False) or ""
        except Exception:
            continue
        if "/GTS_PDFA1" not in obj:
            continue
        m_prof = re.search(r"/DestOutputProfile\s+(\d+)\s+0\s+R", obj)
        if not m_prof:
            continue
        prof_xref = int(m_prof.group(1))
        try:
            prof_obj = doc.xref_object(prof_xref, compressed=False) or ""
            prof_stream = doc.xref_stream(prof_xref) or b""
        except Exception:
            continue
        if "/N" in prof_obj and len(prof_stream) >= 128 and prof_stream[36:40] == b"acsp":
            return True
    return False


def verificar_pdfa_basico(datos: bytes, *, max_paginas: int = 200) -> dict[str, Any]:
    """Verifica de forma determinista los requisitos estructurales clave de PDF/A-2b."""
    vacio = {
        "es_pdf": False,
        "es_pdfa2b": False,
        "tiene_xmp_pdfa2b": False,
        "tiene_output_intent_icc": False,
        "todas_fuentes_incrustadas": False,
        "fuentes_no_incrustadas": [],
    }
    if not isinstance(datos, (bytes, bytearray)) or not bytes(datos).startswith(b"%PDF-"):
        return vacio

    try:
        import pymupdf
    except ImportError:  # pragma: no cover
        return vacio

    try:
        doc = pymupdf.open(stream=bytes(datos), filetype="pdf")
    except Exception:
        return vacio

    try:
        tiene_xmp = _xmp_declara_pdfa2b(doc.get_xml_metadata() or "")
        tiene_oi = _tiene_output_intent_pdfa_valido(doc)

        no_incrustadas: list[str] = []
        for idx in range(min(len(doc), max(1, max_paginas))):
            page = doc.load_page(idx)
            for font in page.get_fonts(full=True):
                ext = font[1]
                basefont = font[3]
                if ext == "n/a":
                    no_incrustadas.append(str(basefont))

        todas_incrustadas = len(no_incrustadas) == 0
        return {
            "es_pdf": True,
            "es_pdfa2b": bool(tiene_xmp and tiene_oi and todas_incrustadas),
            "tiene_xmp_pdfa2b": tiene_xmp,
            "tiene_output_intent_icc": tiene_oi,
            "todas_fuentes_incrustadas": todas_incrustadas,
            "fuentes_no_incrustadas": no_incrustadas,
        }
    finally:
        doc.close()
