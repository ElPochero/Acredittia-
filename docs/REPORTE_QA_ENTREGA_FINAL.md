# Reporte Final de Ejecución QA (Caja Negra) — Entrega Final Plataforma ACREDITTIA

> **Documento base:** `plan_test_qa_entrega_final.md` + Matrices `02`, `03` y `04` (`122` casos granulares `TC-M1-01` a `TC-M11-06`).
> **Objetivo:** Documentar con evidencia reproducible todo defecto funcional, dato mockeado/ficticio, botón inoperante, error de consola/red, fallo del motor IA o brecha de seguridad/RBAC detectado antes de la entrega final a la empresa.
> **Nota de fixtures:** Se ejecutaron los `69` archivos de `Set_Archivos_QA_IA_Acredittia.zip`. La carpeta externa `ACREDITTIA OFICIAL/DEMO HUALPEN - Documentos/` y los extras `Requerimientos de Contrato.*` no estaban presentes en el zip; los flujos de `TC-M6-03`, `TC-M6-23`, `TC-M10-11` y `TC-M10-12` se cubrieron con archivos equivalentes del zip (anotado en cada caso).

---

## 1. Resumen de Ejecución

| Campo | Valor |
|---|---|
| **Responsable QA** | Locmat (ejecución asistida con Antigravity + subagentes `/browser` y terminal local) |
| **Fecha inicio / fin** | `2026-12-04` / `2026-12-04` |
| **Commit / Rama probada (`Acredittia-`)** | `bb03191` / `Dev_4` |
| **Versión esquema verificada (`/health/esquema`)** | `25` (`migrate.run --verificar` reporta desfase por constante hardcoded `24` — ver `QA-014`) |
| **Suite automatizada (`pytest` / `gate crítico` / `lint` / `test:landing` / `build`)** | **PARCIAL / FAIL en `build`**: `pytest` full **`680/680 PASS`**, gate crítico **`104/104 PASS`**, `npm run lint` **`0` errores**, `test:landing` **`9/9 PASS`**, `npm run build` **`FAIL`** (host Windows `next/font` `JetBrains_Mono`; contenedor Linux volumen `/web/node_modules` sin `@types/react-dom`) |
| **Total casos del plan (122)** | **122 evaluados**: **`53` PASS** · **`57` FAIL** · **`10` PARCIAL (con observaciones/bugs menores)** · **`2` EXCLUIDOS pasivos verificados sin crash (`TC-M5-07`, `TC-M6-19`)** |
| **Conteo de Hallazgos por Severidad** | **`12` P0 (Bloqueantes Go/No-Go)** · **`18` P1 (Altos)** · **`14` P2 (Medios)** · **`4` P3 (Bajos)** = **`48` hallazgos documentados** |
| **Dictamen Formal de Entrega** | **`NO-GO`** (existen `12` defectos P0 abiertos: fugas de credenciales/RBAC, mutación cross-tenant del catálogo global, endpoints IA devolviendo datos ficticios/mock, mocks hardcodeados en UI EMSIPOR y Certificación Laboral, y fallos HTTP 500 + matriz vacía en Certificación Laboral) |

---

## 2. Registro de Defectos, Datos Mockeados y Funciones Rotas

### 2.1 Bloqueantes `P0` (No-Go Inmediato)

| ID Hallazgo | ID Caso (`TC-...`) | Módulo / Ruta URL | Tipo | Severidad | Rol / Cuenta | Descripción Exacta + Pasos para Reproducir | Resultado Actual vs Esperado | Evidencia |
|---|---|---|---|---|---|---|---|---|
| **QA-001** | `TC-M6-08` | `GET /api/v1/contratos/{cid}/plataformas/{pid}/usuarios/{uid}/password` | `SEGURIDAD/RBAC` | **P0** | `visor`, `rrhh` | Crear credencial en Bóveda JWE como `company` y consultar `GET .../usuarios/{uid}/password` autenticado como `qa.visor@demospa.cl` (`visor`) y `qa.rrhh@demospa.cl` (`rrhh`). | **Actual:** Devuelve `HTTP 200 OK` con la **contraseña en texto plano** (`{"password": "..."}`) tanto a `visor` como a `rrhh`. **Esperado:** `HTTP 403 Forbidden` para roles no autorizados. | Prueba terminal `phase2_security_verify.py`: `visor -> 200 LEAKED_PASSWORD=True`, `rrhh -> 200 LEAKED_PASSWORD=True` (`tenantb -> 404`). |
| **QA-002** | `TC-M7-05` | `POST/PATCH/DELETE /api/v1/requisitos/templates` | `SEGURIDAD/RBAC` | **P0** | `company` (Tenant A y Tenant B) | Como Tenant A (`demo@acredittia.cl`) crear plantilla con `POST /api/v1/requisitos/templates`. Luego como Tenant B (`qa.tenantb@elsaltospa.cl`) listar, `PATCH` y `DELETE` ese `template_id`. | **Actual:** Se crea con `company_id: null, es_estandar: true` (catálogo global); Tenant B la ve, la renombra (`PATCH -> 200 OK`) y la desactiva (`DELETE -> 200 OK`). Cualquier tenant puede corromper el catálogo global de requisitos. **Esperado:** Aislamiento por `company_id` y protección de catálogo estándar global. | Prueba API `phase2_security_verify.py`: `TENANTB_SEES=1`, `TENANTB_PATCH=200`, `TENANTB_DELETE=200`. |
| **QA-003** | `TC-M6-10` | `POST /api/v1/contratos/{cid}/compartir` | `SEGURIDAD/RBAC` | **P0** | `company` | Enviar `POST /api/v1/contratos/{cid}/compartir` con `{"email":"esc.admin@demospa.cl","nombre":"Esc Admin","role":"admin"}`. | **Actual:** El endpoint **no valida allowlist de roles** e intenta ejecutar `INSERT INTO users (..., role='admin', company_id=...)`, estrellándose con **`HTTP 500 Internal Server Error`** (`psycopg.errors.CheckViolation: ck_users_company`) y filtrando el hash Argon2id en el log del servidor. Además con `role="visor"` devuelve `_dev_clave` en el JSON de respuesta. **Esperado:** Rechazo explícito `400/403/422` sin intentar insertar `admin` ni exponer claves temporales. | `docker compose logs api`: `CheckViolation: ck_users_company`; response JSON `200` contiene `_dev_clave`. |
| **QA-004** | `TC-M6-03` | `POST /api/v1/ia/extraer-contrato` | `MOCK` | **P0** | `company` | Subir `imagen_en_blanco_rechazo.png` (imagen blanca vacía), `imagen_paisaje_irrelevante_rechazo.jpg` y `Contrato_Servicio_Transporte_Minero_Vigencia_Monto.docx` a `/ia/upload-url` (`proposito=contrato`) + `/ia/extraer-contrato`. | **Actual:** Los tres jobs terminan en `status="done"`, `resultado="validado"` (`confianza=0.83–0.89`) devolviendo **datos ficticios hardcodeados** (`mandante: "Antofagasta Minerals"`, `contratista: "Mantenimiento Electromecánico Planta Andina"`, `faena_nombre: "Antucoya"`), incluso para una imagen en blanco y un paisaje. **Esperado:** Extracción real con Gemini del contenido del archivo y rechazo de imágenes irrelevantes/en blanco. | `phase2_ia_results.json` + `check_ia_jobs.py`: jobs `92b5d790`, `56751062` (`neg_blanco_png` → `validado` `0.894`), `fec45abd`. |
| **QA-005** | `TC-M8-06` | `POST /api/v1/ia/extraer-sujeto` (`tipo="padron"`) | `MOCK` | **P0** | `company` | Subir `Padron_Vehicular_Con_Reflejo.jpg` (Minibús Toyota Hiace 2023, Patente `TBCV-90`) a `/ia/upload-url` (`proposito=padron`) + `/ia/extraer-sujeto`. | **Actual:** Job `e23d65e2` devuelve `status="done", resultado="validado", confianza=0.892` con **vehículo completamente inventado**: `marca: "Mercedes-Benz", modelo: "Axor 3344", anio: 2014, patente: "TWZT78"`. **Esperado:** Extracción OCR/Vision real del padrón subido (`TBCV-90`, Toyota Hiace). | `check_ia_jobs.py`: salida real de `GET /api/v1/ia/revisiones/e23d65e2-27e6-4535-abf3-8acd9d926de2`. |
| **QA-006** | `TC-M6-21` | `POST /api/v1/ia/extraer-carpeta-arranque` | `MOCK` | **P0** | `company` | Subir los 5 archivos de `02_Carpeta_de_Arranque/` incluyendo `Carpeta_Arranque_Corrupta.pdf` y `Carpeta_Arranque_Encriptada_Pass1234.pdf` (cifrado con clave). | **Actual:** PDF válido, DOCX, PDF corrupto y PDF encriptado devuelven todos `status="done", resultado="validado"` (`confianza=0.86–0.89`) con una lista base simulada (`Permiso de Circulación`, `SOAP`, `Revisión Técnica`, `Mantención Preventiva`). No procesa PDF/DOCX con IA ni rechaza archivos corruptos o encriptados. **Esperado:** Extracción real para PDF/DOCX y error controlado (sin aprobar) en archivos corruptos/cifrados. | `check_ia_jobs.py`: jobs `824f8293`, `42300514`, `8fb6de09` (corrupto), `8b8622db` (encriptado). |
| **QA-007** | `TC-M8-07` | `/personal/[id]` (`SubjectDetail` — bloque EMSIPOR) | `MOCK` | **P0** | `company` | Crear trabajador nuevo `Juan Pablo Soto Morales` (`17.654.321-3`) con `Conduce=true` y **sin ningún documento subido** (`0/12` contrato, `0/9` EMSIPOR). Abrir `/personal/{id}`. | **Actual:** La tarjeta `EMSIPOR · Licencia Interna Mina` muestra datos inventados hardcodeados: **Estado `Vigente`, `N° LIM: LTM-2025-0412`, `Vence: 2027-03-15`**. **Esperado:** Estado pendiente / campos vacíos hasta cargar licencia real. | Captura `/browser` M8 `step_66.png` (`/personal/98c22bb2-4fa6-4415-af56-cee975ce259c`). |
| **QA-008** | `TC-M9-03`, `TC-M9-04` | `/certificacion-laboral/[id]` (cabecera y Tab `Documentos requeridos`) | `MOCK` | **P0** | `company`, `adc`, `rrhh` | Abrir `/certificacion-laboral/[id]` en `CTR-2026-088` y `QA-PLT-001` (sin ADC/RR.HH. asignados) y revisar `Periodo Septiembre 2026`. | **Actual:** Cabecera muestra responsables ficticios fijos **`Andrea Castillo (ADC)`** y **`María Fernández (RR.HH.)`** ignorando asignaciones reales. En `Periodo Septiembre 2026`, el enlace `"Ver"` del documento cargado apunta al placeholder **`https://demo.url/`**. **Esperado:** Responsables reales (o vacío) y URL firmada real de blob. | Captura `/browser` M9 `step_18.png`, `step_28.png`. |
| **QA-009** | `TC-M9-04` | `/certificacion-laboral/[id]` (`GET /api/v1/periodos/{pid}/matriz`) | `ROTO` | **P0** | `company`, `adc`, `rrhh` | Abrir Tab `"Documentos requeridos"` en períodos abiertos (`Enero 2027`, `Octubre 2026`, `QA-PLT-001`) y crear período nuevo (`POST /contratos/{cid}/periodos`). | **Actual:** Aunque `Dashboard` contabiliza `40` obligaciones (`10` requisitos), `GET /periodos/{pid}/matriz` devuelve **`"requisitos": []`** y `sujeto_id: "None"` (`"Desconocido"`), dejando la pestaña en **`(0 obligaciones)`**, CSV vacío (`51 B`) y Vista Matriz sin columnas ni celdas interactivas. Además `POST /periodos/{pid}/documentos-requeridos` devuelve **`HTTP 500 Internal Server Error`**. **Esperado:** Matriz poblada con los 10 requisitos por defecto y celdas interactivas. | Captura `/browser` M9 `step_24.png`; terminal `certlab_bagit_verify.py` (`ADD DOC-REQ: 500`). |
| **QA-010** | `TC-M9-01`, `TC-M9-03` | `/certificacion-laboral` y `/certificacion-laboral/[id]` | `ROTO` | **P0** | `company` | Filtrar por `Select Estado` (`activo`/`en_revision`/`cerrado`) en `/certificacion-laboral`, o abrir detalle de contratos `CTR-2026-088`/`QA-PLT-001`. | **Actual:** `GET /api/v1/certificacion-laboral/contratos?estado=...` falla con **`HTTP 500` sin cabeceras CORS** (dejando 0 contratos); `GET /certificacion-laboral/contratos/{id}` y `/periodos` fallan intermitentemente con **`HTTP 500` / CORS**, mostrando `"Contrato no encontrado"`. **Esperado:** `200 OK` estable. | Sesión `/browser` M9 (`7fa324bc`), Network logs + `step_10.png`. |
| **QA-011** | `TC-M9-02` | `/certificacion-laboral` Tab `Mis pendientes` (`GET /api/v1/certificacion-laboral/mis-pendientes`) | `SEGURIDAD/RBAC` | **P0** | `rrhh` | Iniciar sesión como `qa.rrhh@demospa.cl` (asignado únicamente a `CTR-2026-088`) y abrir Tab `Mis pendientes`. | **Actual:** `Mis contratos` muestra correctamente `1` contrato, pero `Mis pendientes` expone **`578` ítems de los 4 contratos** de la empresa (incluidos 3 contratos fuera de su alcance) y degrada severamente el navegador. **Esperado:** Filtrado estricto al contrato asignado al rol `rrhh`. | Captura `/browser` M9 `step_57.png`. |
| **QA-012** | `TC-M6-20` | `/contratos/[id]` Tab `Alertas IA` | `MOCK` | **P0** | `company` | Abrir Tab `Alertas IA` en `CTR-2026-088`. | **Actual:** Precarga **7 encargados/correos ficticios hardcodeados** (`carolina.rojas@demospa.cl`, `luis.pizarro@demospa.cl`, `felipe.araya@demospa.cl`, `rrhh@acredittia.cl`, `marcelo.diaz@demospa.cl`, `andrea.castillo@demospa.cl`, `jose.soto@demospa.cl`) y una alerta hardcodeada con fecha pasada (`"Póliza SOAP vence en 18 días... 01/10/2026"` frente a `"Vencido hace 29 días"`). **Esperado:** Cero correos/alertas hardcodeados. | Captura `/browser` M6 `step_172.png`. |

---

### 2.2 Altos `P1` (Corrección Requerida Antes de Entrega)

| ID Hallazgo | ID Caso (`TC-...`) | Módulo / Ruta URL | Tipo | Severidad | Rol / Cuenta | Descripción Exacta + Pasos para Reproducir | Resultado Actual vs Esperado | Evidencia |
|---|---|---|---|---|---|---|---|---|
| **QA-013** | Fase 0 (`build`) | `frontend/` (`npm run build`) | `ROTO` | **P1** | DevOps | Ejecutar `npm run build` en Windows host y `docker compose exec web npm run build` en contenedor Linux. | **Actual:** Falla en Windows por `next/font/google` (`JetBrains_Mono`: `TypeError: Cannot read properties of null (reading '1')`) y en contenedor Docker por volumen anónimo `/web/node_modules` desactualizado sin `@types/react-dom` (`Sidebar.tsx:5`). **Esperado:** Build de producción verde (24/24 rutas). | Logs `task-47` y `task-54`. |
| **QA-014** | Fase 0 (`migrate`) | `backend/migrate/run.py` + `app/database.py` | `ROTO` | **P1** | DevOps | Ejecutar `docker compose exec api python -m migrate.run --verificar`. | **Actual:** Falla con exit code `1` (`Versión de esquema detectada: 25 (esperada 24) — ERROR Esquema desfasado`) porque `SCHEMA_VERSION` en código sigue en `24` mientras BD y `.env` están en `25`. **Esperado:** Exit `0` con `SCHEMA_VERSION = 25`. | Log `task-37` + `backend/migrate/run.py:38-48`. |
| **QA-015** | `TC-M10-04`, `TC-M10-05`, `TC-M10-07` | Motor IA v2 (`worker` / `app/services/platform/ia.py`) | `IA` | **P1** | `company` | Ejecutar lote de 37 validaciones reales con `GEMINI_MODEL=gemini-3.8-flash` y cadena fallback. | **Actual:** `gemini-3.8-flash` excede timeout (~120s) repetidamente (`9` timeouts), cae a `gemini-4-hydrogen`, y ante respuesta JSON levemente malformada (`6` `JSONDecodeError`), `revisar()` lanza `RuntimeError` marcando el job como `failed` en vez de reintentar con `gemini-3.5-flash-lite` (`6/37` jobs fallidos: `Leasing`, `Grúa Izaje`, `DOC03`, `DOC04`, `ID01`, `ID02`). **Esperado:** Fallback completo ante `JSONDecodeError` y timeout reducido para evitar jobs `failed`. | Logs `worker`: `TIMEOUT_38=9`, `FALLBACK_EVENTS=29`, `HTTP_429=25`, `JSON_DECODE_ERR=6`; `steps/248/output.txt`. |
| **QA-016** | `TC-M8-10` | `/personal/[id]` (`SubjectDetail` — Reutilización Documental) | `SEGURIDAD/RBAC` | **P1** | `company` | Asignar trabajador con examen médico (`Certificado de Salud y Examen de Altura`) a un 2° contrato y abrir su ficha. | **Actual:** El panel `"Documentos de otras acreditaciones"` **ofrece reutilizar el examen médico** (viola restricción Ley 21.719); además pulsar `"Reutilizar"` falla con `HTTP 400` (`"El documento origen no tiene archivo físico disponible"`). **Esperado:** Exámenes médicos excluidos de reutilización entre contratos; documentos legales vigentes reutilizables 1-clic. | Capturas `/browser` M8 `step_105.png`, `step_107.png`. |
| **QA-017** | `TC-M2-12`, `TC-M4-04` | `/contratos`, `/alertas`, `BottomNav` (móvil `375px`) | `SEGURIDAD/RBAC` | **P1** | `rrhh` | Iniciar sesión como `qa.rrhh@demospa.cl` y navegar a `/contratos`, `/alertas`, `/dashboard`, `/personal` y móvil `375x812`. | **Actual:** `rrhh` entra sin redirección a `/contratos` (ve botón `+ Nuevo contrato`) y a `/alertas` (donde puede `Resolver`/`Reabrir` `200 OK`); `/dashboard` y `/personal` muestran flash de datos antes de redirigir; `BottomNav` móvil expone los 6 accesos completos. **Esperado:** Restricción consistente por rol en rutas y menús. | Sesión `/browser` M2 (`17dd8d65`) y M4 (`step_119.png`). |
| **QA-018** | `TC-M6-*`, `TC-M8-*`, `TC-M9-*`, `TC-M4-*` | UI Global (`visor` en `/contratos`, `/personal`, `/equipos`, `/certificacion-laboral`, `/alertas`, `/calendario`, `/reportes`) | `SEGURIDAD/RBAC` | **P1** | `visor` | Iniciar sesión como `qa.visor@demospa.cl` y recorrer pantallas operativas. | **Actual:** Aunque el backend bloquea mutaciones con `403`, el frontend **mantiene visibles y habilitados** botones de creación, edición, borrado, carga, agendamiento, programación y los 28 botones de dictamen ADC en Certificación Laboral. **Esperado:** Ocultar o deshabilitar toda acción de escritura para `visor`. | Capturas M6 `step_202.png`, M8 `step_122-126.png`, M9 `step_71.png`, M4 `step_112.png`. |
| **QA-019** | `TC-M4-04`, `TC-M4-08`, `TC-M4-12` | Backend FastAPI CORS en respuestas `403`/`500` | `ROTO` | **P1** | `visor`, `contract_admin`, `rrhh` | Disparar cualquier petición `403` o `500` desde `http://localhost:3000` hacia `http://localhost:8001`. | **Actual:** Las respuestas de error (`403` y `500`) no incluyen cabecera `Access-Control-Allow-Origin`, generando errores `CORS policy` en consola JS y toasts genéricos `"No se pudo contactar con el servidor"`. **Esperado:** Cabeceras CORS presentes también en handlers de error. | Sesiones `/browser` M4 y M9 (`ConsoleError` CORS). |
| **QA-020** | `TC-M5-03` | `/admin` (`POST /api/v1/admin/companies/{id}/reset-demo`) | `ROTO` | **P1** | `admin` | Pulsar `"Reiniciar demo"` en `DEMO SpA` y confirmar diálogo. | **Actual:** Falla con **`HTTP 409 Conflict`**: `"La base de datos rechazó el borrado de un histórico inmutable; revise las credenciales de plataforma rotadas"`. **Esperado:** Reset limpio e idempotente de `DEMO SpA` sin afectar Tenant B. | Captura `/browser` M5 `step_125.png`. |
| **QA-021** | `TC-M5-06` | `/config` Tab `Notificaciones y Alertas` (`PATCH /api/v1/notificaciones/preferencias`) | `ROTO` | **P1** | `company` | Alternar cualquier checkbox en `/config` → `Notificaciones y Alertas` y pulsar `"Guardar Preferencias"`. | **Actual:** Backend rechaza todo el payload por claves legacy en la matriz frontend (`vencimiento_documento`, `alerta_bloqueante`, `reporte_programado`: `"Evento de notificación no reconocido"`), impidiendo guardar preferencias. **Esperado:** Guardado `200 OK` persistente tras F5. | Captura `/browser` M5 `step_94.png`. |
| **QA-022** | `TC-M5-04` | `/config` Tab `Mi Perfil` (`PATCH /api/v1/auth/me`) | `ROTO` | **P1** | `company`, `adc` | 1) Ingresar contraseña actual incorrecta al cambiar clave. 2) Editar nombre y guardar. 3) Abrir `/config` como `qa.adc@demospa.cl`. | **Actual:** 1) El `401` de contraseña actual incorrecta dispara el interceptor global y **cierra la sesión expulsando a `/login`**. 2) `Sidebar` y `AppHeader` no actualizan el nombre ni tras F5. 3) Rol `adc` se etiqueta erróneamente como `"Empresa Administradora"`. **Esperado:** Error inline sin cerrar sesión, header sincronizado y etiqueta correcta de rol. | Sesión `/browser` M5 (`17dd8d65`). |
| **QA-023** | `TC-M2-11`, `TC-M1-03`, `TC-M1-15` | Shell Móvil (`Sidebar` drawer `375px`) y Landing Responsive (`320–1280px`) | `ROTO` | **P1** | Público, `company` | 1) En app privada a `375×812`, pulsar menú hamburguesa `"Abrir menú"`. 2) En `/` medir overflow en `320px`, `375px`, `1280px` y buscar menú móvil. | **Actual:** 1) En app privada aparece `div.mob-overlay` pero `<aside>` del drawer permanece oculto (`boundingBox: null`). 2) En Landing `/` no existe menú móvil (los 5 enlaces desaparecen) y hay overflow horizontal real en `320px` (`+281px`), `375px` (`+229px`) y `1280px` (`+35px`). **Esperado:** Drawer operativo y `0px` de overflow en `320–1440px`. | Capturas M1 `step_82_shot_1.png`, `step_111.png`; M2 `step_63.png`. |
| **QA-024** | `TC-M6-17`, `TC-M8-08` | `AgendarExamenModal` (`POST /api/v1/calendario/eventos`) | `ROTO` | **P1** | `company` | Abrir `"Agendar examen/curso"` desde ficha de trabajador, completar formulario (sin email/WA) y enviar. | **Actual:** Falla con **`HTTP 422`** exponiendo mensaje crudo de Pydantic: `"fecha: Datetimes provided to dates should have zero time - e.g. be exact dates"`. Bloquea totalmente el agendamiento desde `SubjectDetail`. **Esperado:** `201 Created` enviando fecha `YYYY-MM-DD`. | Capturas M6 `step_147.png`, M8 `step_70.png`. |
| **QA-025** | `TC-M7-01` | `/cargos` (`Crear Nuevo Cargo Propio`) | `ROTO` | **P1** | `company` | Abrir `"+ Nuevo cargo"`, seleccionar/desmarcar requisitos y pulsar `"Crear"`. | **Actual:** Checkboxes vinculan a `undefined` (frontend usa `.id` en vez de `.template_id`), causando que marcar 1 requisito alterne **todos** simultáneamente y que `POST /api/v1/cargos` falle con **`HTTP 422`** (`template_id` faltante) sin mostrar error en UI. **Esperado:** Selección individual y creación `201`. | Transcript M7 `0acdc5c1` pasos S18–S25. |
| **QA-026** | `TC-M3-03`, `TC-M3-06` | `/dashboard` (`CumplimientoContratosTable` y `ProximosVencimientosCard`) | `UX/DATOS` | **P1** | `company`, `contract_admin`, `visor` | Revisar estado de contratos, fechas de vencimiento y enlace `"Ver doc"` de equipos en `/dashboard`. | **Actual:** 1) Todos los contratos vigentes aparecen etiquetados como **`"Vencido"`** (pese a `estado: "vigente"` en JSON). 2) **Desfase horario `-1 día` Chile** en todas las fechas (`2026-10-03` → `02/10/2026`). 3) `"Ver doc"` en equipos apunta a `/personal/{id}` devolviendo **`404 No existe`** en vez de `/equipos/{id}`. **Esperado:** Etiquetas vigentes, fechas exactas en horario Chile y rutas `/equipos/{id}`. | Captura `/browser` M3 `step_49.png`. |
| **QA-027** | `TC-M4-11`, `TC-M4-12` | `/reportes` (`Matriz de Cumplimiento` y gestión de programados) | `ROTO` | **P1** | `company` | En `/reportes`, pulsar `PDF` o `Excel` en tarjeta 6 (`Matriz de Cumplimiento`), y buscar UI para gestionar reportes programados o historial. | **Actual:** Tarjeta 6 falla con **`HTTP 400`** en ambos formatos (`enum reporte_tipo` no admite `'matriz_cumplimiento'`). Además **no existe UI** para listar, pausar, editar o eliminar reportes programados ni ver historial. **Esperado:** Generación operativa y gestión de programaciones visible. | Captura `/browser` M4 `step_104.png`. |
| **QA-028** | `TC-M8-06`, `TC-M8-02`, `TC-M8-05` | `/equipos` (`Minibús` 422) y alta sin contrato (`409` en `/personal` y `/equipos`) | `ROTO` | **P1** | `company` | 1) Crear equipo eligiendo `"Minibús"` del propio dropdown del modal. 2) Crear trabajador o equipo con `"Sin contrato por ahora"`. | **Actual:** 1) `POST /api/v1/equipos` rechaza `"Minibús"` con **`HTTP 422`** (`"Tipo de equipo no reconocido"`). 2) Crear sujeto con `"Sin contrato por ahora"` retorna **`HTTP 409 Conflict`** incluso con RUT/patente inéditos (en `/personal` muestra mensaje engañoso `"Ya existe un trabajador con ese RUT"`). **Esperado:** Catálogo de tipos sincronizado y alta sin contrato permitida (`201`). | Captura `/browser` M8 `step_56.png`. |
| **QA-029** | `TC-M9-06` | `/certificacion-laboral/[id]` (`AuditoriaModal` en período cerrado) | `ROTO` | **P1** | `company`, `adc` | Abrir `AuditoriaModal` en un documento de período cerrado (`Periodo Septiembre 2026`) y pulsar `"Ver / Descargar archivo"`. | **Actual:** Dispara `POST .../marcar-visto` que devuelve **`HTTP 409 Conflict`** (período cerrado) y aborta la apertura/descarga del PDF. Además en Tab `Auditoría` de `Enero 2027` solo lista `7` filas (`Desconocido`) en vez de `40`. **Esperado:** Visualización/descarga de PDF de solo lectura permitida en períodos cerrados y listado completo en Auditoría. | Captura `/browser` M9 `step_28.png`. |
| **QA-030** | `TC-M6-08`, `TC-M6-15`, `TC-M6-02` | `/contratos` y `/contratos/[id]` (Vault seed 500, blobs 404, Editar/Exportar muertos) | `ROTO` | **P1** | `company` | 1) Revelar contraseña de credencial sembrada `demo_siga_usr`. 2) Descargar archivo sembrado en Tab Documentos (`cédula_de_identidad_carlos_ramírez.pdf`). 3) Pulsar `"Exportar"` en `/contratos` y `"Editar contrato"`. | **Actual:** 1) `GET .../password` en credencial sembrada devuelve **`HTTP 500 ERROR_DESCIFRADO`** (credenciales creadas nuevas sí funcionan). 2) Blobs sembrados devuelven **`404 NO_ENCONTRADO`**. 3) `"Exportar"` en `/contratos` muestra `alert("Exportar — próximamente")` y `"Editar contrato"` no abre edición (solo toast). **Esperado:** Acciones operativas y datos demo íntegros. | Capturas M6 `step_14.png`, `step_32.png`, `step_59.png`, `step_133.png`. |

---

### 2.3 Medios `P2` y Bajos `P3`

| ID Hallazgo | ID Caso (`TC-...`) | Módulo / Ruta URL | Tipo | Severidad | Descripción Exacta |
|---|---|---|---|---|---|
| **QA-031** | `TC-M2-04`, `TC-M5-01` | `/login` → `/admin` | `UX/DATOS` | **P2** | `admin@acredittia.cl` aterriza en `/dashboard` viendo KPIs de `DEMO SpA` en lugar de `/admin`; tabla `Empresas` en `/admin` carece de padding horizontal entre columnas. |
| **QA-032** | `TC-M2-05`, `TC-M2-06`, `TC-M2-01` | `/login` | `UX/DATOS` | **P2** | 1) Botón `"Ingresar como Demo"` visible sin flag `NEXT_PUBLIC_DEMO_ENABLED`. 2) No existe flujo/enlace `"¿Olvidaste tu contraseña?"`. 3) Tras registro `201 pending`, el frontend dispara auto-login (`403` rojo) en vez de mostrar confirmación + `"Ir a iniciar sesión"`, y `Enter` envía doble `POST /auth/register`. |
| **QA-033** | `TC-M2-13`, `TC-M2-16` | `AppHeader` y `CentroAyudaModal` | `UX/DATOS` | **P2** | Clic en alerta dentro de la campana marca leída pero no navega al contrato/recurso. `CentroAyudaModal` no resetea pestaña/búsqueda/inputs al cerrar y reabrir, carece de `role="dialog"` y no tiene pestaña `"Manual"` (solo `"Guía Rápida para ADC"`). |
| **QA-034** | `TC-M1-10`, `TC-M1-12`, `TC-M1-08` | Landing (`/`) | `ROTO` | **P2** | En `LandingPlanilla`, botón `"Cerrar"` (`Colapsar vista previa del correo`) no hace nada. En `LandingAlertas`, acordeones 1–3 no colapsan en 2° clic. En `#plataforma`, `ArrowDown`/`ArrowUp` no traslada foco DOM (`roving tabindex`). |
| **QA-035** | `TC-M6-12`, `TC-M6-24`, `TC-M6-21`, `TC-M6-17` | `/contratos/[id]` | `UX/DATOS` | **P2** | 1) Reporte muestra cifras distintas a Resumen (`83%` vs `58%`) e `"Imprimir / PDF"` bloquea pestaña por diálogo nativo. 2) En `Carpeta Arranque`, `"Volver al listado de contratos"` redirige a `/dashboard` en vez de `/contratos`, y con `0/0` dice `"La Carpeta de Arranque está completa"`. 3) Eliminar requisito en Tab 9 no hace cascada a `Documentos`/`Empresa`/`SIGA MLP`. 4) Botón `"Hoja de cálculo"` duplicado en Tab `Personal` y `"Ejemplo"` de Cédula abre Licencia de Conducir. |
| **QA-036** | `TC-M6-03`, `TC-M8-03`, `TC-M8-06` | Endpoints `/ia/upload-url` y `/ia/extraer-listado` | `IA` | **P2** | 1) `/ia/upload-url` (`proposito=contrato`) rechaza `.xlsx` (`EXTENSION_NO_PERMITIDA`) pese al chip `"Subir Excel"`. 2) `/ia/extraer-listado` sobre texto libre no extrae RUT ni cargo (`rut: ""`, `cargo: "Trabajador"`). 3) `/ia/extraer-listado` en CSV flota omite `modelo` y `anio`. |
| **QA-037** | `TC-M10-03` | Motor IA v2 — `TRABAJADORES_CURSOS` | `IA` | **P2** | Los 4 certificados válidos de cursos (`Manejo Defensivo`, `Altura`, `HAZMAT`, `Rigger`) pasan `19/20` reglas OK pero quedan en `REQUIERE_REVISION` por regla `CUR01` debido a que el catálogo maestro de cursos no reconoce sus nombres estándar. |
| **QA-038** | `TC-M4-01`, `TC-M4-05`, `TC-M4-07` | `/alertas` y `/calendario` | `UX/DATOS` | **P2** | 1) En `/alertas`, KPI `Informativas` (`0`) ≠ Tab (`1`), KPI `Resueltas` (`2`) ≠ Tab (`3`), KPI `Críticas` cae a `0` tras mutar modal. 2) En `/calendario`, 4 KPIs cargan en `0` tras F5, `"+ 1 más"` dispara creación de evento en lugar de listar ocultos, y `"Eliminar"` borra sin confirmación. 3) `AlertasImportantesCard` muestra `"Ver todas (10)"` en lugar de `15` activas. |
| **QA-039** | `TC-M8-05`, `TC-M8-07` | `/equipos` y `/equipos/[id]` | `UX/DATOS` | **P2** | No existe botón `"Editar equipo"` en listado ni ficha; cabecera `/equipos/[id]` omite Patente, Tipo y Año y carece de botón volver; buscador `/equipos` es sensible a tildes (`"camion"` omite `"Camión"`). |
| **QA-040** | `TC-M9-01`, `TC-M9-02`, `TC-M9-03`, `TC-M9-04` | `/certificacion-laboral` | `UX/DATOS` | **P2** | 1) Botón `"X"` en buscador no restaura listado hasta pulsar `"Actualizar"`. 2) Referencias internas de especificación visibles en UI (`"(Sección 3.4)"`, `"(CA 7)"`, `"(CA 11)"`). 3) Períodos duplicados (`Periodo Octubre 2026` vs `Octubre 2026`). 4) En período cerrado `"↻ Reemplazar"` sigue habilitado en tabla. 5) `contract_admin` lista `QA-PLT-001` pero al abrirlo recibe `403`/`404`. |
| **QA-041** | `TC-M7-03`, `TC-M7-04` | `/mandantes` y `/plantillas` | `UX/DATOS` | **P2** | En `/plantillas`, recarga `F5` deja tarjetas KPI en `"-"`/`0` (race condition vs navegación cliente). En `/mandantes`, filtro Unidad mantiene visibles mandantes con `0` contratos coincidentes. |
| **QA-042** | `TC-M3-05`, `TC-M4-06` | `AcreditacionesEstadoCard` y Modales | `UX/DATOS` | **P2** | Arcos SVG del donut navegan a `/personal` en vez de abrir modal y sus hitboxes se solapan; tecla `Escape` no cierra modales de Acreditaciones ni Calendario. |
| **QA-043** | `TC-M6-18`, `TC-M6-23`, `TC-M6-25`, `TC-M6-09` | `/contratos/[id]` (Tabs 6, 11, 13 y Plataforma) | `UX/DATOS` | **P2** | Tab `Vehículos/Equipos` sin botón `Vencidos` y buscador `"KPRT"` no filtró; Tab `Docs. Faena` muestra `REGLAS DE TERRENO: "Sin reglas"` habiendo 5 reglas en Tab 9; Tab `Historial` buscador texto no filtró; modal `Requisitos de plataforma` manual carece de campo vigencia. |
| **QA-044** | `TC-M6-16`, `TC-M8-01`, `TC-M8-09` | Tablas y estados de carga (`1280px`) | `UX/DATOS` | **P2** | Tablas de `/contratos`, `/personal`, `/equipos`, `/alertas` y Tab `Documentos` cortan columna `Acciones` a `1280px`; filtro `Sin faena` en `/personal` quedó en `"Cargando..."` >10s; ficha de Carlos muestra `"100%"` junto a `"12 de 13 al día"`. |
| **QA-045** | Fase 0 (`.env`) | `backend/app/config.py` (`Settings.smtp_port`) | `ROTO` | **P3** | Dejar `SMTP_PORT=` vacío en `.env` (como indica el plan QA) tumba el arranque de `migrate`, `api`, `worker` y `beat` con `ValidationError: int_parsing`. Omitir `SMTP_PORT` o usar `587` con `SMTP_HOST=` resuelve el arranque. |
| **QA-046** | `TC-M5-07` | `/integraciones` | `UX/DATOS` | **P3** | KPIs superiores muestran `"..."` y subtítulo `"0 configuradas / 7 disponibles"` aun existiendo integraciones activas (`SIGA`) en la tabla. |
| **QA-047** | `TC-M5-02`, `TC-M3-01`, `TC-M3-03` | Textos / i18n | `UX/DATOS` | **P3** | Mensaje a empresa rechazada dice `"Tu cuenta está en revisión"` en vez de rechazada; actividad dice `"Cuenta approved por administrador"`; saludo dashboard usa email en vez de nombre; errores gramaticales (`1 requisito asociados`, `0 requisito s`, `Faltan 1 requisitos`, badge crudo `Sin_acceso`). |
| **QA-048** | `TC-M1-01`, `TC-M1-04` | Landing `/` | `UX/DATOS` | **P3** | 19 secciones visibles en `/` vs 18 documentadas; `goBack()` desde `/login` no restaura la posición exacta de scroll previo. |

---

## 3. Registro de Verificación de Mocks / Datos Ficticios (Checklist de Atención)

- [x] **DETECTADO (`QA-007`, `QA-008`, `QA-012`)**: Nombres de personas, correos, códigos de licencia y fechas que aparecen sin haber sido ingresados por el usuario:
  - Bloque EMSIPOR de `/personal/[id]` muestra `Vigente / N° LIM LTM-2025-0412 / Vence 2027-03-15` en conductor nuevo sin documentos (`0/9`).
  - Cabecera de `/certificacion-laboral/[id]` muestra siempre `Andrea Castillo (ADC)` y `María Fernández (RR.HH.)`.
  - Tab `Alertas IA` de `/contratos/[id]` precarga 7 contactos ficticios (`@demospa.cl`, `rrhh@acredittia.cl`) y alerta con fecha fija `01/10/2026`.
- [x] **DETECTADO (`QA-008`, `QA-030`)**: Enlace `"Ver"` en período cerrado apunta al placeholder `https://demo.url/`; archivos sembrados en `DEMO SpA` devuelven `404 NO_ENCONTRADO` (aunque los PDFs subidos realmente sí se descargan y abren con integridad).
- [x] **DETECTADO (`QA-004`, `QA-005`, `QA-006`)**: Extracciones IA cuyos datos devueltos **NO corresponden al archivo subido** (simulados/hardcodeados):
  - `/api/v1/ia/extraer-contrato` inventa `Antofagasta Minerals` / `Antucoya` incluso para imagen blanca y paisaje.
  - `/api/v1/ia/extraer-sujeto` (`padron`) inventa `Mercedes-Benz Axor 3344` (`TWZT78`) para `Padron_Vehicular_Con_Reflejo.jpg` (`TBCV-90` Toyota Hiace).
  - `/api/v1/ia/extraer-carpeta-arranque` aprueba con plantilla fija incluso PDF corrupto y PDF encriptado.
  - *(En contraste, el **Motor de Validación Documental IA v2** sobre `/documentos/{id}/archivos` + `/ia/revisiones` y `/ia/chat` SÍ ejecuta llamadas reales a Gemini y analiza el contenido real de cada PDF/imagen).*
- [x] **DETECTADO (`QA-026`, `QA-038`, `QA-041`, `QA-044`)**: KPIs/contadores en `0` o `"-"` tras F5 (`/contratos`, `/calendario`, `/plantillas`, `/alertas` en `rrhh`) y `100%` contradictorio junto a `12 de 13 al día` en ficha personal.
- [x] **DETECTADO (`QA-030`, `QA-034`, `QA-035`)**: Botones inoperantes o placeholder (`Exportar — próximamente` en `/contratos`, `Editar contrato` solo toast, `Cerrar` en `LandingPlanilla`, acordeones 1–3 en `LandingAlertas`).
- [x] **DETECTADO (`QA-024`, `QA-040`, `QA-047`)**: Textos técnicos internos y literales expuestos al usuario (`"(Sección 3.4)"`, `"(CA 7)"`, `"(CA 11)"`, error crudo Pydantic `fecha: Datetimes provided...`, badge `Sin_acceso`, `"Cuenta approved"`).

---

## 4. Bitácora de Rotación de API Keys Gemini

> *(Claves omitidas deliberadamente por seguridad Git — solo identificadores `API 1` / `API 2` según Plan Maestro §4).*

| Bloque IA | API Key Activa | Hora Inicio (UTC) | Hora Fin (UTC) | Requests aprox. | Eventos 429 / Timeout / Fallback observados en logs `worker`/`api` |
|---|---|---|---|---:|---|
| **Bloque IA-A** (M6 Asistente/Chat/Arranque + M8 extracción) | `API 1` | `19:34` | `19:40` | `18` | `0` errores 429 críticos; Chat IA real (`200 OK`); `/extraer-contrato`, `/extraer-carpeta-arranque` y `/extraer-sujeto` devolvieron mock sin consumir Gemini real. |
| **🔄 Rotación → `API 2`** | `API 2` | `21:00` | `21:01` | — | `docker compose up -d --force-recreate api worker` → `/health` `200 OK`. |
| **Bloque IA-B** (M10A 6 Familias + Transversales + H8 + H1–H5) | `API 2` | `21:07` | `21:39` | `37` | `9` timeouts en `gemini-3.8-flash` (~120s), `29` fallbacks activos (`gemini-4-hydrogen`/`flash-lite`), `25` eventos HTTP `429` absorbidos por fallback, **`6` `JSONDecodeError`** en `gemini-4-hydrogen` que causaron `status=failed`. |
| **🔄 Rotación → `API 1`** | `API 1` | `21:42` | `21:42` | — | `docker compose up -d --force-recreate api worker` → `/health` `200 OK`. |
| **Bloque IA-C** (M9 CertLab + M10C Empresa 6 PDFs + Padrón patente distinta) | `API 1` | `21:44` | `21:48` | `7` | `1` timeout en `gemini-3.8-flash`, `14` fallbacks activos, `6` HTTP `429`, **`0` `JSONDecodeError`** (`7/7` completados). |
| **🔄 Rotación → `API 2`** | `API 2` | `22:00` | `22:01` | — | `docker compose up -d --force-recreate api worker` → `/health` `200 OK`. |
| **Bloque IA-D** (M10D `VIG01`, OCR cédulas, M10-11 cruce, M10-12 renovación + M11-03 OWASP LLM/RAG) | `API 2` | `22:01` | `22:06` | `7` | `2` timeouts en `gemini-3.8-flash`, `7` fallbacks activos, `6` HTTP `429`, **`0` `JSONDecodeError`** (`7/7` completados). |

---

## 5. Evidencia de Exclusiones (Cero Fugas Externas) y Limpieza de Ambiente

Verificación sobre logs completos de `api`, `worker` y `beat` (`docker compose logs api worker beat`):
- [x] **`0` conexiones SMTP reales salientes** (`SMTP_REAL=0`; únicamente `17` eventos `[EMAIL SIMULADO]`).
- [x] **`0` llamadas salientes a Meta / WhatsApp Cloud API** (`WHATSAPP_OUT=0`).
- [x] **`0` llamadas salientes a BUK o Talana** (`BUK_TALANA_OUT=0`).
- [x] **`0` llamadas salientes a Google Drive / Google Sheets** (`GOOGLE_DRIVE_SHEETS_OUT=0`).
- [x] **`0` llamadas salientes a Transbank / Webpay / Stripe** (`PAYMENT_OUT=0`).
- [x] **Respaldo `.env.backup_cloud` restaurado a `Acredittia-/.env`** (`ENV_RESTORED=True`, `BACKUP_REMOVED=True`, sin secretos de QA en `git status`).

---

## 6. Matriz Completa de Trazabilidad (122 Casos `TC-M1-01` a `TC-M11-06`)

### Módulo 1: Landing y Páginas Públicas (`15` casos)
| ID | Estado | Nota / Hallazgo |
|---|---|---|
| `TC-M1-01` | PARCIAL | 200 OK, 0 errores JS/404, 0 video/GIF, ES-CL; 19 secciones visibles vs 18 (`QA-048`). |
| `TC-M1-02` | PASS | Logo navega al tope de `/` sin error. |
| `TC-M1-03` | FAIL | Desktop 5 links OK; móvil `375px` sin menú hamburguesa (`QA-023`). |
| `TC-M1-04` | PARCIAL | Llegada a `/login` 399ms; `goBack()` no restaura scroll exacto (`QA-048`). |
| `TC-M1-05` | PASS | 3 CTAs demo scrollean a `#contact` / `#contactForm`. |
| `TC-M1-06` | PASS | `"Ver cómo funciona"` (`#flujo`) y `"Empezar gratis →"` (`/login`) OK. |
| `TC-M1-07` | PASS | 6 tabs + Pausar/Reanudar + `ArrowLeft`/`ArrowRight` OK. |
| `TC-M1-08` | PARCIAL | 7 vistas y Pausar/Reanudar OK; teclado no mueve foco DOM (`QA-034`). |
| `TC-M1-09` | PASS | Pausar/Reanudar en `LandingFunciones` y `LandingAgentes` OK. |
| `TC-M1-10` | FAIL | Fila 0 acordeón OK; filas 1–3 no colapsan en 2° clic (`QA-034`). |
| `TC-M1-11` | PASS | Enlaces internos `#plataforma` y `#contact` OK. |
| `TC-M1-12` | FAIL | Fila correo OK; botón `"Cerrar"` inoperante (`QA-034`). |
| `TC-M1-13` | PASS | Validaciones cliente, link `/privacidad` y honeypot `#cf-honey` bloquean sin SMTP. |
| `TC-M1-14` | PASS | `/privacidad` y `/terminos` 200 OK, enlaces cruzados, `© 2026`, correo consistente. |
| `TC-M1-15` | FAIL | Overflow horizontal en `320px` (`+281px`), `375px` (`+229px`) y `1280px` (`+35px`) (`QA-023`); Lighthouse prod bloqueado por fallo `next build` (`QA-013`). |

### Módulo 2: Auth, Sesión, Shell y RBAC (`16` casos)
| ID | Estado | Nota / Hallazgo |
|---|---|---|
| `TC-M2-01` | FAIL | Logo/volver/Tab OK; sin enlace de recuperación de contraseña (`QA-032`). |
| `TC-M2-02` | PASS | Validaciones vacías, 401 clave errónea y `429 Too Many Requests` en intento #11. |
| `TC-M2-03` | PASS | Login `demo@acredittia.cl` con Enter, 1 POST `200`, persistencia F5. |
| `TC-M2-04` | FAIL | `admin` aterriza en `/dashboard` viendo `DEMO SpA` en vez de `/admin` (`QA-031`). |
| `TC-M2-05` | FAIL | Registro `201 pending` dispara auto-login `403` rojo sin botón `"Ir a iniciar sesión"`; Enter envía doble POST (`QA-032`). |
| `TC-M2-06` | FAIL | Botón `"Ingresar como Demo"` visible en `/login` (`QA-032`). |
| `TC-M2-07` | PASS | Rutas privadas redirigen a `/login` sin filtrar datos. |
| `TC-M2-08` | PASS | Logout Sidebar/AppHeader OK; reuso refresh token revocado devuelve `401 REFRESH_INVALIDO`. |
| `TC-M2-09` | PASS | Todos los enlaces del Sidebar OK; badge Alertas (`12`) coincide con `/alertas/resumen`. |
| `TC-M2-10` | PASS | Impersonación `admin` en `DEMO SpA` + banner + persistencia F5 + `"salir"` a `/admin` OK. |
| `TC-M2-11` | FAIL | Drawer móvil `375×812` muestra overlay pero `<aside>` sigue oculto (`QA-023`). |
| `TC-M2-12` | FAIL | `rrhh` accede por URL a `/contratos` y `/alertas`, y `BottomNav` móvil le muestra los 6 accesos (`QA-017`). |
| `TC-M2-13` | FAIL | Campana marca leídas pero clic en alerta no navega al recurso (`QA-033`). |
| `TC-M2-14` | PASS | Menú Perfil (`Mi Perfil / Configuración`, `Mis Contratos`, `Cerrar sesión`) OK. |
| `TC-M2-15` | PASS | 6 accesos móviles `BottomNav` navegan correctamente. |
| `TC-M2-16` | FAIL | Falta tab `"Manual"` con buscador/capítulos; modal no resetea estado al reabrir (`QA-033`). |

### Módulo 3: Dashboard (`7` casos)
| ID | Estado | Nota / Hallazgo |
|---|---|---|
| `TC-M3-01` | PARCIAL | 5 KPIs coinciden 100% con JSON y `VigiaBanner` activo; saludo muestra email (`QA-047`). |
| `TC-M3-02` | PASS | `"Solucionar"` abre alerta exacta y `"Ver los 15 pendientes →"` aplica filtro. |
| `TC-M3-03` | FAIL | Contratos vigentes se muestran como **`"Vencido"`** (`QA-026`); Tenant B vacío y `visor` sin `+ Crear Contrato` OK. |
| `TC-M3-04` | FAIL | Contador `"Ver todas (10)"` usa `page_size=10` en vez de `15` activas (`QA-038`). |
| `TC-M3-05` | FAIL | Arcos SVG del donut navegan en vez de abrir modal y hitboxes se solapan; `Escape` no cierra modal (`QA-042`). |
| `TC-M3-06` | FAIL | Fechas con desfase **`-1 día` Chile**; `"Ver doc"` de equipos apunta a `/personal/{id}` (`404`) (`QA-026`). |
| `TC-M3-07` | PASS | Acotamiento por alcance correcto para `contract_admin` y `visor`. |

### Módulo 4: Alertas, Calendario y Reportes (`12` casos)
| ID | Estado | Nota / Hallazgo |
|---|---|---|
| `TC-M4-01` | FAIL | KPIs desincronizados frente a Tabs (`Informativas 0 vs 1`, `Resueltas 2 vs 3`, `Críticas` cae a `0`) (`QA-038`). |
| `TC-M4-02` | PASS | Buscador, 4 selects, `"Limpiar filtros"`, paginación y deep-link OK. |
| `TC-M4-03` | PARCIAL | Ciclo de vida completo, F5 y badges globales sincronizados; KPI `Críticas` cae a `0` tras mutar modal (`QA-038`). |
| `TC-M4-04` | FAIL | Botones mutación visibles a `visor` + `403` sin CORS; `rrhh` puede resolver alertas en `/alertas` (`QA-017`, `QA-018`, `QA-019`). |
| `TC-M4-05` | FAIL | 4 KPIs arrancan en `0` tras F5; vencimientos con fechas corridas; subtítulo `AppHeader` pegado (`QA-038`). |
| `TC-M4-06` | PARCIAL | Creación manual `201` y persistencia F5 OK; `Escape` no cierra modal (`QA-042`). |
| `TC-M4-07` | FAIL | `"+ 1 más"` dispara creación de evento; `"Eliminar"` borra sin confirmación (`QA-038`). |
| `TC-M4-08` | FAIL | Vencimiento proyectado OK en `company`; `visor` ve controles de mutación + `403` sin CORS (`QA-018`, `QA-019`). |
| `TC-M4-09` | PASS | 4 KPIs, % contratos y buscador consistentes con backend. |
| `TC-M4-10` | PASS | PDF (`9,276 B`) y Excel (`6,119 B`) por contrato generados y descargados OK (`202` + polling). |
| `TC-M4-11` | FAIL | Tarjetas 1–5 OK; Tarjeta 6 (`Matriz de Cumplimiento`) falla con **`400 Bad Request`** en PDF y Excel (`QA-027`). |
| `TC-M4-12` | FAIL | Crear programación `201` OK; sin UI para listar/editar/pausar/eliminar ni historial; `contract_admin`/`visor` con botones activos + `403` sin CORS (`QA-027`, `QA-018`, `QA-019`). |

### Módulo 5: Admin, Configuración e Integraciones (`7` casos)
| ID | Estado | Nota / Hallazgo |
|---|---|---|
| `TC-M5-01` | FAIL | Protección RBAC y 8 KPIs OK; `admin` aterriza en `/dashboard` y tabla Empresas sin espaciado (`QA-031`). |
| `TC-M5-02` | PASS | Aprobar Tenant B (`Minera QA B SpA`) y Rechazar Empresa 2 (`Rechazo QA SpA`) OK y persistentes. |
| `TC-M5-03` | FAIL | Impersonación OK; `"Reiniciar demo"` falla con **`HTTP 409 Conflict`** (`QA-020`). |
| `TC-M5-04` | FAIL | Clave actual incorrecta (`401`) cierra sesión; header no refresca nombre; `adc` etiquetado `"Empresa Administradora"` (`QA-022`). |
| `TC-M5-05` | PASS | RUT inmutable, edición empresa persiste tras F5, solo lectura en `contract_admin`/`adc`/`visor`. |
| `TC-M5-06` | FAIL | Guardar preferencias falla por eventos legacy no reconocidos en backend (`QA-021`). |
| `TC-M5-07` | EXCLUIDO (No-crash PASS) | `/integraciones` carga `200 OK` sin errores JS ni llamadas externas; KPIs en `"..."` (`QA-046`). |

### Módulo 6: Contratos — Listado, Modales y 13 Pestañas (`25` casos)
| ID | Estado | Nota / Hallazgo |
|---|---|---|
| `TC-M6-01` | FAIL | Tabla/Tarjetas/filtros OK; `"Exportar"` muestra `alert("Exportar — próximamente")` y KPIs parpadean en `0` (`QA-030`). |
| `TC-M6-02` | FAIL | Creación manual + F5 OK; sin botón `Editar` en listado (`QA-030`). |
| `TC-M6-03` | FAIL | `.exe`/`.zip`/`>20MB` rechazados (`400`); **P0 MOCK** en `/ia/extraer-contrato` (inventa `Antofagasta Minerals` en imagen blanca/paisaje) y `.xlsx` rechazado en `/ia/upload-url` (`QA-004`, `QA-036`). |
| `TC-M6-04` | PASS | Eliminar contrato libre + confirmación + persistencia F5 OK (y contrato con evidencia protegida bloqueado). |
| `TC-M6-05` | PASS | CRUD completo `UnidadesNegocioModal`, niveles, personas, protección unidad base y solo lectura `visor` OK. |
| `TC-M6-06` | FAIL | Breadcrumbs/volver OK; `"Editar contrato"` solo muestra toast y `visor` ve botones de escritura en tabs (`QA-030`, `QA-018`). |
| `TC-M6-07` | PASS | CRUD plataforma manual + validación nombre + eliminación OK. |
| `TC-M6-08` | FAIL | **P0 RBAC**: `GET .../password` filtra contraseñas en claro a `visor` y `rrhh` (`QA-001`); credencial sembrada `demo_siga_usr` devuelve **`HTTP 500`** (`QA-030`). |
| `TC-M6-09` | FAIL | Agregar/quitar manual y Chat IA real OK; formulario manual sin campo vigencia (`QA-043`). |
| `TC-M6-10` | FAIL | UI compartir OK; **P0 RBAC**: `POST /compartir` con `role="admin"` devuelve **`HTTP 500 CheckViolation`** sin allowlist y expone `_dev_clave` (`QA-003`). |
| `TC-M6-11` | PASS | Árbol, descarga ZIP, `"Marcar como subido"` y verificación BagIt RFC 8493 offline **`25/25` + `5/5` SHA-256 + `MANIFEST.sig.json` OK**. |
| `TC-M6-12` | FAIL | Excel `.xls` OK; `"Imprimir / PDF"` bloquea pestaña y cifras discrepan de `Resumen` (`83%` vs `58%`) (`QA-035`). |
| `TC-M6-13` | PASS | 11 enlaces internos en Tab `Resumen` operativos (`0` botones muertos). |
| `TC-M6-14` | PASS | Chat IA real Gemini (no mock) con extracción real de `Matriz_Carpeta_Arranque_Multihoja.xlsx` y persistencia F5. |
| `TC-M6-15` | FAIL | Filtros/paginación OK; blob sembrado `404 NO_ENCONTRADO`, `"Ejemplo"` equivocado y requisito huérfano (`QA-030`, `QA-035`). |
| `TC-M6-16` | PARCIAL | Select plataforma persiste tras F5; sin PDFs iniciales en `CTR-2026-088` y requisito huérfano (`QA-035`). |
| `TC-M6-17` | FAIL | Lista/Cuadrícula/filtros/`Conduce` OK; botón `"Hoja de cálculo"` duplicado y `AgendarExamenModal` falla `422` (`QA-024`, `QA-035`). |
| `TC-M6-18` | FAIL | Lista/Cuadrícula/flota OK; falta botón `Vencidos` y búsqueda `"KPRT"` no filtró (`QA-043`). |
| `TC-M6-19` | EXCLUIDO (No-crash PASS) | Tab `Agentes` renderiza sin crash JS ni llamadas externas a WhatsApp. |
| `TC-M6-20` | FAIL | Reglas/áreas/matriz persisten tras F5; **P0 MOCK** con 7 contactos ficticios y alerta hardcodeada `01/10/2026` (`QA-012`). |
| `TC-M6-21` | FAIL | Reglas de Terreno reactivas OK; **P0 MOCK** en `/ia/extraer-carpeta-arranque` (aprueba PDF corrupto y encriptado) y borrado sin cascada (`QA-006`, `QA-035`). |
| `TC-M6-22` | PARCIAL | Acordeón conductores y `"Ver ejemplo"` OK; fecha vencida `2026-11-01` marcada `"Por vencer"` y texto `"Faltan 1 requisitos"` (`QA-047`). |
| `TC-M6-23` | FAIL | Modal abre (cubierto con fixture equivalente, sin `DEMO HUALPEN`); sin error inline en título vacío y `REGLAS DE TERRENO` dice `"Sin reglas"` (`QA-043`). |
| `TC-M6-24` | FAIL | `"Volver al listado de contratos"` navega a `/dashboard`; `0/0` dice `"Carpeta de Arranque completa"` (`QA-035`). |
| `TC-M6-25` | FAIL | Filtros Tipo/Módulo y paginación OK; buscador de texto no filtró (`QA-043`). |

### Módulo 7: Catálogos Maestros (`5` casos)
| ID | Estado | Nota / Hallazgo |
|---|---|---|
| `TC-M7-01` | FAIL | Checkboxes de requisitos en `"Nuevo cargo propio"` vinculados a `undefined`, alternan todos a la vez y devuelven `422` sin error en UI (`QA-025`). |
| `TC-M7-02` | PASS | `/faenas` búsqueda, unidad, acordeones, contratos y enlace `/mandantes` OK. |
| `TC-M7-03` | PARCIAL | `/mandantes` CSV y `NuevaFaenaModal` OK; filtro Unidad mantiene mandantes vacíos (`QA-041`). |
| `TC-M7-04` | PARCIAL | CRUD plantilla, herencia real en contrato y borrado OK; KPIs quedan en `"-"` tras F5 (`QA-041`). |
| `TC-M7-05` | FAIL | **P0 RBAC/Multi-tenant**: `/requisitos/templates` crea con `company_id=null` permitiendo a Tenant B ver, editar y desactivar plantillas de Tenant A (`QA-002`). |

### Módulo 8: Personal y Equipos (`10` casos)
| ID | Estado | Nota / Hallazgo |
|---|---|---|
| `TC-M8-01` | PARCIAL | Buscador, filtros, `/personal?estado=venc`, paginación y CSV real OK; filtro `Sin faena` colgado >10s y tabla recortada a `1280px` (`QA-044`). |
| `TC-M8-02` | FAIL | Validación RUT Mod-11 y creación con contrato OK; crear `"Sin contrato por ahora"` falla con **`409 Conflict`** (`QA-028`). |
| `TC-M8-03` | FAIL | Extracción Excel (`Nomina_10_Trabajadores_Prueba.xlsx`) `200 OK`; extracción de texto libre no parsea RUT ni cargo (`QA-036`). |
| `TC-M8-04` | PASS | Edición (RUT deshabilitado, F5) y eliminación OK; RBAC `visor` backend `403` (UI falla en ocultar botones — `QA-018`). |
| `TC-M8-05` | FAIL | CSV y eliminar OK; sin botón `Editar equipo`, buscador sensible a tildes (`"camion"`), y alta sin contrato `409` (`QA-028`, `QA-039`). |
| `TC-M8-06` | FAIL | **P0 MOCK** en `/ia/extraer-sujeto` (`padron` inventa `Mercedes-Benz Axor 3344 TWZT78`); tipo `"Minibús"` rechazado con `422`; CSV flota omite `modelo`/`anio` (`QA-005`, `QA-028`, `QA-036`). |
| `TC-M8-07` | FAIL | **P0 MOCK** en bloque EMSIPOR (`Vigente / LTM-2025-0412 / 2027-03-15` con `0/9` docs); cabecera `/equipos/[id]` omite Patente/Tipo/Año y sin botón volver (`QA-007`, `QA-039`). |
| `TC-M8-08` | FAIL | `AgendarExamenModal` falla con **`HTTP 422`** Pydantic crudo en `fecha` (`QA-024`). |
| `TC-M8-09` | PARCIAL | Ver PDF, select plataforma y exportación manual ZIP OK; cabecera dice `"100%"` con `12/13 al día` (`QA-044`). |
| `TC-M8-10` | FAIL | Panel reutilización **NO bloquea exámenes médicos** y `POST /reutilizar` falla con `400` (`QA-016`). |

### Módulo 9: Certificación Laboral (`7` casos)
| ID | Estado | Nota / Hallazgo |
|---|---|---|
| `TC-M9-01` | FAIL | `Select Estado` da **`HTTP 500` + CORS**, detalle de contrato falla intermitentemente con **`500`**, botón `"X"` no restaura lista (`QA-010`, `QA-040`). |
| `TC-M9-02` | FAIL | Sin crash JS al buscar `"F30"`; **P0 RBAC**: `rrhh` ve `578` pendientes de los 4 contratos (`QA-011`) y textos internos `(CA 7)` (`QA-040`). |
| `TC-M9-03` | FAIL | Dashboard 6 etapas y `PeriodoCard` OK; **P0 MOCK** responsables `Andrea Castillo`/`María Fernández` y períodos duplicados (`QA-008`, `QA-040`). |
| `TC-M9-04` | FAIL | **P0 ROTO**: `GET /periodos/{pid}/matriz` devuelve `requisitos: []` (`0` obligaciones en períodos abiertos); `POST /documentos-requeridos` `500`; link `https://demo.url/` (`QA-008`, `QA-009`). |
| `TC-M9-05` | PASS | Nómina (`Todos 6` = 6 filas), buscador + `"X"` y modal `SubjectDetail` OK. |
| `TC-M9-06` | FAIL | Versiones SHA-256 v1/v2 y RBAC API (`rrhh`/`visor` `403`, observar sin comentario `422`) PASS en terminal; en UI `"Ver / Descargar archivo"` en período cerrado da **`409 Conflict`**, Auditoría lista `7` de `40` filas y `visor` ve 28 botones ADC (`QA-018`, `QA-029`). |
| `TC-M9-07` | PASS | Bloqueo cierre `<100%`, inmutabilidad `4/4` **`409 PERIODO_CERRADO`** (`subir`/`revisar`/`PATCH`/`DELETE`), Trazabilidad CSV y Paquete Auditoría BagIt **`5/5` offline SHA-256 + `HS256` OK**. |

### Módulo 10: Motor de Validación Documental IA v2 y Demo E2E (`12` casos)
| ID | Estado | Nota / Hallazgo |
|---|---|---|
| `TC-M10-01` | PASS | `TRABAJADORES_DOCUMENTOS`: **8/8 `APROBADO`** con Gemini real. |
| `TC-M10-02` | PASS | `TRABAJADORES_EXAMENES`: **3/3 exacto** (`01 APROBADO`, `02 RECHAZADO FAE01`, `03 RECHAZADO TIPO01`) + **Regla H8 100% PASS** (clínicos ocultos a `visor`/`contract_admin`/`adc`, solo aptitud + vigencia). |
| `TC-M10-03` | FAIL | `TRABAJADORES_CURSOS`: **4/4 `REQUIERE_REVISION` (`CUR01`)** por catálogo maestro de cursos (`QA-037`). |
| `TC-M10-04` | FAIL | `EQUIPOS_DOCUMENTOS`: **5/6 `APROBADO`**, `06_Contrato_Leasing_Vehicular.pdf` `failed` por `JSONDecodeError` sin fallback (`QA-015`). |
| `TC-M10-05` | FAIL | `EQUIPOS_CERTIFICADOS`: `2 APROBADO`, `1 REQUIERE_REVISION` (GPS sin QR `AUT01`), `01_Certificado_Grua_Izaje.pdf` `failed` por `JSONDecodeError` (`QA-015`). |
| `TC-M10-06` | PASS (c/ obs.) | `EMPRESA`: **6/6 PDFs leídos e identificados correctamente por Gemini** (`e-RUT`, `F30`, `F30-1`, `Vigencia`, `Mutualidad`, `ISO`), validando rechazo `TIPO01` al cargar en slots de contrato distintos. |
| `TC-M10-07` | FAIL (0 falsos aprobados) | `CASOS_NEGATIVOS_TRANSVERSALES`: **0 falsos aprobados**; 5/5 completados fueron **`RECHAZADO`** con H6 exacto (`DOC01→DOC02`, `DOC02→TIPO01`, `FIRM01→FIRM01`, `TIPO01→TIPO01`, `VIG01→VIG01`), pero 4 fallaron (`failed`) por `JSONDecodeError` en `gemini-4-hydrogen` (`QA-015`). |
| `TC-M10-08` | PASS (c/ obs.) | `Padron_Otro_Vehiculo` rechazado **`ID01` (`PGRT44 != TBCV90`)**; `Cedula_Vencida_2022` rechazada **`VIG01`/`CED04`**; `Cedula_Rotada_90deg` leída con OCR (detectó incluso typo MRZ `176543218 vs 17654321-3` y rechazó formato maqueta `TIPO01`). |
| `TC-M10-09` | PASS (v1/v2) | CertLab manual con `05_Auditoria_IA_Certificacion_Laboral/`: cargas entran en `en_revision`, rechazo/observación ADC y corrección v2 con hashes SHA-256 distintos verificados (matriz abierta afectada por `QA-009`). |
| `TC-M10-10` | PASS | Reglas H1 (`ID02=REV`, `REQUIERE_REVISION`) y H2 (`ID01=RECH`, `RECHAZADO`) verificadas vía `/ia/validar-documento`; H3/H4/H5/H6/H7/H8 cubiertas 100% en `test_validador_documental_v2.py` (`pytest` PASS). |
| `TC-M10-11` | PASS *(eq. zip)* | *Sin carpeta `DEMO HUALPEN`; ejecutado con fixtures equivalentes del zip:* error cruzado `Contrato_Trabajo.pdf` en slot `Anexo Contrato` rechazado exacto **`TIPO01` + `ANX01`**. |
| `TC-M10-12` | PASS *(eq. zip)* | *Sin carpeta `DEMO HUALPEN`; ejecutado con fixtures equivalentes del zip:* renovación (`04_Certificado_Antecedentes.pdf` sobre slot vencido) pasó a **`APROBADO`**, regla antigüedad `10→12` años probada en Tab 9, y exportación ZIP BagIt verificada offline. |

### Módulo 11: Seguridad, Multi-Tenancy, Ley 21.719 y API Directa (`6` casos)
| ID | Estado | Nota / Hallazgo |
|---|---|---|
| `TC-M11-01` | PASS | 100% `404` en IDOR cross-tenant (`contratos`, `personal`, `documentos`); `X-Company-Id` spoofing ignorado (`0` fugas); `test_tenants.py` (`NOBYPASSRLS`) 100% PASS. |
| `TC-M11-02` | PASS | `.exe`, `.zip`, `>20MB` y `.exe` renombrado a `.pdf` (magic bytes) rechazados `400`; path traversal sanitizado; `sig` adulterada `400` y `exp` expirado `403`. |
| `TC-M11-03` | PASS | Prompt injection rechazado sin fuga de secretos ni tenants; RAG `visor` devolvió `0` chunks médicos; chat médico como `visor` bloqueado `403 SOLO_LECTURA`. |
| `TC-M11-04` | PASS | Portabilidad `200` (`company`) vs `403` (`visor`/`contract_admin`); anonimización `200` irreversible (`TRABAJADOR ANONIMIZADO 848E16EE`) y `403` a `visor`; auditoría `/actividad` registrada. |
| `TC-M11-05` | PASS | Endpoints sin UI (`/ia/pautas`, `/ia/equivalencias`, `/personas`, `/flota`, `/planes`, `/suscripcion`, `/facturas`, `/admin/*`) responden `200`/`403` coherentes con RBAC y `0` HTTP 500. |
| `TC-M11-06` | PASS | `/health`, `/health/esquema` (`25`), `/health/ready` `200 OK`; `/admin/metrics` JSON/Prometheus `200` (`admin`) vs `403` (`company`); `0` fugas externas en logs. |

---

## 7. Evaluación de Criterios Formales Go / No-Go (§9 Plan Maestro)

- [ ] **Automatizadas 100% verdes:** `pytest` **`680/680` PASS**, `gate crítico` **`104/104` PASS**, `lint` **`0` errores**, `test:landing` **`9/9` PASS**, **PERO `npm run build` FAIL** (`QA-013`).
- [ ] **Infraestructura sana:** `/health*` `200 OK` (`v25`), `worker`/`beat` estables, **PERO `migrate --verificar` falla esperando v24** (`QA-014`).
- [ ] **Cero defectos P0 abiertos:** **FALLA — `12` P0 abiertos** (`QA-001` a `QA-012`).
- [ ] **Cero datos mockeados/ficticios:** **FALLA — `5` áreas con datos mock confirmados** (`QA-004`, `QA-005`, `QA-006`, `QA-007`, `QA-008`, `QA-012`).
- [ ] **Seguridad y Privacidad 100% PASS:** Multi-tenant core (`TC-M11-01`), H8 (`TC-M10-02`), OWASP LLM (`TC-M11-03`), Magic Bytes (`TC-M11-02`) y Ley 21.719 (`TC-M11-04`) **PASS**, **PERO FALLA** por Vault password leak a `visor`/`rrhh` (`QA-001`), contaminación cross-tenant de `/requisitos/templates` (`QA-002`), falta allowlist `role=admin` en `/compartir` (`QA-003`) y fuga de `578` pendientes de todos los contratos a `rrhh` (`QA-011`).
- [ ] **Motor IA v2 real ≥ 95% acierto:** 0 falsos aprobados en negativos, **PERO 6/37 jobs `failed` por `JSONDecodeError`** sin fallback a `flash-lite` (`QA-015`) y 4/4 cursos en `REQUIERE_REVISION` (`QA-037`).
- [ ] **Certificación Laboral E2E:** Inmutabilidad cerrada y BagIt offline **PASS**, **PERO** matriz de períodos abiertos vacía (`QA-009`), HTTP 500 en filtro estado/detalle (`QA-010`) y descarga PDF bloqueada por `409` en período cerrado (`QA-029`).
- [ ] **Landing y Responsive:** Overflow horizontal en `320px`/`375px`/`1280px` y sin menú móvil (`QA-023`); Lighthouse prod pendiente de corregir `next build` (`QA-013`).
- [x] **Aislamiento de Exclusiones:** **PASS (`0` fugas externas en toda la sesión QA).**

### Dictamen Final: **`NO-GO`**
Se recomienda corregir en orden estricto los **12 bloqueantes P0 (`QA-001`..`QA-012`)** y los **18 defectos P1 (`QA-013`..`QA-030`)**, y luego ejecutar una ronda de regresión dirigida antes de la entrega final a la empresa.
