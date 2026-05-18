"""System health orchestrator — runs all subsystem debuggers and generates reports."""

import os
from datetime import datetime
from typing import Dict, List, Optional

from config import SystemConfig
from debug_camera import CameraDebugger
from debug_flightctrl import FlightControllerDebugger
from debug_network import NetworkDebugger
from debug_rtk import RTKDebugger
from utils.report_formatter import format_console_report, format_json_report, generate_log_report
from utils.result_types import CheckResult, HealthReport, TrafficLight


class SystemHealthChecker:
    """Orchestrates all hardware subsystem debuggers and produces a unified HealthReport."""

    def __init__(self, config: SystemConfig):
        self.config = config

    # ------------------------------------------------------------------
    # Run checks
    # ------------------------------------------------------------------

    def run_all_checks(self) -> HealthReport:
        """Run all subsystem checks and return a HealthReport."""
        timestamp = datetime.now().isoformat()
        all_results: List[CheckResult] = []

        # Flight Controller
        try:
            fc = FlightControllerDebugger(self.config.flight_ctrl)
            all_results.extend(fc.run_all_checks())
        except Exception as exc:
            all_results.append(
                CheckResult(
                    component="flight_controller",
                    check_name="init",
                    status=TrafficLight.FAIL,
                    message=f"飞控调试器初始化失败: {exc}",
                    exception=str(exc),
                )
            )

        # RTK Direct (if UART1 wired)
        try:
            rtk = RTKDebugger(self.config.rtk_direct)
            all_results.extend(rtk.run_all_checks())
        except Exception as exc:
            all_results.append(
                CheckResult(
                    component="rtk_direct",
                    check_name="init",
                    status=TrafficLight.SKIP,
                    message=f"RTK模块调试器初始化失败: {exc}",
                    exception=str(exc),
                )
            )

        # Camera
        try:
            cam = CameraDebugger(self.config.camera)
            all_results.extend(cam.run_all_checks())
        except Exception as exc:
            all_results.append(
                CheckResult(
                    component="camera",
                    check_name="init",
                    status=TrafficLight.FAIL,
                    message=f"摄像头调试器初始化失败: {exc}",
                    exception=str(exc),
                )
            )

        # Network
        try:
            net = NetworkDebugger(self.config.network)
            all_results.extend(net.run_all_checks())
        except Exception as exc:
            all_results.append(
                CheckResult(
                    component="network",
                    check_name="init",
                    status=TrafficLight.FAIL,
                    message=f"网络调试器初始化失败: {exc}",
                    exception=str(exc),
                )
            )

        return self._build_report(timestamp, all_results)

    def run_checks_for(self, components: List[str]) -> HealthReport:
        """Run checks for specific components only."""
        timestamp = datetime.now().isoformat()
        all_results: List[CheckResult] = []
        valid = {"flight_ctrl", "rtk", "camera", "network"}
        requested = set(components)

        component_map = {
            "flight_ctrl": ("flight_controller", lambda: FlightControllerDebugger(self.config.flight_ctrl).run_all_checks()),
        }

        def _fc_runner():
            return FlightControllerDebugger(self.config.flight_ctrl).run_all_checks()

        def _rtk_runner():
            return RTKDebugger(self.config.rtk_direct).run_all_checks()

        def _cam_runner():
            return CameraDebugger(self.config.camera).run_all_checks()

        def _net_runner():
            return NetworkDebugger(self.config.network).run_all_checks()

        runners: Dict[str, tuple] = {
            "flight_ctrl": ("flight_controller", _fc_runner),
            "rtk": ("rtk_direct", _rtk_runner),
            "camera": ("camera", _cam_runner),
            "network": ("network", _net_runner),
        }

        for name in ["flight_ctrl", "rtk", "camera", "network"]:
            if name not in requested:
                all_results.append(
                    CheckResult(
                        component=runners[name][0] if name in runners else name,
                        check_name="skipped",
                        status=TrafficLight.SKIP,
                        message="未选择此组件",
                    )
                )
                continue

            try:
                _, runner = runners[name]
                all_results.extend(runner())
            except Exception as exc:
                all_results.append(
                    CheckResult(
                        component=runners[name][0],
                        check_name="init",
                        status=TrafficLight.FAIL,
                        message=f"调试器运行失败: {exc}",
                        exception=str(exc),
                    )
                )

        return self._build_report(timestamp, all_results)

    # ------------------------------------------------------------------
    # Report building
    # ------------------------------------------------------------------

    def _build_report(self, timestamp: str, results: List[CheckResult]) -> HealthReport:
        summary: Dict[str, int] = {st.value: 0 for st in TrafficLight}
        overall = TrafficLight.SKIP

        for r in results:
            summary[r.status.value] += 1

        # Overall = worst of all non-SKIP results
        priorities = [TrafficLight.FAIL, TrafficLight.WARN, TrafficLight.OK, TrafficLight.SKIP]
        for st in priorities:
            if summary.get(st.value, 0) > 0:
                overall = st
                break

        return HealthReport(
            timestamp=timestamp,
            results=results,
            summary=summary,
            overall_status=overall,
        )

    # ------------------------------------------------------------------
    # Output
    # ------------------------------------------------------------------

    def generate_console_report(self, report: HealthReport, colored: bool = True) -> str:
        return format_console_report(report, colored=colored)

    def generate_json_report(self, report: HealthReport) -> str:
        return format_json_report(report)

    def generate_log_report(self, report: HealthReport, filepath: str) -> None:
        generate_log_report(report, filepath)

    def check_system_resources(self) -> CheckResult:
        """Check Raspberry Pi system resources (CPU temp, disk, memory)."""
        import platform

        details = {}
        status = TrafficLight.OK
        warnings = []

        # CPU temperature (Raspberry Pi specific)
        temp_path = "/sys/class/thermal/thermal_zone0/temp"
        try:
            with open(temp_path, "r") as f:
                cpu_temp = int(f.read().strip()) / 1000.0
                details["cpu_temp_c"] = round(cpu_temp, 1)
                if cpu_temp > 85:
                    status = TrafficLight.FAIL
                    warnings.append(f"CPU过热({cpu_temp:.1f}C>85C)")
                elif cpu_temp > 75:
                    status = max(status, TrafficLight.WARN)
                    warnings.append(f"CPU温度偏高({cpu_temp:.1f}C>75C)")
        except FileNotFoundError:
            details["cpu_temp_c"] = None

        # Disk space
        try:
            import shutil
            usage = shutil.disk_usage("/")
            disk_free_gb = usage.free / (1024**3)
            disk_pct = usage.used / usage.total * 100
            details["disk_free_gb"] = round(disk_free_gb, 1)
            details["disk_used_pct"] = round(disk_pct, 1)
            if disk_free_gb < 1:
                status = TrafficLight.FAIL
                warnings.append(f"磁盘空间不足({disk_free_gb:.1f}GB)")
            elif disk_free_gb < 5:
                status = max(status, TrafficLight.WARN)
                warnings.append(f"磁盘空间偏低({disk_free_gb:.1f}GB)")
        except Exception:
            pass

        # Memory
        try:
            import psutil
            mem = psutil.virtual_memory()
            details["mem_total_gb"] = round(mem.total / (1024**3), 1)
            details["mem_available_gb"] = round(mem.available / (1024**3), 1)
            details["mem_used_pct"] = round(mem.percent, 1)
            if mem.percent > 90:
                status = max(status, TrafficLight.WARN)
                warnings.append(f"内存使用率偏高({mem.percent:.0f}%)")
        except ImportError:
            pass

        return CheckResult(
            component="system",
            check_name="system_resources",
            status=status,
            message="系统资源正常" if not warnings else "; ".join(warnings),
            details=details,
        )
