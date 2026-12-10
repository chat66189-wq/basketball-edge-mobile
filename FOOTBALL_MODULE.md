# Basketball & Football Edge Analyst — datos, mercados y controles (v20.8)

## Historial de fútbol sin API-Football

El módulo de fútbol utiliza **OpenFootball / football.json**, un archivo público de fixtures y resultados FT, bajo licencia **CC0 1.0**. No requiere API-Football, SportAPI ni una clave de datos deportivos. El backend consulta el índice público y los JSON de cada competición/temporada; la app guarda los partidos localmente en IndexedDB bajo el tipo `football_games`.

La importación añade hasta seis temporadas publicadas de una competición y utiliza IDs estables; repetir la importación actualiza esos registros y no borra el historial de básquet ni los picks. La lista de ligas no es universal y la cobertura varía. El índice de OpenFootball se actualiza diariamente, pero los archivos upstream no tienen garantía de actualización en tiempo real.

OpenFootball aporta principalmente **fecha calendario, equipos y marcador final**. La fuente adicional open-matchday agrega, cuando hay cobertura, **marcadores al descanso, remates, tiros al arco, faltas, córners FT y por mitad, tarjetas y minutos de gol**. Esa cobertura es desigual: el propio proyecto informa alrededor de 20% de partidos con HT, 19% con estadísticas/córners y 8% con minutos de gol; los córners por mitad están disponibles en las diez ligas principales. Un campo vacío significa dato no disponible, nunca cero. <https://github.com/oladeeayo/open-matchday>

Cuando la muestra reciente ya contiene diez marcadores pero la cobertura de tiros, tiros a puerta, córners o amarillas es inferior al 70%, el backend consulta también el índice abierto de temporadas actuales de todas las ligas publicadas, filtrando los equipos solicitados. La búsqueda de informes de partido trabaja en varios idiomas y revisa hasta 28 encuentros por análisis, con hasta 12 páginas candidatas por encuentro; además usa informes enlazados de ScoutPicks y resúmenes públicos de ESPN cuando el torneo tiene correspondencia. La búsqueda de fichas está ampliada a Statz, Stadiro, PacySports, VJStats, Tribuna, ScoutPicks, PlayerStats, Football Fallout, BettingOdds, Cancha América y otros portales públicos. Sólo se aceptan rutas de informes de partido; antes de incorporar datos se verifican equipos, fecha y marcador final. Las métricas independientes se completan una por una; una estadística ausente no descarta las demás. Las páginas que difieren en una cifra se conservan como conflicto, sin elegir arbitrariamente un valor. El extractor reconoce etiquetas en varios idiomas y tablas con valores tanto antes como después del nombre de la métrica. Además de tiros, tiros a puerta, córners y tarjetas, se extraen faltas, fuera de juego, atajadas, entradas, posesión, pases, pases precisos, saques de meta, saques de banda, centros y tiros libres cuando la fuente los publica.

El importador conserva esos campos opcionales y deriva goles del segundo tiempo solo cuando HT y FT son válidos (FT−HT). La fecha sigue marcada como `calendar_day_only`, ubicada al final del día con buffer adicional de 24 horas para reducir fuga temporal. Los datos retroimportados no incluyen marcas históricas completas de publicación. open-matchday es para uso personal/no comercial, requiere atribución y conserva los términos de los proveedores originales.

## Cuotas y calendario

El escáner de picks conserva **OddsPapi únicamente para calendario/cuotas actuales**, no para construir el historial estadístico. Football usa `sportId=10`; basketball usa `sportId=11`. Para una combinada con cuotas reales, el plan de OddsPapi debe incluir fútbol y al menos dos casas independientes con el mercado completo. Si no existe esa cobertura, el sistema informa que no hay datos suficientes y no inventa cuotas. API-Football ya no es necesario en el flujo normal del apartado Fútbol.

## Modelo de fútbol

El modelo FT de goles es una distribución Poisson independiente con tasas de ataque/defensa local/visitante, ponderación temporal y regularización. Requiere al menos 80 resultados previos de la competición exacta y 12 partidos anteriores de cada equipo, aplica una ventana histórica de 900 días y exige que los resultados lleven más de 24 horas disponibles antes del inicio estimado.

Para estadísticas de conteo y períodos (córners, remates, tiros al arco, faltas, amarillas/rojas, goles del primer/segundo tiempo y córners por mitad) se utiliza un **modelo Poisson de conteos separado**, nunca el promedio de goles FT. Exige al menos 40 partidos de competición con la estadística y 8 observaciones por equipo; si la cobertura no llega, el mercado no es analizable. Cada campo faltante se excluye, nunca se convierte en cero. El modelo es exploratorio y no está calibrado; los mercados raros como tarjetas rojas pueden abstenerse por falta de frecuencia o datos.

El escáner de cuotas puede analizar, siempre que el catálogo de OddsPapi identifique el mercado y las casas publiquen el conjunto completo de precios:
- Resultado final 1X2 y doble oportunidad 1X / 12 / X2.
- Ambos equipos marcan (BTTS) y totales FT de medio gol.
- Total de goles del local y del visitante con líneas de medio gol.
- Portería a cero, ganar sin recibir goles y total de goles par/impar.
- Marcador correcto, solo con marcadores exactos y tres grupos residuales completos.
- Hándicap europeo de tres resultados con líneas enteras.
- Empate no válido y hándicap/total asiático con líneas enteras o de medio gol, modelando ganar/devolver/perder. Las selecciones con devolución quedan fuera de X3.
- 1X2, doble oportunidad, BTTS, totales .5 y, si están publicados, totales de equipo del primer y segundo tiempo. Se estiman con muestras HT o FT−HT separadas.
- Totales FT de córners, remates, tiros al arco, faltas, tarjetas amarillas y rojas.
- Totales de córners de primer y segundo tiempo, solo donde existen esas columnas.
 
No se aceptan líneas asiáticas de cuarto (.25/.75). Permanecen bloqueados HT/FT (resultado combinado entre tiempos), secuencia/tiempo y equipo del primer gol, próximos goles, offsides, penalti, corners por equipo/hándicap, puntos de tarjeta y props de jugadores: requieren datos de eventos ligados al equipo, reglas específicas o minutos/alineaciones y modelos adicionales.

## Catálogo de mercados

La pestaña **Mercados** lista familias comunes de básquet y fútbol, marca qué mercados son calculables hoy y especifica los datos que faltan para los demás. No puede ser una lista exhaustiva de cada variante que ofrece cada casa. En básquet, el motor de partido calcula ganador, spread, total y totales por equipo; mercados por cuarto/mitad, carreras de puntos, secuencias y props individuales requieren modelos y datos independientes.

## Selección y combinadas

El optimizador compartido de básquet y fútbol impone una probabilidad estimada conservadora mínima del **65% por pierna**, tres eventos distintos, una misma casa, cuota combinada dentro de ±5% del objetivo, cuotas recientes, consenso de al menos dos operadores independientes, ventaja frente al mercado y EV positivo. No completa una combinada cuando no existen tres selecciones que cumplan. El umbral del 65% es una regla de filtro sobre estimaciones exploratorias, no una tasa de acierto comprobada.

La probabilidad conjunta se aproxima multiplicando las probabilidades de cada pierna y asumiendo independencia aproximada. No es una simulación conjunta correlacionada y no garantiza que todas las selecciones acierten.

## Validación

Todas las probabilidades de fútbol continúan etiquetadas `EXPLORATORY_NOT_VALIDATED`. El backtest de fútbol informa métricas walk-forward para 1X2, BTTS y Over/Under 2.5 contra una línea base sencilla; no aprueba calibración porque el archivo de resultados retroimportados no aporta marcas temporales históricas completas. No se debe interpretar un porcentaje estimado como probabilidad calibrada.
