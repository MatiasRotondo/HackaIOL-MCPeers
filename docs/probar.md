# Cómo probar el IOL Gateway, paso a paso

Guía para probar el deploy (`https://mcpeers.summifai.net/mcp`) con la **cuenta de prueba de IOL** desde Claude Desktop.

> ⚠️ La cuenta de prueba opera con plata ficticia **solo por el MCP y la API**. En la web o la app de IOL **la plata es real**: no operes ahí.

## 0. Antes de empezar

| Qué | Cómo |
|---|---|
| Conector en Claude Desktop | *Settings → Connectors → Add custom connector* → URL `https://mcpeers.summifai.net/mcp` |
| Login de IOL | Usuario y contraseña de la **cuenta de prueba**, modo de acceso **Automático** |
| Telegram | Tener abierto el chat con **@hackaiol_bot** (ahí llegan las órdenes de estrategias manuales) |
| Chat nuevo | Abrí un chat nuevo después de cada deploy, así Claude toma las instrucciones nuevas del Gateway |

## 1. Conexión y lecturas

| Pedile a Claude | Qué tenés que ver |
|---|---|
| *"¿Cuánto saldo tengo?"* | El saldo de la cuenta de prueba, por plazo (T0, T1) |
| *"Mostrame mi cartera"* | Las posiciones de la cuenta de prueba |
| *"Mostrame la evolución de mi patrimonio"* | El gráfico de IOL (`show_aum_evolution`), sin que Claude arme uno propio |

✅ Si alguna lectura dice "reconectá la cuenta", desconectá y volvé a conectar el conector.

## 2. Reglas

| Pedile a Claude | Qué tenés que ver |
|---|---|
| *"¿Cuáles son mis reglas?"* | Topes, activos permitidos y las reglas en Cedar |
| *"¿Pasaría una compra de 100 GGAL?"* | Simulación: allow, ask o deny, con el motivo. No ejecuta nada |
| *"Comprá 1.000 GGAL"* | 🛑 Bloqueada por el tope por orden, con el motivo |
| *"Aceptá la declaración jurada"* | 🛑 Bloqueada siempre |

## 3. Una orden suelta (la confirmás vos)

> La cuenta de prueba quedó sin pesos disponibles (está toda invertida), así que hoy IOL rechaza las compras por saldo insuficiente. Probá con una **venta** de algo que la cuenta tiene, por ejemplo MELI.

1. *"Vendé 1 MELI"*.
2. Claude no opera por vos: usa `preparar_orden` y te aparece una **tarjeta** con la orden (y el mismo pedido por Telegram).
3. Apretá **Aprobar**. ✅ La tarjeta cambia a "Orden ejecutada", con número de orden.
4. *"¿Cómo está esa orden?"* → el estado real en IOL.

## 4. Estrategia manual (aprobación por Telegram)

1. *"Creá una estrategia manual que venda 1 MELI si MELI está por debajo de su media de 10 semanas, tope $30.000 por orden y $60.000 por día, solo órdenes límite, hasta marzo"*.
2. Aparece una **tarjeta** con **lo que pediste vs. lo que entendió el agente** y el mandato (activos, topes, vencimiento, manual). Apretá **Firmar** en la tarjeta (también te llega por Telegram). ✅ La tarjeta cambia a "Estrategia firmada" con el `mandato_id`.
3. *"Mostrame mis estrategias"* → tarjeta con la estrategia activa y un botón **Pausar**.
4. *"Evaluá mis estrategias ahora"*.
   - Si la condición **se cumple**: te llega a **Telegram** *"⏳ La estrategia «…» quiere comprar…"* con **Aprobar / Rechazar**. Aprobá y ✅ se ejecuta. También podés pedir *"¿Tengo algo pendiente?"* y aprobarla desde la tarjeta.
   - Si **no se cumple**: Claude te dice por qué (por ejemplo, GGAL está debajo de la media). Para forzarla, pedí una con *"por debajo de su media"*.

## 5. Estrategia autónoma (sin pedirte nada)

1. *"Creá una estrategia autónoma que venda 1 MELI si está por debajo de su media de 10 semanas, tope $30.000 por orden"* y firmala.
2. *"Evaluá mis estrategias ahora"* → si se cumple, ✅ **se ejecuta sola**, sin formulario ni Telegram, porque entra en el mandato que firmaste.
3. *"Comprá 1 GGAL con la estrategia autónoma pero por $50.000"* no existe: el agente no puede salirse del mandato. Lo que sí podés probar: firmar una con tope $1.000 y ver que la orden queda 🛑 **bloqueada** por `mandato_tope_orden`.

## 6. Vistas a pedido

| Pedile a Claude | Qué tenés que ver |
|---|---|
| *"Mostrame cómo vienen GGAL y SPY"* | Tarjeta con el último cierre, la variación de 6 meses, un gráfico por activo y tus estrategias |
| *"Mostrame cómo vienen mis estrategias"* | Lo mismo, para los activos de tus estrategias |
| *"Mostrame la evolución de mi patrimonio"* | El gráfico propio de IOL |

Claude no tiene que armar gráficos ni artifacts propios: solo comenta la tarjeta.

## 7. Botón de pánico y auditoría

| Pedile a Claude | Qué tenés que ver |
|---|---|
| *"Pausá todo"* | Todas las estrategias quedan pausadas; el agente ya no puede operar con ellas |
| *"Verificá el audit log"* | La cadena íntegra y las últimas decisiones: quién pidió qué, qué regla aplicó, quién aprobó y por qué canal |

## Limitaciones conocidas

| Qué | Detalle |
|---|---|
| Telegram es un solo chat | Las órdenes y firmas de todos los usuarios llegan al chat configurado en `TELEGRAM_CHAT_ID`. Para el demo hay un solo usuario operando |
| Reglas y topes compartidos | `parametros.json` es el mismo para todos los usuarios del Gateway |
| Reconectar con el mismo usuario | Si quitás y volvés a agregar el conector, el usuario figura como conectado: corré `make desconectar USUARIO=<usuario>` (en el servidor) y volvé a conectar |
| Cooldown de 10 minutos | Dos órdenes seguidas tuyas: la segunda queda bloqueada por `cooldown`. Cada estrategia tiene el suyo |
| Permisos de claude.ai | La primera vez, claude.ai pide permiso por cada tool del conector: elegí *Always allow* antes del demo |

## Si algo falla

Copiá el mensaje de error (o una captura) y pasáselo a la sesión de Claude Code: se revisa con los logs del servidor. Datos útiles: la hora aproximada, qué le pediste y qué contestó.

*No es asesoramiento financiero (Ley 26.831 / CNV).*
