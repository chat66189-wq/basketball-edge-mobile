# Basketball & Football Edge Analyst — datos, mercados y controles (v20.8)

## Historial de fútbol sin API-Football

El módulo de fútbol utiliza **OpenFootball / football.json**, un archivo público de fixtures y resultados FT, bajo licencia **CC0 1.0**. No requiere API-Football, SportAPI ni una clave de datos deportivos. El backend consulta el índice público y los JSON de cada competición/temporada; la app guarda los partidos localmente en IndexedDB bajo el tipo `football_games`.

La importación añade hasta seis temporadas publicadas de una competición y utiliza IDs estables; repetir la importación actualiza esos registros y no borra el historial de básquet ni los picks. La lista de ligas no es universal y la cobertura varía. El índice de OpenFootball se actualiza diariamente, pero los archivos upstream no tienen garantía de actualización en tiempo real.

La fuente ofrece principalmente **fecha calendario, equipos y marcador final**. En algunos casos no publica hora exacta de inicio, goles por tiempo, alineaciones, xG, lesiones, estadísticas de jugadores, córners, tarjetas ni cuotas. El importador marca la precisión de fecha como `calendar_day_only`, ubica el resultado al final del día y aplica un buffer adicional de 24 horas para reducir el riesgo de fuga temporal. Los datos retroimportados no incluyen marcas históricas completas de publicación.

## Cuotas y calendario

El escáner de picks conserva **OddsPapi únicamente para calendario/cuotas actuales**, no para construir el historial estadístico. Football usa `sportId=10`; basketball usa `sportId=11`. Para una combinada con cuotas reales, el plan de OddsPapi debe incluir fútbol y al menos dos casas independientes con el mercado completo. Si no existe esa cobertura, el sistema informa que no hay datos suficientes y no inventa cuotas. API-Football ya no es necesario en el flujo normal del apartado Fútbol.

## Modelo de fútbol

El modelo actual es una distribución Poisson independiente de goles con tasas de ataque/defensa local/visitante, ponderación temporal y regularización. Requiere al menos 80 resultados previos de la competición exacta y 12 partidos anteriores de cada equipo, aplica una ventana histórica de 900 días y exige que los resultados lleven más de 24 horas disponibles antes del inicio estimado.

El escáner de cuotas puede analizar, siempre que el catálogo de OddsPapi identifique el mercado y las casas publiquen el conjunto completo de precios:
- Resultado final 1X2 y doble oportunidad 1X / 12 / X2.
- Ambos equipos marcan (BTTS) y totales FT de medio gol.
- Total de goles del local y del visitante con líneas de medio gol.
- Portería a cero, ganar sin recibir goles y total de goles par/impar.
- Marcador correcto, solo con marcadores exactos y tres grupos residuales completos.
- Hándicap europeo de tres resultados con líneas enteras.
- Empate no válido y hándicap/total asiático con líneas enteras o de medio gol, modelando ganar/devolver/perder. Las selecciones con devolución quedan fuera de X3.

No se aceptan líneas asiáticas de cuarto (.25/.75), ni se infieren mercados de mitades, secuencia de goles, córners, tarjetas, remates o jugadores a partir del marcador final. Esos mercados requieren resultados por tiempo, eventos, estadísticas de partido, alineaciones o distribuciones individuales que las fuentes actuales no entregan.

## Catálogo de mercados

La pestaña **Mercados** lista familias comunes de básquet y fútbol, marca qué mercados son calculables hoy y especifica los datos que faltan para los demás. No puede ser una lista exhaustiva de cada variante que ofrece cada casa. En básquet, el motor de partido calcula ganador, spread, total y totales por equipo; mercados por cuarto/mitad, carreras de puntos, secuencias y props individuales requieren modelos y datos independientes.

## Selección y combinadas

El optimizador compartido de básquet y fútbol impone una probabilidad estimada conservadora mínima del **65% por pierna**, tres eventos distintos, una misma casa, cuota combinada dentro de ±5% del objetivo, cuotas recientes, consenso de al menos dos operadores independientes, ventaja frente al mercado y EV positivo. No completa una combinada cuando no existen tres selecciones que cumplan. El umbral del 65% es una regla de filtro sobre estimaciones exploratorias, no una tasa de acierto comprobada.

La probabilidad conjunta se aproxima multiplicando las probabilidades de cada pierna y asumiendo independencia aproximada. No es una simulación conjunta correlacionada y no garantiza que todas las selecciones acierten.

## Validación

Todas las probabilidades de fútbol continúan etiquetadas `EXPLORATORY_NOT_VALIDATED`. El backtest de fútbol informa métricas walk-forward para 1X2, BTTS y Over/Under 2.5 contra una línea base sencilla; no aprueba calibración porque el archivo de resultados retroimportados no aporta marcas temporales históricas completas. No se debe interpretar un porcentaje estimado como probabilidad calibrada.
