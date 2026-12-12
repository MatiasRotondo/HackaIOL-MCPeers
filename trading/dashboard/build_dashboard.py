from __future__ import annotations

import json
from pathlib import Path

DS = {"type": "frser-sqlite-datasource", "uid": "trading"}
RANGE = "ts BETWEEN ${__from:date:seconds} AND ${__to:date:seconds}"
BOT_SALES = "net_bps IS NOT NULL AND symbol NOT IN ('GGAL', 'AL30D')"
_id = 0


def q(sql: str, ref: str = "A") -> dict:
    return {"refId": ref, "datasource": DS, "queryText": sql, "rawQueryText": sql, "queryType": "table",
            "timeColumns": ["time", "ts"]}


def panel(kind: str, title: str, x: int, y: int, w: int, h: int, targets: list[dict], **extra) -> dict:
    global _id
    _id += 1
    p = {"id": _id, "type": kind, "title": title, "datasource": DS, "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "targets": targets}
    p.update(extra)
    return p


def steps(*pairs) -> dict:
    return {"mode": "absolute", "steps": [{"color": c, "value": v} for v, c in pairs]}


def by_name(name: str, *props) -> dict:
    return {"matcher": {"id": "byName", "options": name}, "properties": [{"id": k, "value": v} for k, v in props]}


def stat(title: str, sql: str, x: int, w: int, unit: str = "none", decimals: int = 0, thresholds: dict | None = None,
         description: str = "") -> dict:
    return panel("stat", title, x, 0, w, 4, [q(sql)], description=description,
                 fieldConfig={"defaults": {"unit": unit, "decimals": decimals, "color": {"mode": "thresholds"},
                                           "thresholds": thresholds or steps((None, "red"), (0, "green"))},
                              "overrides": []},
                 options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": "/.*/", "values": False},
                          "colorMode": "background", "graphMode": "none", "textMode": "value", "justifyMode": "center"})


EXPLAINER = """
### ¿Cómo decide el bot cuándo comprar?

Cada activo tiene un **precio habitual**: el promedio de sus precios de los últimos minutos.
Los precios suben y bajan alrededor de ese valor, como un resorte.

- 🟢 **Oportunidad**: el precio cayó **0,6 % o más** por debajo de lo habitual. El bot compra, esperando que vuelva.
- 🟡 **Se acerca**: está barato, pero todavía no lo suficiente.
- ⚪ **Normal**: cerca de su precio habitual.
- 🟠 **Caro**: por encima de lo habitual. El bot no compra.

Si ya tenemos ese activo, no vuelve a comprarlo.

Después de comprar, deja una orden de venta un **1,15 % más arriba**, que cubre las comisiones (0,5 % por operación) y deja ganancia.
"""


def build() -> dict:
    blue = steps((None, "blue"))
    panels = [
        stat("Ganado en ventas (ARS)", "SELECT realized FROM pnl WHERE currency = 'ARS'", 0, 6, "locale",
             description="Ganancia o pérdida de lo que ya vendimos, neta de comisiones. Esta plata ya es nuestra."),
        stat("Ganado en ventas (USD)", "SELECT realized FROM pnl WHERE currency = 'USD'", 6, 6, "currencyUSD", 2,
             description="Lo mismo, para las operaciones en dólares."),
        stat("Ventas con ganancia", f"SELECT SUM(net_bps > 0) || ' de ' || COUNT(*) AS v FROM trades WHERE {BOT_SALES}",
             12, 6, thresholds=steps((None, "green")),
             description="Operaciones que el bot cerró (compró y vendió) y cuántas dejaron ganancia neta."),
        stat("Posiciones abiertas", "SELECT COUNT(*) FROM positions", 18, 6, thresholds=blue,
             description="Activos comprados que todavía esperan su precio de venta. Su resultado está en la tabla "
                         "de abajo."),
        panel("table", "Qué está haciendo el bot", 0, 4, 12, 10, [q(
            "SELECT ts * 1000 AS Hora, msg AS Evento FROM events ORDER BY ts DESC, rowid DESC LIMIT 60")],
              options={"showHeader": True, "cellHeight": "md"},
              fieldConfig={"defaults": {"custom": {"align": "left"}}, "overrides": [
                  by_name("Hora", ("unit", "time:HH:mm:ss"), ("custom.width", 90))]}),
        panel("timeseries", "Ganado en ventas a lo largo del día", 12, 4, 12, 10,
              [q("SELECT ts AS time, ars AS \"Pesos\", usd AS \"Dólares\" FROM realized_hist ORDER BY ts")],
              description="Suma acumulada de lo ganado en cada venta, neto de comisiones. Sube un escalón con "
                          "cada venta. No incluye las posiciones abiertas.",
              fieldConfig={"defaults": {"custom": {"lineWidth": 2, "fillOpacity": 15, "gradientMode": "opacity",
                                                   "showPoints": "always", "pointSize": 6,
                                                   "lineInterpolation": "stepAfter", "thresholdsStyle": {"mode": "line+area"}},
                                        "thresholds": steps((None, "transparent"))},
                           "overrides": [
                               by_name("Pesos", ("unit", "locale"),
                                       ("color", {"mode": "fixed", "fixedColor": "green"})),
                               by_name("Dólares", ("unit", "currencyUSD"), ("custom.axisPlacement", "right"),
                                       ("color", {"mode": "fixed", "fixedColor": "purple"}))]},
              options={"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}}),
        panel("table", "Lo que tenemos ahora · resultado por realizar", 0, 14, 24, 9, [q(
            "SELECT symbol AS Activo, CASE currency WHEN 'USD' THEN 'Dólares' ELSE 'Pesos' END AS Moneda, "
            "qty AS Cantidad, entry AS \"Compramos a\", bid AS \"Vale ahora\", ROUND(pnl, 2) AS \"Por realizar\", "
            "ROUND(pnl_bps / 100.0, 2) AS \"Resultado\", ROUND(target, 2) AS \"Vendemos en\", "
            "ROUND(to_target_bps / 100.0, 2) AS \"Le falta subir\" FROM positions ORDER BY pnl_bps DESC")],
              description="Cada activo comprado, cuánto ganaría o perdería si se vendiera al precio actual (todavía no es plata ganada) y a qué precio está puesta la venta.",
              fieldConfig={"defaults": {"custom": {"align": "auto"}}, "overrides": [
                  by_name("Resultado", ("unit", "percent"), ("decimals", 2),
                          ("custom.cellOptions", {"type": "color-background", "mode": "gradient"}),
                          ("thresholds", steps((None, "red"), (0, "green")))),
                  by_name("Por realizar", ("decimals", 2),
                          ("custom.cellOptions", {"type": "color-text"}),
                          ("thresholds", steps((None, "red"), (0, "green")))),
                  by_name("Le falta subir", ("unit", "percent"), ("decimals", 2))]}),
        panel("text", "Cómo leer el radar", 0, 23, 8, 14, [], options={"mode": "markdown", "content": EXPLAINER}),
        panel("barchart", "Radar de oportunidades · ¿qué tan lejos está cada precio de lo habitual?", 8, 23, 16, 14,
              [q("SELECT symbol AS Activo, ROUND(dev_bps / 100.0, 2) AS \"Diferencia\" FROM latest "
                 "WHERE ts > strftime('%s','now') - 120 ORDER BY dev_bps")],
              description="Barra hacia la izquierda: el precio está por debajo de lo habitual. "
                          "Si llega a −0,6 % se pinta de verde y el bot compra.",
              fieldConfig={"defaults": {"unit": "percent", "decimals": 2, "min": -1.5, "max": 1.5,
                                        "color": {"mode": "thresholds"},
                                        "thresholds": steps((None, "green"), (-0.6, "yellow"), (-0.3, "#8e8e8e"),
                                                            (0.3, "orange")),
                                        "custom": {"axisCenteredZero": True, "fillOpacity": 85, "lineWidth": 0,
                                                   "axisPlacement": "auto", "axisGridShow": True,
                                                   "thresholdsStyle": {"mode": "off"}}},
                           "overrides": []},
              options={"orientation": "horizontal", "xField": "Activo", "showValue": "always", "barWidth": 0.75,
                       "groupWidth": 0.7, "colorByField": "Diferencia", "legend": {"showLegend": False},
                       "tooltip": {"mode": "single"}, "xTickLabelSpacing": 0, "stacking": "none",
                       "text": {"valueSize": 12}}),
    ]
    return {
        "uid": "iol-trading", "title": "IOL Simulador · Bot de trading", "tags": ["hackaiol", "trading"],
        "timezone": "America/Argentina/Buenos_Aires", "refresh": "5s", "schemaVersion": 39, "editable": True,
        "graphTooltip": 1, "time": {"from": "now-1h", "to": "now"}, "templating": {"list": []}, "panels": panels,
    }


if __name__ == "__main__":
    out = Path(__file__).parent / "provisioning" / "dashboards" / "trading.json"
    out.write_text(json.dumps(build(), ensure_ascii=False, indent=2), encoding="utf-8")
    print(out)
