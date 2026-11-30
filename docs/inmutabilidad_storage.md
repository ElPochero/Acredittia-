# Inmutabilidad de Almacenamiento Multi-Cloud (WORM, Versionado y Soft-Delete)

Guía operacional para reforzar a nivel de infraestructura la inmutabilidad que la aplicación y PostgreSQL (`21_integridad_inmutabilidad.sql`) aplican sobre documentos aprobados y períodos laborales cerrados.

> [!NOTE]
> Estas políticas protegen el bucket/contenedor ante credenciales comprometidas o borrados manuales fuera de la API. Actívalas en ambientes de `staging` y `production` después de desplegar la migración `v21`.

---

## 1. Microsoft Azure Blob Storage (`STORAGE_BACKEND=azure`)

Cuenta de producción referenciada en `infra/azure/*.yaml`: `acredittiablobs` / contenedor `docs`.

### Versioning y Soft-Delete de Blobs (mínimo 365 días)
```bash
az storage account blob-service-properties update \
  --account-name acredittiablobs \
  --enable-versioning true \
  --enable-delete-retention true \
  --delete-retention-days 365
```

### Política de Inmutabilidad (WORM) a nivel de versión o contenedor
Para contenedores con retención legal de auditoría laboral (ej. 5 años = 1825 días en Chile):
```bash
# 1. Habilitar version-level immutability en el contenedor (para no bloquear purga de tmp/)
az storage container create \
  --account-name acredittiablobs \
  --name docs \
  --enable-vlw true

# 2. Política por defecto de retención temporal (unlocked hasta validar en staging; luego --lock)
az storage container immutability-policy create \
  --account-name acredittiablobs \
  --container-name docs \
  --period 1825
```
*Importante:* Mantener los archivos temporales `tmp/` en un contenedor separado o excluirlos de políticas bloqueadas, ya que `purgar_temporales` (`tasks.py`) los elimina a las 24 horas.

---

## 2. Amazon S3 (`STORAGE_BACKEND=aws`)

```bash
# 1. Versionado obligatorio para Object Lock
aws s3api put-bucket-versioning \
  --bucket acredittia-docs \
  --versioning-configuration Status=Enabled

# 2. Object Lock por defecto en modo COMPLIANCE o GOVERNANCE (1825 días)
aws s3api put-object-lock-configuration \
  --bucket acredittia-docs \
  --object-lock-configuration '{
    "ObjectLockEnabled": "Enabled",
    "Rule": {
      "DefaultRetention": {
        "Mode": "GOVERNANCE",
        "Days": 1825
      }
    }
  }'
```

---

## 3. Google Cloud Storage (`STORAGE_BACKEND=gcp`)

```bash
# 1. Versionado de objetos + retención mínima (en segundos; 1825d = 157680000s)
gcloud storage buckets update gs://acredittia-gcp \
  --versioning \
  --retention-period=157680000s \
  --soft-delete-duration=30d
```
Para bloquear de forma irreversible en producción tras validar:
```bash
gcloud storage buckets update gs://acredittia-gcp --lock-retention-period
```

---

## 4. Verificación Offline de Paquetes DIP, BagIt (RFC 8493) y Firma de Manifiesto

Tanto `GET /api/v1/exportar/zip` como `GET /api/v1/periodos/{periodo_id}/paquete-auditoria` firman `MANIFEST.json` (`signature.alg`: `HS256` o `EdDSA` mediante `EVIDENCE_SIGNING_KEY`).

Con `?formato=bagit` el archivo ZIP sigue la especificación **IETF RFC 8493**:
- `bagit.txt` (`BagIt-Version: 1.0`, `Tag-File-Character-Encoding: UTF-8`)
- `bag-info.txt` (`Payload-Oxum`, `Bagging-Date`, `External-Identifier`)
- `data/...` (archivos de evidencia)
- `manifest-sha256.txt` (hashes de cada archivo bajo `data/`)
- `MANIFEST.json` + `MANIFEST.sig.json` + `tagmanifest-sha256.txt`

Verificación rápida de sumas en Linux/macOS dentro de la carpeta descomprimida:
```bash
sha256sum -c manifest-sha256.txt && sha256sum -c tagmanifest-sha256.txt
```
Y vía Python usando `app.services.platform.firma_evidencia.verificar_manifiesto_obj(json.loads(...))`.
