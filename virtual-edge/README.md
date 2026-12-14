# VIRTUAL EDGE

Backend/PWA inicial para recopilar y auditar datos de deportes virtuales.

## Estado honesto de la integración
GanamosVIP no ha sido confirmado públicamente como usuario de un proveedor concreto y no hay un feed/API verificado configurado. Por eso esta versión no hace scraping de páginas protegidas, no usa credenciales de la cuenta, no fusiona eventos por parecido de nombres y no genera picks sin datos.

## Feed JSON admitido
Configurar `VIRTUAL_FEEDS` en Render con una o más URL públicas autorizadas, separadas por coma. Cada URL debe devolver un array JSON o un objeto con `events`. Cada evento debe incluir `sport`, `home_or_runner` y `provider`; se recomienda `provider_event_id`, `competition`, `event_time`, `away_or_field`, `status`, `result`, `markets`, `raw`.

Los mercados se representan como `{"market":"1X2","selection":"home","odds":2.1}`. El colector registra cada captura y conserva el proveedor. Los IDs de evento se usan para actualizar el mismo evento dentro del proveedor. Los eventos de distintos proveedores nunca se fusionan automáticamente sin prueba de identidad compartida.

## Endpoints
- `GET /api/health`
- `GET /api/summary`
- `GET /api/events`
- `POST /api/events` para integrar un adaptador autorizado
- `GET /api/pick` devuelve abstención mientras no exista evidencia validada

## Deploy
Runtime Python. Build: `pip install -r virtual-edge/requirements.txt`. Start: `cd virtual-edge && uvicorn app:app --host 0.0.0.0 --port $PORT`.
