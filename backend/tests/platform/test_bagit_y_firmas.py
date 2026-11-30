"""Pruebas BagIt (IETF RFC 8493), firma criptográfica DIP y detección pasiva PDF /Sig."""
from __future__ import annotations

import hashlib
import io
import json
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import pkcs7
from cryptography.x509.oid import NameOID

from app.config import settings
from app.models import PeriodoDocumento, PeriodoDocumentoVersion, PeriodoLaboral
from app.services.platform.firma_evidencia import verificar_manifiesto_obj
from app.services.platform.pdf_firma import inspeccionar_firmas_pdf
from app.services.platform.storage import get_storage
from tests.conftest import API, subir_archivo


def test_exportar_bagit_rfc8493_y_firma_criptografica(
    app_cliente, empresa_a, contrato_a, monkeypatch
):
    docs = app_cliente.get(
        f"{API}/contratos/{contrato_a['id']}/documentos", headers=empresa_a["headers"]
    ).json()["items"]
    subir_archivo(app_cliente, empresa_a, docs[0]["id"], filename="evidencia.pdf")

    r_bag = app_cliente.get(
        f"{API}/exportar/zip?contrato_id={contrato_a['id']}&formato=bagit",
        headers=empresa_a["headers"],
    )
    assert r_bag.status_code == 200, r_bag.text
    zf = zipfile.ZipFile(io.BytesIO(r_bag.content))
    nombres = set(zf.namelist())
    for obligatorio in ("bagit.txt", "bag-info.txt", "manifest-sha256.txt", "tagmanifest-sha256.txt", "MANIFEST.json", "MANIFEST.sig.json"):
        assert obligatorio in nombres

    assert "BagIt-Version: 1.0" in zf.read("bagit.txt").decode("utf-8")
    data_files = [n for n in nombres if n.startswith("data/")]
    assert len(data_files) >= 1

    payload_bytes = sum(len(zf.read(n)) for n in data_files)
    assert f"Payload-Oxum: {payload_bytes}.{len(data_files)}" in zf.read("bag-info.txt").decode("utf-8")

    # Verificar checksums payload y tag files
    for line in zf.read("manifest-sha256.txt").decode("utf-8").splitlines():
        if line.strip():
            digest, path = line.split("  ", 1)
            assert hashlib.sha256(zf.read(path)).hexdigest() == digest
    for line in zf.read("tagmanifest-sha256.txt").decode("utf-8").splitlines():
        if line.strip():
            digest, path = line.split("  ", 1)
            assert hashlib.sha256(zf.read(path)).hexdigest() == digest

    manifest = json.loads(zf.read("MANIFEST.json").decode("utf-8"))
    assert verificar_manifiesto_obj(manifest) is True

    # Alterar un byte en MANIFEST invalida la firma
    manipulado = json.loads(json.dumps(manifest))
    manipulado["plataforma"] = "ALTERADA"
    assert verificar_manifiesto_obj(manipulado) is False

    # Soporte Ed25519 explícito vía EVIDENCE_SIGNING_KEY
    pem_ed = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    monkeypatch.setattr(settings, "evidence_signing_key", pem_ed)
    r_ed = app_cliente.get(
        f"{API}/exportar/zip?contrato_id={contrato_a['id']}&formato=bagit",
        headers=empresa_a["headers"],
    )
    assert r_ed.status_code == 200
    zf_ed = zipfile.ZipFile(io.BytesIO(r_ed.content))
    m_ed = json.loads(zf_ed.read("MANIFEST.json").decode("utf-8"))
    assert m_ed["signature"]["alg"] == "EdDSA"
    assert verificar_manifiesto_obj(m_ed) is True


def test_paquete_auditoria_periodo_bagit_y_firma(
    app_cliente, empresa_a, contrato_a, sesion_db
):
    p = PeriodoLaboral(
        contrato_id=uuid.UUID(contrato_a["id"]),
        nombre="Mes BagIt",
        tipo="mensual",
        fecha_inicio=date(2026, 3, 1),
        fecha_fin=date(2026, 3, 31),
        estado="abierto",
        porcentaje_cumplimiento=100.0,
    )
    sesion_db.add(p)
    sesion_db.flush()
    doc = PeriodoDocumento(
        periodo_id=p.id,
        ambito="contrato",
        nombre="F30 Certificado",
        estado="aprobado",
    )
    sesion_db.add(doc)
    sesion_db.flush()
    blob_path = f"{empresa_a['company_id']}/periodos/{p.id}/f30.pdf"
    raw = b"%PDF-1.4\nCertificado F30\n"
    get_storage().save(blob_path, raw)
    sesion_db.add(
        PeriodoDocumentoVersion(
            periodo_documento_id=doc.id,
            version=1,
            archivo_nombre="f30.pdf",
            blob_path=blob_path,
            sha256=hashlib.sha256(raw).hexdigest(),
            size_bytes=len(raw),
            estado="aprobado",
        )
    )
    sesion_db.commit()

    r = app_cliente.get(
        f"{API}/periodos/{p.id}/paquete-auditoria?formato=bagit",
        headers=empresa_a["headers"],
    )
    assert r.status_code == 200, r.text
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    manifest = json.loads(zf.read("MANIFEST.json").decode("utf-8"))
    assert manifest["package_type"] == "DIP_CERTIFICACION_LABORAL"
    assert verificar_manifiesto_obj(manifest) is True
    assert any(n.startswith("data/documentos/") for n in zf.namelist())


def _crear_pdf_con_firma_simulada() -> bytes:
    """Construye un PDF mínimo con objeto /Type /Sig, /ByteRange exacto y certificado PKCS#7."""
    import pymupdf as fitz

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Firmante Ley 19799 Test")])
    ahora = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - timedelta(days=1))
        .not_valid_after(ahora + timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    pkcs7_der = (
        pkcs7.PKCS7SignatureBuilder()
        .set_data(b"acredittia-doc")
        .add_signer(cert, key, hashes.SHA256())
        .sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.Binary])
    )
    hex_sig = pkcs7_der.hex()

    import re as _re
    doc = fitz.open()
    pag = doc.new_page()
    pag.insert_text((50, 50), "Documento firmado electronicamente")
    sig_xref = doc.get_new_xref()
    doc.update_object(
        sig_xref,
        f"<< /Type /Sig /Filter /Adobe.PPKLite /SubFilter /adbe.pkcs7.detached /ByteRange [0 100000 200000 300000] /Contents <{hex_sig}> >>",
    )
    doc.xref_set_key(doc.pdf_catalog(), "AcredittiaSig", f"{sig_xref} 0 R")
    base_bytes = doc.tobytes()
    doc.close()

    m_br = _re.search(rb"/ByteRange\s*\[0\s+100000\s+200000\s+300000\]", base_bytes)
    assert m_br is not None
    idx = m_br.start()
    orig_len = m_br.end() - m_br.start()
    b2 = m_br.end()
    b3 = len(base_bytes) - b2
    real_br = f"/ByteRange[0 {idx} {b2} {b3}]".encode("ascii")
    assert len(real_br) <= orig_len
    padded = real_br + b" " * (orig_len - len(real_br))
    return base_bytes[:idx] + padded + base_bytes[m_br.end():]


def test_deteccion_pasiva_firma_electronica_pdf():
    # PDF normal sin firma
    import pymupdf as fitz

    doc = fitz.open()
    p = doc.new_page()
    p.insert_text((50, 50), "Texto plano con /Type /Sig /ByteRange falsos en contenido")
    sin_firma = doc.tobytes()
    doc.close()

    res_sin = inspeccionar_firmas_pdf(sin_firma)
    assert res_sin["es_pdf"] is True
    assert res_sin["tiene_firma_digital"] is False

    # PDF corrupto o no-PDF nunca lanza excepción
    assert inspeccionar_firmas_pdf(b"not a pdf")["es_pdf"] is False
    assert inspeccionar_firmas_pdf(b"%PDF-1.4\ncorrupto")["tiene_firma_digital"] is False

    # PDF real con diccionario /Sig + PKCS#7 DER
    con_firma = _crear_pdf_con_firma_simulada()
    res_con = inspeccionar_firmas_pdf(con_firma)
    assert res_con["es_pdf"] is True
    assert res_con["tiene_firma_digital"] is True
    assert res_con["firmas"][0]["covers_whole_document"] is True
    certs = res_con["firmas"][0]["certificates"]
    assert len(certs) >= 1
    assert "Firmante Ley 19799 Test" in certs[0]["subject"]
