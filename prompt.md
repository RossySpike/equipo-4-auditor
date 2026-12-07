Para que integrar los agentes sea fácil, propongo que todos usemos el mismo stack. Propongo usar el que ya usó el equipo de AG-CTX y les funcionó completo y gratis (si tienen alguna otra sugerencia o recomendación me pueden decir):

Stack recomendado.

• n8n: para construir el agente (workflow exportable en .json) • Render (plan gratis, Docker): para tenerlo en línea 24/7 • Neon (PostgreSQL gratis): para los datos y el registro/traza del agente • OpenRouter(modelos gratuitos) la IA. Cada equipo con su propia clave • UptimeRobot: ping cada 5 min para que Render no se duerma

Esto si es obligatorio que esté igual entre todos, o sigamos la misma estructura:

Contrato JSON v1.0 del enunciado (sección 7), sin renombrar campos

Rutas iguales: POST https://.onrender.com/webhook/ag-xxx/invoke GET .../webhook/ag-xxx/health Mock: .../webhook/ag-xxx-mock/invoke

Responder siempre HTTP 200 con el sobre del contrato; el resultado va en status (completed, needs_info, rejected o failed)

Fechas en ISO con zona -04:00

Cada equipo nos dice cuánto tarda su agente en responder, para configurar el timeout

Nada de claves en el código: todo en variables de entorno

Si algún equipo ya avanzó en Python u otra herramienta, tranquilos, no hay que rehacer nada: mientras respete el contrato y las rutas, se integra igual. n8n es la recomendación, el contrato es lo obligatorio.

Para esta semana sería bueno que cada equipo manda un JSON de ejemplo de lo que recibe y devuelve (o su mock en línea)

Cualquier duda con el despliegue, escriban por aquí o al privado y vemos.

Sería bueno ya esta semana tener todo esto de cada agente, porque nosotros como equipo orquestador tenemos la responsabilidad de sacar el modelo adelante e integrar todo bien, y estoy seguro que habrán full problemas por el camino y la idea es ir avanzando y notificando posibles arreglos que se requieran de algunos agentes Buenos días, muchachos! Complementando lo que pasó Andrés, dejamos por aquí unos detalles puntuales del contrato para que los JSON que manden esta semana ya encajen a la primera y nos ahorremos retrabajo al integrar:

Hay unas cosas que conviene aclarar para todos los equipos:

Claves en snake_case: usemos guion bajo en todos los campos del sobre y del output (ej. execution_id, agent_id, business_profile_id, context_pack, started_at, facts_used), porque en el PDF del enunciado varios salen con espacio por error de formato.

Errores en n8n y needs_info: para cumplir con responder siempre HTTP 200, configuren manejo de errores en sus nodos de IA (OpenRouter gratis suele tirar 429) para que devuelva el sobre con status: "failed", code: "LLM_ERROR" y retryable: true en lugar de un HTTP 500 vacío. Si algún agente responde status: "needs_info", indiquen qué falta dentro de output.missing_info para saber qué preguntarle al usuario por WhatsApp.

Para el Acta y Registro: cuando pasen sus JSON / URL del mock y el tiempo estimado que pidió Andrés, incluyan también la versión (ej. "1.0") para armar el registro oficial de la sección y compartírselos.

Otras cosas si son puntuales para algunos equipos: • AG-CTX (Equipo 02): Confirmar que cargan el perfil dinámicamente según el business_profile_id que les mandemos (para la prueba de cambio de negocio en la defensa). • AG-EST (Eq. 05), AG-BOR (Eq. 01) y AG-COP (Eq. 06): cuando AG-AUD rechace una pieza (return_to), les vamos a reenviar la solicitud agregando en su input un campo llamado hallazgos (lista [], vacía en el intento 1 y con las correcciones del Auditor en los intentos 2 y 3) para que sus agentes sepan qué corregir. • AG-BOR (Eq. 01) y AG-PUB (Eq. 07): porfa alineen entre ustedes el formato de asset_url (URL HTTPS pública y directa a un JPEG en proporción 1:1 o 4:5) para que la API de Instagram no la rechace cuando pasemos a pruebas reales. • AG-AUD (Eq. 04) y AG-PUB (Eq. 07): pónganse de acuerdo entre ustedes en la fórmula exacta del content_hash (por ejemplo, SHA-256 de asset_url + caption) y nos avisan cuál acordaron para dejarla en el acta. Con AG-PUB confirmamos también que el interruptor de pruebas va dentro de input como "modo": "dry_run" o "real".

Con eso ya quedaría todo amarrado para que el flujo corra limpio. Cualquier detalle o ajuste que vean cuando armen sus JSON nos escriben por aquí y lo dejamos fijo en el acta. Otra cosa, tengan cuidado con dejar pings cada 5–10 min todo el mes contra un /health que consulte Neon gratis. Neon tiene un límite mensual de horas activas de cómputo y, si la BD no logra suspenderse, se les pueden quemar las horas antes de la defensa y les pausa el servicio.

Pueden hacer dos cosas para resolver eso

Si van a seguir en Neon pausen el keep-alive cuando no estén probando (o hagan que el ping despierte Render sin consultar la BD) y préndanlo completo solo para el ensayo general y la defensa.

Si quieren dejarlo 24/7 sin límite de horas de cómputo pueden usar Supabase gratis conectando por el Session Pooler (puerto 5432, que soporta IPv4 desde Render).

Esto es solo interno de cada equipo, el contrato JSON y las URLs no cambian en nada pero la idea es no llegar limitados a la defensa
