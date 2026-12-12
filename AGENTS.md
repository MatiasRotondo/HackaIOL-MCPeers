# AGENTS.md

Instrucciones para cualquier agente de código del equipo (Claude Code, Codex, Cursor, Gemini CLI). `CLAUDE.md` lo importa.

## Contexto

- **Evento:** HackaIOL, sábado 12/12/2026 de 11 a 19 h. Equipo de 3. Todo el código se escribe en el día.
- **Proyecto:** el IOL Gateway ([`README.md`](README.md), [`docs/arquitectura.md`](docs/arquitectura.md)).
- **Idioma:** respondé en español rioplatense, directo. **Toda la documentación va en español** (README, `docs/`, mensajes al usuario). Solo el código va en inglés, sin comentarios. Los commits, en español, atómicos y claros.
- **README:** es requisito del jurado que explique con claridad cómo levantar y correr el proyecto. Cada pieza nueva (Gateway, agente, deploy) suma al README sus requisitos, sus comandos y cómo verificar que anda.
- **El sábado no hay mercado:** todo se desarrolla y se demuestra contra el mock (`make mock`).

## MCP de IOL

- URL real: `https://mcp.invertironline.com` (OAuth). Modos de acceso: *Automático*, *Confirmar operaciones* y *Solo lectura*.
- Tools core: `get_balance`, `get_portfolio`, `get_asset_quote`, `get_price_history`, `validate_order`, `place_order`, `get_order_status`.
- No tiene cripto (se usa el CEDEAR IBIT) ni noticias.

## Seguridad (no negociable)

1. **Nunca** llames una tool operativa (`place_order`, `cancel_order`, `place_caucion`, `subscribe_fci`, `redeem_fci`, `create_stop_loss_or_take_profit`, `delete_stop_loss_or_take_profit`, `accept_ddjj`) contra la cuenta real sin `IOL_LIVE=1` **y** una confirmación humana explícita. El guard las bloquea: no intentes esquivarlo.
2. `accept_ddjj` tiene efecto legal: ningún agente la llama nunca.
3. El agente de inversiones no tiene acceso directo a IOL: todo pasa por el Gateway.
4. Las policies son *fail-closed*: cualquier error termina en *deny*.
5. Nunca escribas en el repo tokens, `.env`, montos o tenencias reales, DNI, CUIT ni CBU.
6. Lenguaje del producto: informa, simula y explica. Nunca "comprá" ni "te recomendamos".

## Reglas de trabajo

- Lo no verificado lleva `[SUPUESTO]`; los números de ejemplo, `[ILUSTRATIVO]`.
- Los números los calcula el código o una tool; el LLM explica.
- Las decisiones van a [`docs/decisiones.md`](docs/decisiones.md).

## Comandos

```bash
make setup                          # instalar y crear .env
make mock                           # mock del MCP de IOL en :8765
make probar [URL=…]                 # verificar que el mock responde
```
