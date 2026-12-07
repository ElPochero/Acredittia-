"""Guardas fail-closed de configuración multi-cloud en producción."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import Settings


@pytest.fixture(autouse=True)
def _limpiar_env_cloud(monkeypatch):
    for k in (
        "APP_ENV",
        "CLOUD_PROVIDER",
        "STORAGE_BACKEND",
        "JWE_BACKEND",
        "SECRET_BACKEND",
        "SEED_DEMO_ENABLED",
        "AUTH_DEV_RESET_TOKEN_ENABLED",
        "DB_RLS_ENABLED",
        "DB_APPLY_SCHEMA_ON_START",
        "WHATSAPP_APP_SECRET",
        "WHATSAPP_TOKEN",
        "ARCO_HMAC_SECRET",
        "EVIDENCE_SIGNING_KEY",
        "PAYMENT_PROVIDER",
        "PAGOS_WEBHOOK_SECRET",
        "IA_BACKEND",
        "GEMINI_API_KEY",
        "SMTP_HOST",
        "SMTP_PORT",
    ):
        monkeypatch.delenv(k, raising=False)


def _prod(**overrides) -> Settings:
    base = dict(
        app_env="production",
        cloud_provider="azure",
        azure_storage_account="acredittiablobs",
        azure_keyvault_url="https://acredittia-kv.vault.azure.net/",
        jwt_secret="clave-produccion-segura-con-mas-de-32-bytes!",
        arco_hmac_secret="clave-arco-produccion-distinta-y-32-bytes!",
        evidence_signing_key="clave-evidencia-independiente-de-prueba-32-bytes",
        ia_backend="gemini",
        gemini_api_key="AIza-produccion-clave-valida",
        seed_demo_enabled=False,
        auth_dev_reset_token_enabled=False,
        db_rls_enabled=True,
        db_apply_schema_on_start=False,
    )
    base.update(overrides)
    return Settings(_env_file=None, **base)


@pytest.mark.parametrize(("puerto", "esperado"), [("", 587), ("   ", 587), ("2525", 2525)])
def test_smtp_port_desde_entorno(monkeypatch, puerto, esperado):
    monkeypatch.setenv("SMTP_HOST", "")
    monkeypatch.setenv("SMTP_PORT", puerto)

    assert Settings(_env_file=None, app_env="test").smtp_port == esperado


def test_smtp_port_none_usa_valor_por_defecto():
    assert Settings(_env_file=None, app_env="test", smtp_port=None).smtp_port == 587


def test_smtp_port_rechaza_texto_no_numerico(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "")
    monkeypatch.setenv("SMTP_PORT", "abc")

    with pytest.raises(ValidationError) as err:
        Settings(_env_file=None, app_env="test")

    assert any(
        error["loc"] == ("smtp_port",) and error["type"] == "int_parsing"
        for error in err.value.errors()
    )


@pytest.mark.parametrize("clave", [
    "",
    "a" * 31,
    "clave-produccion-segura-con-mas-de-32-bytes!",
    "clave-arco-produccion-distinta-y-32-bytes!",
])
def test_produccion_rechaza_clave_evidencia_insegura(clave):
    with pytest.raises(ValidationError, match="EVIDENCE_SIGNING_KEY"):
        _prod(evidence_signing_key=clave)


def test_clave_evidencia_mide_bytes_utf8():
    assert _prod(evidence_signing_key="ñ" * 16).evidence_signing_key == "ñ" * 16


@pytest.mark.parametrize("proveedor", ["stripe", "transbank"])
def test_produccion_exige_secreto_webhook_con_pasarela(proveedor):
    with pytest.raises(ValidationError, match="PAGOS_WEBHOOK_SECRET"):
        _prod(payment_provider=proveedor, pagos_webhook_secret="  ")
    assert _prod(payment_provider=proveedor, pagos_webhook_secret="wh-prueba").payment_provider == proveedor


def test_seeds_no_siembra_demo_en_produccion(app_cliente, monkeypatch):
    from unittest.mock import Mock

    from sqlalchemy import select

    from app import database, seeds
    from app.config import settings
    from app.models import Company, Contrato, Documento, Plan, User
    from migrate.run import main

    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "seed_demo_enabled", False)
    monkeypatch.delenv("MIGRATE_DATABASE_URL", raising=False)
    monkeypatch.setattr(database, "wait_for_db", lambda: None)
    monkeypatch.setattr(database, "schema_version", lambda: database.SCHEMA_VERSION)
    aplicar = Mock(return_value=database.SCHEMA_VERSION)
    catalogos = Mock(wraps=seeds.run_catalogos)
    demo = Mock(wraps=seeds.run_demo)
    monkeypatch.setattr(database, "apply_schema", aplicar)
    monkeypatch.setattr(seeds, "run_catalogos", catalogos)
    monkeypatch.setattr(seeds, "run_demo", demo)

    assert main(["--semillas"]) == 1
    assert main(["--seeds"]) == 1
    aplicar.assert_not_called()
    catalogos.assert_not_called()

    assert main([]) == 0
    catalogos.assert_called_once()
    with database.worker_session(is_admin=True) as db:
        seeds.run(db)
        assert db.scalar(select(Plan.id).where(Plan.nombre == "Plan Pro")) is not None
        for modelo in (Company, User, Contrato, Documento):
            assert db.scalar(select(modelo.id).limit(1)) is None
    demo.assert_not_called()


def test_cloud_provider_resuelve_adaptadores_por_defecto():
    aws = Settings(_env_file=None, cloud_provider="aws")
    assert aws.storage_backend == "aws"
    assert aws.jwe_backend == "aws"
    assert aws.secret_backend == "aws"

    gcp = Settings(_env_file=None, cloud_provider="gcp")
    assert gcp.storage_backend == "gcp"
    assert gcp.jwe_backend == "gcp"
    assert gcp.secret_backend == "gcp"

    az = Settings(_env_file=None, cloud_provider="azure")
    assert az.storage_backend == "azure"
    assert az.jwe_backend == "keyvault"
    assert az.secret_backend == "keyvault"


@pytest.mark.parametrize("cambio", [
    {"jwt_secret": "dev-secret-cambiar-en-produccion"},
    {"jwt_secret": "corta"},
    {"seed_demo_enabled": True},
    {"auth_dev_reset_token_enabled": True},
    {"db_rls_enabled": False},
    {"db_apply_schema_on_start": True},
    {"cors_origins": "*"},
    {"app_env": "producion"},
    {"cloud_provider": "local"},
    {"storage_backend": "local"},
    {"jwe_backend": "local"},
    {"secret_backend": "local"},
    {"cloud_provider": "aws", "storage_backend": "local", "aws_region": "us-east-1", "aws_kms_key_id": "k"},
    {"cloud_provider": "azure", "azure_storage_account": "", "azure_blob_conn": ""},
    {"cloud_provider": "azure", "azure_keyvault_url": ""},
    {"cloud_provider": "aws", "aws_region": "", "aws_kms_key_id": "arn:aws:kms:us-east-1:1:key/k"},
    {"cloud_provider": "aws", "aws_region": "us-east-1", "aws_kms_key_id": ""},
    {"cloud_provider": "custom", "storage_backend": "s3", "s3_bucket": "b", "s3_endpoint_url": "", "jwe_backend": "aws", "aws_region": "us-east-1", "aws_kms_key_id": "k"},
    {"cloud_provider": "gcp", "gcp_project_id": "p1", "gcp_storage_bucket": "", "gcp_kms_key_name": "projects/p1/locations/global/keyRings/r/cryptoKeys/k"},
    {"cloud_provider": "gcp", "gcp_project_id": "p1", "gcp_storage_bucket": "b", "gcp_kms_key_name": ""},
    {"cloud_provider": "gcp", "gcp_project_id": "", "gcp_storage_bucket": "b", "gcp_kms_key_name": "projects/p1/locations/global/keyRings/r/cryptoKeys/k"},
    {"whatsapp_app_secret": "token-duplicado", "whatsapp_token": "token-duplicado"},
    {"ia_backend": "simulada"},
    {"gemini_api_key": ""},
])
def test_produccion_rechaza_configuracion_insegura_o_incompleta(cambio):
    with pytest.raises(ValidationError):
        _prod(**cambio)


def test_schema_version_esperada_se_mantiene_en_26():
    assert _prod().schema_version_esperada == 26


def test_produccion_acepta_perfiles_azure_aws_gcp_y_s3_completos():
    assert _prod().storage_backend == "azure"

    aws = _prod(
        cloud_provider="aws",
        aws_region="us-east-1",
        s3_bucket="acredittia-docs",
        aws_kms_key_id="arn:aws:kms:us-east-1:123456789012:key/k1",
    )
    assert aws.storage_backend == "aws" and aws.jwe_backend == "aws"

    gcp = _prod(
        cloud_provider="gcp",
        gcp_project_id="acredittia-prod",
        gcp_storage_bucket="acredittia-docs",
        gcp_kms_key_name="projects/acredittia-prod/locations/global/keyRings/r/cryptoKeys/k",
    )
    assert gcp.storage_backend == "gcp" and gcp.secret_backend == "gcp"

    minio_plus_aws = _prod(
        cloud_provider="custom",
        storage_backend="s3",
        s3_bucket="acredittia-docs",
        s3_endpoint_url="http://minio:9000",
        jwe_backend="aws",
        aws_region="us-east-1",
        aws_kms_key_id="arn:aws:kms:us-east-1:123456789012:key/k1",
    )
    assert minio_plus_aws.storage_backend == "s3"


def test_error_validacion_no_expone_secretos():
    secreto = "secreto-super-privado-no-filtrar-en-logs"
    with pytest.raises(ValidationError) as err:
        _prod(jwt_secret=secreto, seed_demo_enabled=True)
    assert secreto not in str(err.value)


def test_produccion_exige_arco_hmac_secret_propio_y_distinto():
    with pytest.raises(ValidationError, match="ARCO_HMAC_SECRET"):
        _prod(arco_hmac_secret="")
    with pytest.raises(ValidationError, match="ARCO_HMAC_SECRET"):
        _prod(arco_hmac_secret="corta")
    with pytest.raises(ValidationError, match="ARCO_HMAC_SECRET"):
        _prod(arco_hmac_secret="clave-produccion-segura-con-mas-de-32-bytes!")


def test_get_reviewer_bloquea_simulado_en_produccion(monkeypatch):
    from app.services.platform import ia as ia_svc

    monkeypatch.setattr(ia_svc.settings, "app_env", "production")
    monkeypatch.setattr(ia_svc.settings, "ia_backend", "gemini")
    monkeypatch.setattr(ia_svc.settings, "gemini_api_key", "")
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        ia_svc.get_reviewer()

    monkeypatch.setattr(ia_svc.settings, "ia_backend", "simulada")
    with pytest.raises(RuntimeError, match="entorno"):
        ia_svc.get_reviewer()
