"""Console colorized output and log-file formatting for health reports."""

import json
import os
from dataclasses import asdict
from datetime import datetime
from enum import Enum
from typing import Optional

from .result_types import CheckResult, HealthReport, TrafficLight


class _ReportEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, Enum):
            return obj.value
        return super().default(obj)


def _report_to_dict(report: HealthReport) -> dict:
    """Convert HealthReport to JSON-safe dict with enum values."""
    results = []
    for r in report.results:
        results.append({
            "component": r.component,
            "check_name": r.check_name,
            "status": r.status.value,
            "message": r.message,
            "details": r.details,
            "response_time_ms": r.response_time_ms,
            "exception": r.exception,
        })
    return {
        "timestamp": report.timestamp,
        "overall_status": report.overall_status.value,
        "summary": report.summary,
        "results": results,
    }

# ANSI color codes
_COLORS = {
    TrafficLight.OK: "\033[92m",    # green
    TrafficLight.WARN: "\033[93m",  # yellow
    TrafficLight.FAIL: "\033[91m",  # red
    TrafficLight.SKIP: "\033[96m",  # cyan
}
_ICONS = {
    TrafficLight.OK: "OK",
    TrafficLight.WARN: "WARN",
    TrafficLight.FAIL: "FAIL",
    TrafficLight.SKIP: "SKIP",
}
_RESET = "\033[0m"
_BOLD = "\033[1m"


def _status_str(status: TrafficLight, colored: bool = True) -> str:
    icon = _ICONS[status]
    if colored:
        return f"{_COLORS[status]}{icon:>5s}{_RESET}"
    return f"{icon:>5s}"


def _color_text(text: str, status: TrafficLight, colored: bool = True) -> str:
    if colored:
        return f"{_COLORS[status]}{text}{_RESET}"
    return text


def format_console_report(report: HealthReport, colored: bool = True) -> str:
    """Format a HealthReport as a colorized console table."""
    lines = []
    sep = "─" * 72

    # Banner
    overall = report.overall_status
    banner_color = _COLORS.get(overall, "")
    banner_text = {
        TrafficLight.OK: "系统硬件状态: 正常",
        TrafficLight.WARN: "系统硬件状态: 部分异常",
        TrafficLight.FAIL: "系统硬件状态: 故障",
        TrafficLight.SKIP: "系统硬件状态: 未检测",
    }.get(overall, "系统硬件状态: 未知")

    lines.append("")
    lines.append(_color_text(f"  {sep}", overall, colored))
    lines.append(_color_text(f"  {banner_text}", overall, colored))
    lines.append(_color_text(f"  {sep}", overall, colored))
    lines.append("")

    # Summary counts
    s = report.summary
    summary_parts = []
    for st in [TrafficLight.OK, TrafficLight.WARN, TrafficLight.FAIL, TrafficLight.SKIP]:
        cnt = s.get(st.value, 0)
        if colored:
            summary_parts.append(f"{_COLORS[st]}{st.value}: {cnt}{_RESET}")
        else:
            summary_parts.append(f"{st.value}: {cnt}")
    lines.append(f"  {report.timestamp}  |  {'  '.join(summary_parts)}")
    lines.append("")

    # Table header
    lines.append(f"  {'检查项':<18s} {'组件':<22s} {'状态':>6s}   {'说明'}")
    lines.append(f"  {'-' * 18} {'-' * 22} {'-' * 6}   {'-' * 30}")

    # Rows
    for r in report.results:
        comp = r.component[:21]
        check = r.check_name[:17]
        status_str = _status_str(r.status, colored)
        msg = r.message[:60]
        lines.append(f"  {check:<18s} {comp:<22s} {status_str}   {msg}")

    lines.append("")

    # Supplemental details: show response times and key metrics
    for r in report.results:
        if r.status == TrafficLight.SKIP:
            continue
        rt = r.response_time_ms
        detail_items = []
        if rt > 0:
            detail_items.append(f"耗时{rt:.0f}ms")

        # Pick interesting details
        for k, v in r.details.items():
            if k in ("response_time_ms",):
                continue
            if isinstance(v, float):
                detail_items.append(f"{k}={v:.1f}")
            elif isinstance(v, (int, str)) and len(str(v)) < 30:
                detail_items.append(f"{k}={v}")

        if detail_items:
            lines.append(f"    [{_status_str(r.status, colored)}] {r.check_name}: {', '.join(detail_items[:5])}")

    return "\n".join(lines)


def generate_log_report(report: HealthReport, filepath: str) -> None:
    """Write HealthReport to a log file (plain text + JSON appendix)."""
    os.makedirs(os.path.dirname(filepath) or ".", exist_ok=True)

    text_lines = [
        f"=== AquaBot Hardware Debug Report ===",
        f"Timestamp: {report.timestamp}",
        f"Overall: {report.overall_status.value}",
        f"Summary: OK={report.summary.get('OK', 0)} WARN={report.summary.get('WARN', 0)} FAIL={report.summary.get('FAIL', 0)} SKIP={report.summary.get('SKIP', 0)}",
        "",
    ]
    for r in report.results:
        text_lines.append(
            f"[{r.status.value:>5s}] {r.component}/{r.check_name}: {r.message} "
            f"(rt={r.response_time_ms:.0f}ms)"
        )
        if r.details:
            for k, v in r.details.items():
                if k != "response_time_ms":
                    text_lines.append(f"       {k}: {v}")

    text_lines.append("")
    text_lines.append("--- JSON ---")
    text_lines.append(json.dumps(_report_to_dict(report), indent=2, ensure_ascii=False, cls=_ReportEncoder))
    text_lines.append("")

    with open(filepath, "a", encoding="utf-8") as f:
        f.write("\n".join(text_lines))


def format_json_report(report: HealthReport) -> str:
    """Format HealthReport as a JSON string."""
    return json.dumps(_report_to_dict(report), indent=2, ensure_ascii=False, cls=_ReportEncoder)
