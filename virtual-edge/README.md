# VIRTUAL EDGE 0.4

Motor de captura, auditoría y validación estadística de fútbol virtual y carreras virtuales.

## Auditoría de GanamosVIP (14-12-2026)
- Se confirmó el dominio objetivo: `ganamosvip.org`; la ruta pública `/sport` no pudo leerse desde el entorno de investigación.
- El listado público de proveedores muestra EGT Digital en el catálogo de tragamonedas; no es evidencia de que suministre deportes virtuales.
- Sportradar documenta fútbol virtual (`vf:match`) y perros virtuales (`vdr`), pero el acceso a sus feeds requiere token. No es una fuente gratuita utilizable sin credenciales.
- No se identificó un proveedor, namespace de IDs ni feed público autorizado que pueda atribuirse a los eventos de GanamosVIP.
- Por lo anterior, esta versión NO realiza scraping de sesiones privadas, no intenta evadir controles de acceso y no activa picks. El estado se consulta en `GET /api/integration-status` y se muestra en la pantalla.
- Para habilitar la captura hace falta una fuente autorizada o una inspección del evento desde un navegador con acceso explícito. El acceso iniciado en Safari no se comparte automáticamente con el servidor de VIRTUAL EDGE.

## Integración real
El colector acepta únicamente feeds JSON públicos/autorizados configurados en `VIRTUAL_FEEDS`. No adivina endpoints, no elude autenticación, CAPTCHA o controles de acceso y no afirma que una fuente pertenece a GanamosVIP sin evidencia de identidad compartida. Configurar `VIRTUAL_TRUSTED_PROVIDERS` solo después de verificar el ID exacto del proveedor; si queda vacío, no se emiten picks. `VIRTUAL_INGEST_TOKEN` habilita el endpoint de ingesta manual.

Cada evento debe incluir:
- `sport`, `home_or_runner`, `provider`
- `provider_event_id` (obligatorio para identificar el evento con fiabilidad)
- `competition`, `event_time` en ISO 8601 UTC
- `away_or_field`, `status`, `result`, `markets`, `raw`

Ejemplo de mercado:
`{"market":"1X2","selection":"home","odds":2.10,"outcome":"win"}`
Los outcomes admitidos son `win`, `loss`, `void` y `pending`. Las cuotas deben capturarse antes del inicio del evento; los resultados deben enviarse cuando estén liquidados.

## Protección
- `POST /api/events` está bloqueado salvo que se configure `VIRTUAL_INGEST_TOKEN`; se envía mediante el encabezado `X-Ingest-Token`.
- El colector automático solo acepta URLs HTTPS.
- Los eventos de distintos proveedores no se fusionan por similitud de nombres.
- Se evitan snapshots duplicados si la cuota/resultado no cambió.

El motor solo devuelve un pick si además existe un evento futuro con ese mercado, selección, línea y rango de cuota ofrecidos por un proveedor configurado como confiable. La cuota debe haberse capturado en los últimos 60 segundos (ajustable con `VIRTUAL_MAX_QUOTE_AGE_SECONDS`). Una fuente accesible no equivale a una fuente verificada.

## Motor estadístico
- Agrupa por deporte, competición, mercado, selección, línea y rango de cuota.
- Exige identificador estable de evento y fecha ISO 8601 con zona horaria.
- Rechaza datos incompletos y diferencia feeds accesibles de proveedores verificados.
- Usa el último precio observado antes del inicio y exige que la cuota del evento futuro haya sido confirmada en los últimos 60 segundos.
- Divide cronológicamente 2/3 para desarrollo y 1/3 para validación reservada.
- Exige 200 observaciones de desarrollo y 100 de validación.
- Calcula el límite inferior Wilson al 95% y exige ROI conservador estimado superior al 3%.
- Se abstiene si no hay evidencia suficiente. No promete ganancias.

## Instalar en iPhone
1. Abrir `https://virtual-edge-api.onrender.com` en Safari.
2. Tocar Compartir y elegir Añadir a pantalla de inicio.
3. Abrir VIRTUAL EDGE desde el nuevo icono. La pantalla puede abrirse como app; la consulta de cuotas y resultados requiere conexión a internet.

El service worker conserva la estructura básica de la app para abrirla con conectividad limitada, pero no almacena ni inventa datos de eventos sin conexión.

## Endpoints
- `GET /api/health`
- `GET /api/summary`
- `GET /api/sources`
- `GET /api/integration-status`
- `GET /api/events`
- `GET /api/analysis`
- `GET /api/pick`
- `POST /api/events` (token requerido)

## Despliegue
Build: `pip install -r virtual-edge/requirements.txt`
Start: `cd virtual-edge && uvicorn app:app --host 0.0.0.0 --port $PORT`

## Persistencia
Render Free puede dormirse tras un período sin solicitudes; un proceso en segundo plano no garantiza captura 24/7. Mientras la app está abierta y consulta el servidor, el colector puede seguir activo. Render Free tampoco debe tratarse como almacenamiento histórico permanente. La app detecta un volumen montado en `/var/data` si existe; sin él, el historial puede perderse al reiniciar o redeplegar. No se creó una base de datos paga ni se activó un servicio con costo.


## Copia de seguridad del historial
La pantalla principal incluye **Descargar copia del historial**. La copia JSON contiene los identificadores estables de los eventos y todos los snapshots de cuotas/liquidaciones, pero excluye los payloads sin procesar y las URLs de feeds. En Render Free, descargá y guardá una copia en Archivos periódicamente: el disco local del servicio puede reiniciarse y no es almacenamiento permanente. Esta versión exporta copias; la restauración automatizada todavía requiere habilitar un mecanismo de administración seguro y no se expone públicamente.


## Historial manual de GanamosVIP (V0.5)

La interfaz incluye un cuadro para pegar uno o varios historiales visibles de cinco resultados por equipo. El importador reconoce el formato de texto con equipo, marcador, rival, marcador, W/D/L, fecha y hora; deriva W/D/L del marcador, informa discrepancias y rechaza texto no reconocible. Los registros se guardan en la tabla `team_history` y se deduplican mediante equipo, rival, marcador, fecha y hora. `GET /api/history` permite consultar partidos y resúmenes por equipo. La copia de seguridad JSON incluye también `team_history`.

Esta función requiere que el usuario copie y pegue el historial visible. No habilita captura automática desde la sesión de Safari ni demuestra conexión con el proveedor virtual de GanamosVIP. La fecha visible DD.MM no incluye año; el importador asigna el año UTC actual. En el plan gratuito, la base local puede perderse al reiniciarse el servicio: descargar y conservar copias de seguridad sigue siendo necesario.


## Análisis de partido con dos equipos (V0.6)

La pantalla solicita por separado código de equipo 1 y equipo 2 (2–3 letras mayúsculas), más el texto copiado de los últimos cinco partidos de cada uno. El análisis rechaza códigos que no coincidan con el historial pegado y exige cinco registros reconocibles por equipo.

El modelo exploratorio calcula medias de goles a favor/en contra, cruza ataque de cada equipo con defensa del rival, aplica contracción hacia el promedio empírico de los diez historiales y genera una distribución Poisson independiente. Compara 1X2, doble oportunidad, totales de goles, totales por equipo, ambos marcan, gol/no gol, par/impar, total exacto, marcador exacto y algunas combinaciones resultado + ambos marcan. El candidato destacado es el de mayor probabilidad estimada que alcance el umbral interno del 65%.

Los marcadores finales no contienen datos suficientes para estimar primer tiempo/descanso-final, goleadores, primer gol y su minuto, tarjetas, penales, mercados de torneo o hándicap sin línea exacta. El modelo no recibe cuotas en este formulario, por lo que no calcula valor esperado ni identifica apuestas con valor. Cinco partidos por equipo son una muestra muy pequeña; las probabilidades no están calibradas contra el proveedor de GanamosVIP y no son garantía.
