from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
from pathlib import Path

PRICES_PER_HOUR = {
    "EC2 t4g.small": 0.0168,
    "IPv4 pública (IP elástica)": 0.005,
    "Disco EBS gp3 16 GB": 16 * 0.08 / 730,
    "Alarma de recuperación": 0.10 / 730,
}
EVENT_START = dt.date(2026, 12, 12)


def aws(profile: str, region: str, *args: str) -> dict | list | None:
    cmd = ["aws", "--profile", profile, "--region", region, *args, "--output", "json"]
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode != 0:
        return None
    return json.loads(out.stdout or "null")


def live_resources(profile: str, region: str) -> list[str]:
    data = aws(profile, region, "resourcegroupstaggingapi", "get-resources",
               "--tag-filters", "Key=project,Values=mcpeers") or {}
    return [r["ResourceARN"] for r in data.get("ResourceTagMappingList", [])]


def instance_hours(profile: str, region: str) -> tuple[str | None, float]:
    data = aws(profile, region, "ec2", "describe-instances", "--filters", "Name=tag:project,Values=mcpeers",
               "Name=instance-state-name,Values=pending,running,stopping,stopped") or {}
    launches = [i["LaunchTime"] for r in data.get("Reservations", []) for i in r["Instances"]]
    if not launches:
        return None, 0.0
    start = min(dt.datetime.fromisoformat(t.replace("Z", "+00:00")) for t in launches)
    return start.isoformat(timespec="minutes"), (dt.datetime.now(dt.timezone.utc) - start).total_seconds() / 3600


def actual_costs(profile: str, region: str) -> tuple[list[tuple[str, float]], str | None]:
    aws(profile, region, "ce", "update-cost-allocation-tags-status",
        "--cost-allocation-tags-status", "TagKey=project,Status=Active")
    end = dt.date.today() + dt.timedelta(days=1)
    data = aws(profile, region, "ce", "get-cost-and-usage",
               "--time-period", f"Start={EVENT_START.isoformat()},End={end.isoformat()}",
               "--granularity", "MONTHLY", "--metrics", "UnblendedCost", "--group-by", "Type=DIMENSION,Key=SERVICE",
               "--filter", json.dumps({"Tags": {"Key": "project", "Values": ["mcpeers"]}}))
    if data is None:
        return [], "Cost Explorer no respondió (¿falta permiso ce:GetCostAndUsage?)"
    rows: dict[str, float] = {}
    for period in data.get("ResultsByTime", []):
        for g in period.get("Groups", []):
            rows[g["Keys"][0]] = rows.get(g["Keys"][0], 0.0) + float(g["Metrics"]["UnblendedCost"]["Amount"])
    return sorted(rows.items(), key=lambda x: -x[1]), None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="iam-projects")
    ap.add_argument("--region", default="us-east-1")
    a = ap.parse_args()
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [f"# Reporte de gastos MCPeers · {now}", ""]

    start, hours = instance_hours(a.profile, a.region)
    lines += ["## Estimación por horas de uso", ""]
    if start:
        lines += [f"La instancia arrancó el {start} (UTC): lleva **{hours:.1f} horas**.", "",
                  "| Recurso | USD/hora | USD hasta ahora |", "|---|---|---|"]
        total = 0.0
        for name, price in PRICES_PER_HOUR.items():
            total += price * hours
            lines.append(f"| {name} | {price:.4f} | {price * hours:.2f} |")
        lines += [f"| **Total estimado** | {sum(PRICES_PER_HOUR.values()):.4f} | **{total:.2f}** |", "",
                  "ECR, Route53, SSM, S3 y los logs de CloudWatch suman centavos y no están en la cuenta.", ""]
    else:
        lines += ["No hay instancias del proyecto: o no se creó o ya se borró. Mirá el gasto real abajo.", ""]

    rows, error = actual_costs(a.profile, a.region)
    lines += ["## Gasto real según Cost Explorer (tag project=mcpeers)", ""]
    if error:
        lines += [error, ""]
    elif not rows:
        lines += ["Todavía sin datos: Cost Explorer tarda hasta 24 h, y el tag `project` tiene que estar activado como "
                  "tag de asignación de costos (este script lo intenta activar). Volvé a correrlo mañana.", ""]
    else:
        lines += ["| Servicio | USD |", "|---|---|"] + [f"| {s} | {c:.2f} |" for s, c in rows]
        lines += [f"| **Total** | **{sum(c for _, c in rows):.2f}** |", ""]

    live = live_resources(a.profile, a.region)
    lines += ["## Recursos que siguen vivos", ""]
    lines += [f"- `{arn}`" for arn in live] if live else ["Ninguno: no queda nada del proyecto en AWS."]
    lines.append("")

    report = "\n".join(lines)
    print(report)
    folder = Path(__file__).parent / "reportes"
    folder.mkdir(exist_ok=True)
    out = folder / f"{dt.datetime.now():%Y-%m-%d_%H%M}.md"
    out.write_text(report, encoding="utf-8")
    print(f"Guardado en {out}")


if __name__ == "__main__":
    main()
