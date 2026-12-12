from __future__ import annotations

from typing import Any


class Surface:
    def __init__(self) -> None:
        self.components: list[dict[str, Any]] = []

    def add(self, kind: str, /, **props: Any) -> str:
        cid = f"c{len(self.components)}"
        self.components.append({"id": cid, "component": {kind: props}})
        return cid

    def text(self, value: Any, hint: str = "body") -> str:
        return self.add("Text", text={"literalString": str(value)}, usageHint=hint)

    def column(self, *children: str) -> str:
        return self.add("Column", children={"explicitList": [c for c in children if c]})

    def row(self, *children: str) -> str:
        return self.add("Row", children={"explicitList": [c for c in children if c]})

    def card(self, *children: str) -> str:
        return self.add("Card", child=self.column(*children))

    def divider(self) -> str:
        return self.add("Divider")

    def badge(self, value: str, tone: str = "neutral") -> str:
        return self.add("Badge", text=value, tone=tone)

    def status(self, title: str, detail: str = "", tone: str = "ok") -> str:
        return self.add("Status", title=title, detail=detail, tone=tone)

    def metric(self, label: str, value: Any) -> str:
        return self.add("Metric", label=label, value=str(value))

    def table(self, columns: list[str], rows: list[list[Any]]) -> str:
        return self.add("Table", columns=columns, rows=[[str(x) for x in r] for r in rows])

    def chart(self, title: str, series: list[dict[str, Any]], kind: str = "line", unit: str = "") -> str:
        return self.add("Chart", kind=kind, title=title, series=series, unit=unit)

    def button(self, label: str, action: str, primary: bool = False, **context: Any) -> str:
        return self.add("Button", child=self.text(label), primary=primary,
                        action={"name": action, "context": [{"key": k, "value": {"literalString": str(v)}}
                                                            for k, v in context.items()]})

    def messages(self, root: str) -> list[dict[str, Any]]:
        return [{"surfaceUpdate": {"surfaceId": "main", "components": self.components}},
                {"beginRendering": {"surfaceId": "main", "root": root}}]
