# Guía de conexión de integraciones: WhatsApp Business y BUK RR.HH.

Esta guía explica paso a paso cómo conectar **WhatsApp Business Cloud API** y **BUK RR.HH.** en ACREDITTIA, cómo validar la puesta en marcha y cómo apagar cualquiera de los canales en menos de un minuto si algo falla.

> **Seguridad:** Ningún secreto (API Key de Buk, Access Token de Meta ni App Secret) se guarda en PostgreSQL ni en el frontend. Las credenciales por empresa se escriben directamente en la bóveda criptográfica (`SecretWriter`) y nunca vuelven a mostrarse tras guardarse.

---

## 1. Requisitos previos en infraestructura (operaciones)

Antes de que una empresa conecte WhatsApp, el entorno productivo de la API debe tener definidas estas variables (vía Key Vault / Secrets Manager / Container App secrets, nunca en el repositorio):

- `SECRET_BACKEND`: `keyvault`, `aws` o `gcp` (nunca `local` en producción).
- `WORKER_DATABASE_URL`: conexión del worker con rol `acredittia_worker`.
- `WHATSAPP_APP_SECRET`: **App Secret** de la aplicación de Meta (debe ser distinto de cualquier `access_token`).
- `WHATSAPP_VERIFY_TOKEN`: token aleatorio compartido para el handshake `GET /api/v1/webhooks/whatsapp`.
- `ARCO_HMAC_SECRET`: secreto independiente de `JWT_SECRET` (mínimo 32 bytes) para el registro de supresión Ley 21.719.
- `NEXT_PUBLIC_APP_ENV=production` en el build del frontend (oculta el botón de simulación `Probar Sync`).
- `SCHEMA_VERSION_ESPERADA=24` (sin migraciones SQL adicionales).

---

## 2. Preparación en Meta (WhatsApp Business Cloud API)

### 2.1 Obtener WABA ID y Phone Number ID
1. Ingresa a **Meta Business Suite** → **Configuración del negocio** → **Cuentas de WhatsApp**.
2. Selecciona (o crea) la cuenta de WhatsApp Business (**WABA**) de la empresa y copia el **Identificador de cuenta de WhatsApp Business** (`waba_id`, 5 a 25 dígitos).
3. En **Meta for Developers** → tu aplicación → **WhatsApp** → **Configuración de la API**, selecciona el número remitente verificado y copia el **Identificador de número de teléfono** (`phone_number_id`, 5 a 25 dígitos).
   - Cada `phone_number_id` y `waba_id` solo puede pertenecer a una empresa dentro de ACREDITTIA (`409 IDENTIFICADOR_WA_EN_USO` si ya está asignado).

### 2.2 Crear System User y token permanente
1. En **Meta Business Suite** → **Configuración del negocio** → **Usuarios** → **Usuarios del sistema**, crea un usuario del sistema con rol **Empleado** (mínimo privilegio).
2. Asígnale la **App de Meta** y la **Cuenta de WhatsApp (WABA)** con control completo para mensajería.
3. Genera un **Token de acceso permanente** con los permisos:
   - `whatsapp_business_messaging`
   - `whatsapp_business_management`
4. Guarda el token en un lugar seguro temporal hasta cargarlo en ACREDITTIA (nunca lo pegues en tickets, correos ni archivos del repositorio).

### 2.3 Obtener App Secret y configurar el Webhook
1. En **Meta for Developers** → **Configuración de la app** → **Básica**, copia la **Clave secreta de la app** (`WHATSAPP_APP_SECRET`) y cárgala en el gestor de secretos del entorno (nunca es igual al token del System User).
2. En **WhatsApp** → **Configuración** → **Webhooks**, configura:
   - **URL de devolución de llamada:** `https://<TU_DOMINIO_API>/api/v1/webhooks/whatsapp`
   - **Token de verificación:** el mismo valor configurado en `WHATSAPP_VERIFY_TOKEN`.
3. Haz clic en **Verificar y guardar**. ACREDITTIA validará el handshake con `GET /api/v1/webhooks/whatsapp`.
4. En **Campos del webhook**, suscríbete al campo **`messages`** (permite recibir estados de entrega `sent`, `delivered`, `read` y `failed`).
   - ACREDITTIA **no** almacena mensajes entrantes de usuarios ni responde automáticamente con IA; solo registra metadatos técnicos mínimos de entrega (`wamid`, `status`, `timestamp`, `error_codes`).

### 2.4 Crear y aprobar una plantilla `UTILITY` en `es_CL`
1. En **WhatsApp Manager** → **Plantillas de mensajes** → **Crear plantilla**:
   - **Categoría:** `UTILITY` (Utilidad).
   - **Idioma:** Español (Chile) (`es_CL`).
   - **Nombre:** minúsculas, dígitos y guion bajo (ejemplo: `alerta_acredittia`).
2. Define el cuerpo según los parámetros que decida la empresa (ACREDITTIA soporta cualquier subconjunto de `empresa`, `evento`, `resumen` en el orden configurado en `template_params`), por ejemplo:
   > `Hola {{1}}, tienes una nueva notificación de {{2}}: {{3}}.`
3. Envía la plantilla a revisión y espera el estado **`APPROVED`**.
   - **Estado "listo para conectar":** si aún no tienes plantilla aprobada, puedes dejar el campo **Plantilla de alerta** vacío en ACREDITTIA. La conexión se validará sin error y no enviará mensajes hasta que indiques una plantilla aprobada.

---

## 3. Preparación en BUK RR.HH.

1. Identifica el **subdominio** de tu portal BUK Chile: si ingresas a `https://<tu-empresa>.buk.cl`, el subdominio es `<tu-empresa>` (solo minúsculas, dígitos y guiones).
2. En BUK, ve a **Configuración** → **Accesos API** → **Crear nueva API Key**.
3. Otorga únicamente permiso de **lectura sobre Empleados** (`/api/v1/chile/employees/active`). No se requieren permisos de escritura ni descarga de documentos.
4. Copia la API Key generada.

> **Alcance de BUK en ACREDITTIA:** el conector de BUK **solo importa trabajadores activos** (RUT, nombre y cargo) y actualiza la nómina de períodos laborales abiertos. No descarga liquidaciones, contratos ni PDFs, y nunca modifica documentos ni evidencia ya cargada. Los trabajadores suprimidos por Ley 21.719 (ARCO+) nunca vuelven a importarse.

---

## 4. Carga en ACREDITTIA (`/integraciones` y `/config`)

### 4.1 Conectar BUK RR.HH.
1. Inicia sesión como **Empresa** o **Administrador** y abre **Integraciones** (`/integraciones`).
2. En la tarjeta **BUK · Recursos Humanos**, haz clic en **Integrar con BUK**.
3. Completa:
   - **Subdominio de BUK:** `<tu-empresa>` (verifica la vista previa `https://<tu-empresa>.buk.cl/api/v1/chile`; puedes probar tu clave en vivo en `https://<tu-empresa>.buk.cl/apidocs`).
   - **API Key de BUK:** pega la clave generada en BUK (campo de solo escritura).
   - **Frecuencia:** `manual`, `diaria`, `cada_6h` o `tiempo_real`.
4. Guarda. La integración nace en estado **Desconectada** con la insignia **Llave en bóveda**.
5. Haz clic en **Activar** y luego en **Sincronizar ahora**.
6. Revisa **Logs** para confirmar el estado `exito` y la cantidad de trabajadores sincronizados.

### 4.2 Conectar WhatsApp Business API
1. En **Integraciones** (`/integraciones`), ubica **WhatsApp Business API** y haz clic en **Conectar**.
2. Completa:
   - **Phone Number ID:** `<PHONE_NUMBER_ID>`
   - **WABA ID:** `<WABA_ID>`
   - **Plantilla de alerta:** nombre exacto aprobado en Meta (o déjalo vacío si sigue pendiente).
   - **Idioma de plantilla:** `es_CL`.
   - **Parámetros de la plantilla:** marca los huecos que espera tu plantilla (`empresa`, `evento`, `resumen`).
   - **Destinatarios E.164:** números autorizados en formato internacional (ejemplo: `+56912345678`), uno por línea.
   - **Access Token de Meta:** token permanente del System User (solo escritura).
3. Guarda, haz clic en **Activar** y luego en **Sincronizar** para verificar conectividad y estado `APPROVED` de la plantilla.
4. Verifica en la tarjeta **Estado de webhooks** que **WhatsApp Business API** aparezca como **Activo**.
5. Para habilitar el envío de alertas por evento, ve a **Configuración** (`/config`) → **Preferencias de notificación** y marca la columna **WhatsApp** únicamente en los eventos deseados (por defecto viene desactivada en todos los eventos).

---

## 5. Validación controlada (script de humo)

El repositorio incluye `backend/scripts/smoke_camino_b.py` (excluido de `pytest`). Exige `SMOKE_ALLOW_LIVE=1` y nunca imprime tokens ni RUTs. Carga las variables sensibles con `read -s` (o un archivo con `chmod 600`) para no dejarlas en el historial del shell:

```bash
set +o history
export SMOKE_ALLOW_LIVE=1
export SMOKE_BASE_URL="https://<TU_DOMINIO_API>"
read -rs -p "SMOKE_AUTH_TOKEN: " SMOKE_AUTH_TOKEN; echo; export SMOKE_AUTH_TOKEN
read -rs -p "SMOKE_WA_VERIFY_TOKEN: " SMOKE_WA_VERIFY_TOKEN; echo; export SMOKE_WA_VERIFY_TOKEN
export SMOKE_CONTRATO_ID="<UUID_CONTRATO>"
export SMOKE_PERIODO_ID="<UUID_PERIODO>"
export SMOKE_WA_INTEGRACION_ID="<UUID_INTEGRACION_WA>"

# 1. Salud, esquema 25 y bloqueo 403 (SIMULACION_NO_PERMITIDA) en producción
python backend/scripts/smoke_camino_b.py --step readiness

# 2. Handshake y rechazo de firma inválida en webhook de WhatsApp
python backend/scripts/smoke_camino_b.py --step wa-webhook

# 3. Validación en vivo de WhatsApp (una vez aprobada la plantilla de la empresa)
python backend/scripts/smoke_camino_b.py --step wa-live

# 4. Importación en vivo de trabajadores desde BUK (tenant piloto)
python backend/scripts/smoke_camino_b.py --step buk-live
```

---

## 6. Apagado rápido y rollback

### Apagado inmediato (< 1 minuto, sin redespliegue)
- **Pausar un canal:** en `/integraciones`, haz clic en **Pausar** en la tarjeta de BUK o en la fila de WhatsApp (cambia el estado a `desconectada`).
- **Desactivar solo envíos WhatsApp:** en `/config` → **Preferencias de notificación**, desmarca `WhatsApp` en los eventos activos.
- **Rotar una credencial expirada (`CREDENCIAL_EXPIRADA` / error 190):** haz clic en **Configurar**, escribe el nuevo secreto (el anterior nunca se muestra), guarda y vuelve a activar.
- **Desconectar y borrar el secreto de bóveda:** haz clic en **Desconectar** (elimina la integración y el secreto asociado en la bóveda).
- **Continuidad garantizada:** los correos electrónicos siguen funcionando normalmente y la carga manual de documentos en certificación laboral (CA 13) nunca depende de BUK ni de Talana.

### Rollback de versión (< 5 minutos)
Si se requiere volver a la imagen anterior sin reconstruirla ni sobrescribir el tag, ejecuta `infra/scripts/deploy_update.ps1` con `-SkipBuild` apuntando al tag previo:

```powershell
.\infra\scripts\deploy_update.ps1 -Provider azure -ImageTag <TAG_ANTERIOR> -SkipBuild
```

No existe rollback de base de datos porque el esquema se mantiene en `SCHEMA_VERSION=24`.
