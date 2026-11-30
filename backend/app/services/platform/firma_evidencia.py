"""Firma criptográfica de manifiestos DIP y empaquetado BagIt (IETF RFC 8493)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import tempfile
import zipfile
from datetime import datetime, timezone

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ...config import settings


def _resolver_clave() -> tuple[str, object]:
    """Retorna ('EdDSA', Ed25519PrivateKey) o ('HS256', bytes)."""
    raw = (settings.evidence_signing_key or "").strip()
    if raw.startswith("-----BEGIN"):
        key = serialization.load_pem_private_key(raw.encode("utf-8"), password=None)
        if isinstance(key, Ed25519PrivateKey):
            return "EdDSA", key
        raise ValueError("EVIDENCE_SIGNING_KEY PEM debe ser Ed25519")
    if raw:
        return "HS256", raw.encode("utf-8")
    derivada = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"acredittia-dip-sig-v1",
        info=b"manifest-signing",
    ).derive(settings.jwt_secret.encode("utf-8"))
    return "HS256", derivada


def canonical_manifest_bytes(manifest_obj: dict) -> bytes:
    """Serialización JSON determinista del manifiesto excluyendo `signature`."""
    sin_firma = {k: v for k, v in manifest_obj.items() if k != "signature"}
    return json.dumps(
        sin_firma, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def firmar_manifiesto_obj(manifest_obj: dict) -> dict:
    """Calcula e inserta `signature` en `manifest_obj`, retornando los metadatos."""
    payload = canonical_manifest_bytes(manifest_obj)
    payload_sha = hashlib.sha256(payload).hexdigest()
    alg, key = _resolver_clave()

    if alg == "EdDSA":
        assert isinstance(key, Ed25519PrivateKey)
        pub_raw = key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        key_id = hashlib.sha256(pub_raw).hexdigest()[:12]
        sig_bytes = key.sign(payload)
    else:
        assert isinstance(key, bytes)
        key_id = hashlib.sha256(key).hexdigest()[:12]
        sig_bytes = hmac.new(key, payload, hashlib.sha256).digest()

    sig_meta = {
        "schema_version": "1.0",
        "alg": alg,
        "key_id": key_id,
        "signed_at": datetime.now(timezone.utc).isoformat(),
        "payload_sha256": payload_sha,
        "value": base64.urlsafe_b64encode(sig_bytes).decode("ascii").rstrip("="),
    }
    manifest_obj["signature"] = sig_meta
    return sig_meta


def verificar_manifiesto_obj(manifest_obj: dict) -> bool:
    """Verifica firma y digest canónico de un MANIFEST.json emitido por Acredittia."""
    sig = manifest_obj.get("signature")
    if not isinstance(sig, dict):
        return False
    payload = canonical_manifest_bytes(manifest_obj)
    if sig.get("payload_sha256") != hashlib.sha256(payload).hexdigest():
        return False
    val = sig.get("value")
    if not isinstance(val, str) or not val:
        return False
    pad = "=" * ((4 - len(val) % 4) % 4)
    try:
        sig_bytes = base64.urlsafe_b64decode(val + pad)
    except Exception:
        return False

    alg, key = _resolver_clave()
    if sig.get("alg") != alg:
        return False
    if alg == "EdDSA":
        assert isinstance(key, Ed25519PrivateKey)
        try:
            key.public_key().verify(sig_bytes, payload)
            return True
        except Exception:
            return False
    assert isinstance(key, bytes)
    esperada = hmac.new(key, payload, hashlib.sha256).digest()
    return hmac.compare_digest(sig_bytes, esperada)


def empaquetar_bagit_zip(
    archivos_payload: list[tuple[str, bytes]],
    manifest_obj: dict,
    external_id: str,
) -> tempfile.SpooledTemporaryFile:
    """Empaqueta evidencia en estructura RFC 8493 (`data/`, `bagit.txt`, manifests)."""
    if "signature" not in manifest_obj:
        firmar_manifiesto_obj(manifest_obj)

    buf = tempfile.SpooledTemporaryFile(max_size=32 * 1024 * 1024)
    total_bytes = 0
    payload_sums: list[tuple[str, str]] = []
    tag_sums: list[tuple[str, str]] = []

    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel_path, raw in archivos_payload:
            bag_path = f"data/{rel_path.lstrip('/')}"
            z.writestr(bag_path, raw)
            total_bytes += len(raw)
            payload_sums.append((hashlib.sha256(raw).hexdigest(), bag_path))

        bagit_txt = b"BagIt-Version: 1.0\nTag-File-Character-Encoding: UTF-8\n"
        bag_info = (
            "Source-Organization: Acredittia\n"
            f"Bagging-Date: {datetime.now(timezone.utc).date().isoformat()}\n"
            f"Payload-Oxum: {total_bytes}.{len(archivos_payload)}\n"
            f"External-Identifier: {external_id}\n"
        ).encode("utf-8")
        manifest_payload_txt = (
            "\n".join(f"{h}  {p}" for h, p in sorted(payload_sums, key=lambda x: x[1])) + "\n"
        ).encode("utf-8")
        manifest_bytes = json.dumps(manifest_obj, indent=2, ensure_ascii=False).encode("utf-8")
        sig_bytes = json.dumps(manifest_obj["signature"], indent=2, ensure_ascii=False).encode("utf-8")

        tags = [
            ("bagit.txt", bagit_txt),
            ("bag-info.txt", bag_info),
            ("manifest-sha256.txt", manifest_payload_txt),
            ("MANIFEST.json", manifest_bytes),
            ("MANIFEST.sig.json", sig_bytes),
        ]
        for nombre_tag, contenido_tag in tags:
            z.writestr(nombre_tag, contenido_tag)
            tag_sums.append((hashlib.sha256(contenido_tag).hexdigest(), nombre_tag))

        tagmanifest_txt = (
            "\n".join(f"{h}  {p}" for h, p in sorted(tag_sums, key=lambda x: x[1])) + "\n"
        ).encode("utf-8")
        z.writestr("tagmanifest-sha256.txt", tagmanifest_txt)

    buf.seek(0)
    return buf
