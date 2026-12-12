@AGENTS.md

# Específico de Claude Code

- `.mcp.json` trae `iol-mock` (local, **usalo por defecto**) e `iol` (real, en *Solo lectura*; se autentica con `/mcp`).
- El hook de `.claude/settings.json` (`mcpeers/guard/hook.py`) bloquea las tools operativas contra `iol`. Si una queda bloqueada, avisá al humano: no busques otro camino.
- Claude Code no muestra MCP Apps: para ver las tarjetas del Gateway se usa Claude Desktop.
