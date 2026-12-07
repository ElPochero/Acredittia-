"""Clasificación determinista de estructura interna de PDF (nativo, escaneado, híbrido).

Permite:
1. Optimizar el pipeline de revisión IA: los PDFs puramente nativos con texto
   seleccionable (y sin reglas visuales/firmas ni texto oculto sospechoso) se
   envían como texto sin rasterizar.
2. Detectar escaneos de baja resolución (contemplando rotación) o PDFs vacíos
   para alertar al contratista.
"""
from __future__ import annotations

import math
from typing import Any

# Umbrales calibrados para documentos de acreditación laboral/minera en Chile.
MIN_CHARS_PAGINA_TEXTO = 30
DPI_BAJA_CALIDAD = 100
DPI_ALTA_CALIDAD = 150
MAX_CHARS_TEXTO_EXTRAIDO = 24_000
MAX_CHARS_POR_PAGINA = 12_000
MAX_IMAGENES_PAGINA = 100
MIN_FRACCION_AREA_IMAGEN = 0.015
MIN_FRACCION_AREA_ESCANEO = 0.25
MIN_PX_IMAGEN_SIGNIFICATIVA = 100
MIN_FONT_SIZE_VISIBLE = 2.0
_COLOR_BLANCO_RGB = 0xFFFFFF

# Allowlist estricta para `summary_result["pdf_structure"]` (nunca persiste texto crudo).
_CLAVES_RESUMEN_PDF = (
    "es_pdf",
    "tipo_pdf",
    "paginas_totales",
    "paginas_analizadas",
    "paginas_con_texto",
    "paginas_con_imagen",
    "caracteres_texto",
    "resolucion_min_dpi",
    "calidad_escaneo",
    "alerta_legibilidad",
)


def _extraer_texto_visible_pagina(
    page: Any, *, limite_chars: int
) -> tuple[str, int, bool]:
    """Extrae texto visible acotado y detecta spans sospechosos (tamaño <2pt o blanco)."""
    try:
        dic = page.get_text("dict") or {}
    except Exception:
        crudo = (page.get_text("text") or "")[:limite_chars].strip()
        return crudo, len("".join(crudo.split())), False

    lineas_out: list[str] = []
    acum_len = 0
    chars_utiles = 0
    sospechoso = False

    for bloque in dic.get("blocks") or []:
        if bloque.get("type") != 0:
            continue
        for linea in bloque.get("lines") or []:
            partes_linea: list[str] = []
            for span in linea.get("spans") or []:
                txt = str(span.get("text") or "")
                if not txt.strip():
                    continue
                size = float(span.get("size") or 0.0)
                color = int(span.get("color") or 0)
                # Texto microscópico (<2pt) o blanco puro (#FFFFFF): posible capa oculta/inyección.
                if size < MIN_FONT_SIZE_VISIBLE or color == _COLOR_BLANCO_RGB:
                    sospechoso = True
                    continue
                restante = limite_chars - acum_len
                if restante <= 0:
                    break
                pedazo = txt[:restante]
                partes_linea.append(pedazo)
                acum_len += len(pedazo)
                chars_utiles += len("".join(pedazo.split()))
            if partes_linea:
                lineas_out.append("".join(partes_linea))
            if acum_len >= limite_chars:
                break
        if acum_len >= limite_chars:
            break

    return "\n".join(lineas_out).strip(), chars_utiles, sospechoso


def analizar_estructura_pdf(
    datos: bytes,
    *,
    max_paginas: int = 5,
    extraer_texto: bool = True,
) -> dict[str, Any]:
    """Inspecciona texto e imágenes embebidas de un PDF en O(N) sin lanzar excepciones."""
    no_pdf: dict[str, Any] = {
        "es_pdf": False,
        "tipo_pdf": "no_pdf",
        "paginas_totales": 0,
        "paginas_analizadas": 0,
        "paginas_con_texto": 0,
        "paginas_con_imagen": 0,
        "caracteres_texto": 0,
        "resolucion_min_dpi": None,
        "calidad_escaneo": None,
        "alerta_legibilidad": None,
        "texto_sospechoso_oculto": False,
        "texto_extraido": "",
    }
    if not isinstance(datos, (bytes, bytearray)) or not bytes(datos).startswith(b"%PDF-"):
        return no_pdf

    try:
        import pymupdf
    except ImportError:  # pragma: no cover
        return no_pdf

    try:
        doc = pymupdf.open(stream=bytes(datos), filetype="pdf")
    except Exception:
        return {
            **no_pdf,
            "es_pdf": True,
            "tipo_pdf": "vacio",
            "alerta_legibilidad": "No se pudo leer el PDF; el archivo puede estar dañado.",
        }

    try:
        paginas_totales = len(doc)
        limite = min(paginas_totales, max(1, max_paginas)) if paginas_totales > 0 else 0
        paginas_con_texto = 0
        paginas_con_imagen = 0
        total_chars = 0
        dpis_detectados: list[float] = []
        fragmentos: list[str] = []
        chars_texto_acum = 0
        texto_sospechoso = False

        for idx in range(limite):
            page = doc.load_page(idx)

            restante_doc = max(0, MAX_CHARS_TEXTO_EXTRAIDO - chars_texto_acum)
            cap_pagina = min(MAX_CHARS_POR_PAGINA, restante_doc) if extraer_texto else MIN_CHARS_PAGINA_TEXTO * 4
            texto, chars_utiles, sosp_pag = _extraer_texto_visible_pagina(
                page, limite_chars=max(cap_pagina, 1)
            )
            if sosp_pag:
                texto_sospechoso = True
            total_chars += chars_utiles
            if chars_utiles >= MIN_CHARS_PAGINA_TEXTO:
                paginas_con_texto += 1
            if extraer_texto and texto and restante_doc > 0:
                encabezado = f"--- Página {idx + 1} ---\n"
                bloque = (encabezado + texto)[:restante_doc]
                fragmentos.append(bloque)
                chars_texto_acum += len(bloque)

            p_w = float(page.rect.width)
            p_h = float(page.rect.height)
            area_pagina = p_w * p_h if (math.isfinite(p_w) and math.isfinite(p_h) and p_w * p_h > 0) else 1.0

            # Una sola pasada O(N) acotada (evita coste cuadrático de get_image_rects en bucle).
            infos = (page.get_image_info(xrefs=True) or [])[:MAX_IMAGENES_PAGINA]
            pagina_tiene_img_sig = False
            for info in infos:
                img_w = int(info.get("width") or 0)
                img_h = int(info.get("height") or 0)
                if img_w <= 0 or img_h <= 0:
                    continue
                if img_w < MIN_PX_IMAGEN_SIGNIFICATIVA and img_h < MIN_PX_IMAGEN_SIGNIFICATIVA:
                    continue
                bbox = info.get("bbox")
                if not bbox or len(bbox) < 4:
                    pagina_tiene_img_sig = True
                    continue
                bw = abs(float(bbox[2]) - float(bbox[0]))
                bh = abs(float(bbox[3]) - float(bbox[1]))
                if not (math.isfinite(bw) and math.isfinite(bh) and bw > 0 and bh > 0):
                    continue
                fraccion = (bw * bh) / area_pagina
                if fraccion < MIN_FRACCION_AREA_IMAGEN:
                    continue
                pagina_tiene_img_sig = True
                if fraccion >= MIN_FRACCION_AREA_ESCANEO:
                    # Usa la matriz de transformación para calcular DPI real aunque la imagen esté rotada 90°/270°.
                    tr = info.get("transform")
                    if tr and len(tr) >= 4:
                        a, b, c, d = (float(tr[0]), float(tr[1]), float(tr[2]), float(tr[3]))
                        ax_w = math.hypot(a, b)
                        ax_h = math.hypot(c, d)
                    else:
                        ax_w, ax_h = bw, bh
                    if math.isfinite(ax_w) and math.isfinite(ax_h) and ax_w > 0 and ax_h > 0:
                        dpi_x = img_w / (ax_w / 72.0)
                        dpi_y = img_h / (ax_h / 72.0)
                        dpis_detectados.append(min(dpi_x, dpi_y))
            if pagina_tiene_img_sig:
                paginas_con_imagen += 1

        if paginas_totales == 0 or (
            paginas_con_texto == 0 and paginas_con_imagen == 0 and total_chars < 10
        ):
            tipo_pdf = "vacio"
        elif paginas_con_texto > 0 and paginas_con_imagen == 0:
            tipo_pdf = "nativo"
        elif paginas_con_texto == 0 and paginas_con_imagen > 0:
            tipo_pdf = "escaneado"
        elif paginas_con_texto > 0 and paginas_con_imagen > 0:
            tipo_pdf = "hibrido"
        else:
            tipo_pdf = "nativo"

        resolucion_min_dpi = int(round(min(dpis_detectados))) if dpis_detectados else None
        calidad_escaneo: str | None = None
        alerta_legibilidad: str | None = None

        if tipo_pdf == "vacio":
            alerta_legibilidad = "El PDF no contiene texto ni imágenes legibles."
        elif resolucion_min_dpi is not None and tipo_pdf in ("escaneado", "hibrido"):
            if resolucion_min_dpi < DPI_BAJA_CALIDAD:
                calidad_escaneo = "baja"
                alerta_legibilidad = (
                    f"Escaneo de baja resolución ({resolucion_min_dpi} DPI); "
                    "sube una copia más nítida para evitar rechazos."
                )
            elif resolucion_min_dpi < DPI_ALTA_CALIDAD:
                calidad_escaneo = "media"
            else:
                calidad_escaneo = "alta"

        texto_completo = "\n\n".join(fragmentos)[:MAX_CHARS_TEXTO_EXTRAIDO] if extraer_texto else ""

        return {
            "es_pdf": True,
            "tipo_pdf": tipo_pdf,
            "paginas_totales": paginas_totales,
            "paginas_analizadas": limite,
            "paginas_con_texto": paginas_con_texto,
            "paginas_con_imagen": paginas_con_imagen,
            "caracteres_texto": total_chars,
            "resolucion_min_dpi": resolucion_min_dpi,
            "calidad_escaneo": calidad_escaneo,
            "alerta_legibilidad": alerta_legibilidad,
            "texto_sospechoso_oculto": texto_sospechoso,
            "texto_extraido": texto_completo,
        }
    except Exception:
        return {
            **no_pdf,
            "es_pdf": True,
            "tipo_pdf": "vacio",
            "alerta_legibilidad": "No se pudo analizar la estructura del PDF.",
        }
    finally:
        doc.close()


def resumen_estructura_pdf(analisis: dict[str, Any]) -> dict[str, Any]:
    """Devuelve solo las claves permitidas para `summary_result` (allowlist sin texto crudo)."""
    return {k: analisis[k] for k in _CLAVES_RESUMEN_PDF if k in analisis}
