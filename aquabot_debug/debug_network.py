import platform
import socket
import subprocess
import sys
import time
from typing import List, Optional

from config import NetworkConfig
from utils.result_types import CheckResult, TrafficLight


class NetworkDebugger:
    """4G industrial router network connectivity diagnostics."""

    def __init__(self, config: NetworkConfig):
        self.config = config

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _result(self, check_name: str, status: TrafficLight, message: str, **details) -> CheckResult:
        return CheckResult(
            component="network",
            check_name=check_name,
            status=status,
            message=message,
            details=details,
        )

    # ------------------------------------------------------------------
    # Network interface check
    # ------------------------------------------------------------------

    def check_interface(self) -> CheckResult:
        t0 = time.monotonic()
        interface_type = "unknown"
        interface_name = "unknown"
        is_up = False
        ip_address = ""

        try:
            import netifaces  # type: ignore
        except ImportError:
            netifaces = None

        if netifaces is not None:
            gws = netifaces.gateways()
            default = gws.get("default", {})
            if default:
                iface = default[netifaces.AF_INET][1] if netifaces.AF_INET in default else ""
            else:
                iface = ""

            if iface:
                for if_name in netifaces.interfaces():
                    if if_name == iface or if_name == "lo":
                        continue
                    addrs = netifaces.ifaddresses(if_name)
                    if netifaces.AF_INET in addrs:
                        interface_info = addrs[netifaces.AF_INET][0]
                        ip_addr = interface_info.get("addr", "")
                        if not ip_addr.startswith("127."):
                            interface_name = if_name
                            ip_address = ip_addr
                            is_up = True
                            break

            if interface_name.startswith("wwan") or interface_name.startswith("ppp"):
                interface_type = "4G蜂窝"
            elif interface_name.startswith("eth") or interface_name.startswith("enp"):
                interface_type = "以太网"
            elif interface_name.startswith("wlan"):
                interface_type = "WiFi"
        else:
            # Fallback: use `ip route` on Linux
            try:
                result = subprocess.run(
                    ["ip", "-4", "route", "show", "default"],
                    capture_output=True, text=True, timeout=5,
                )
                if result.returncode == 0 and result.stdout.strip():
                    parts = result.stdout.strip().split()
                    for i, p in enumerate(parts):
                        if p == "dev" and i + 1 < len(parts):
                            interface_name = parts[i + 1]
                            break
                    is_up = "UP" in result.stdout or interface_name != "unknown"
            except (FileNotFoundError, subprocess.TimeoutExpired):
                pass

            # Try to get IP via socket
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.settimeout(1)
                s.connect(("8.8.8.8", 80))
                ip_address = s.getsockname()[0]
                s.close()
            except Exception:
                ip_address = ""

        status = TrafficLight.OK
        msg = f"{interface_type}接口 {interface_name} | IP: {ip_address or '未分配'}"

        if not is_up and not ip_address:
            status = TrafficLight.WARN
            msg = f"网络接口{interface_name}未获取到IP(DHCP问题?)"
        elif not ip_address:
            status = TrafficLight.FAIL
            msg = "无活跃网络接口——检查4G路由器是否上电，网线是否连接"

        return self._result(
            "interface", status, msg,
            interface_name=interface_name,
            interface_type=interface_type,
            is_up=is_up,
            ip_address=ip_address,
            response_time_ms=(time.monotonic() - t0) * 1000,
        )

    # ------------------------------------------------------------------
    # Ping connectivity
    # ------------------------------------------------------------------

    def check_connectivity(self) -> CheckResult:
        t0 = time.monotonic()

        host = self.config.test_host
        count = str(self.config.ping_count)
        timeout_sec = str(max(1, self.config.ping_timeout_ms // 1000))

        is_windows = platform.system() == "Windows"
        cmd = ["ping", "-n" if is_windows else "-c", count, "-W" if not is_windows else "-w", timeout_sec, host]
        # Fix Windows args: ping -n 4 -w 2000 host
        if is_windows:
            cmd = ["ping", "-n", count, "-w", str(self.config.ping_timeout_ms), host]

        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=self.config.ping_timeout_ms / 1000 + 5)
            output = result.stdout + result.stderr

            packet_loss = 100
            avg_rtt = None

            if is_windows:
                import re
                loss_match = re.search(r"\((\d+)% loss\)", output)
                avg_match = re.search(r"Average = (\d+)ms", output)
                if loss_match:
                    packet_loss = int(loss_match.group(1))
                if avg_match:
                    avg_rtt = float(avg_match.group(1))
            else:
                import re
                loss_match = re.search(r"(\d+)% packet loss", output)
                avg_match = re.search(r"rtt min/avg/max/mdev = [\d.]+/([\d.]+)/", output)
                if loss_match:
                    packet_loss = int(loss_match.group(1))
                if avg_match:
                    avg_rtt = float(avg_match.group(1))

            if packet_loss == 100:
                return self._result(
                    "connectivity",
                    TrafficLight.FAIL,
                    f"无法ping通{host}({packet_loss}%丢包)。检查: (1)4G路由器WAN指示灯 (2)SIM卡是否欠费 (3)天线信号强度",
                    host=host,
                    packet_loss_pct=packet_loss,
                    response_time_ms=(time.monotonic() - t0) * 1000,
                )
            elif packet_loss > 0:
                return self._result(
                    "connectivity",
                    TrafficLight.WARN,
                    f"{host}存在丢包({packet_loss}%)，RTT={avg_rtt:.0f}ms。4G信号可能不稳定",
                    host=host,
                    packet_loss_pct=packet_loss,
                    avg_rtt_ms=avg_rtt,
                    response_time_ms=(time.monotonic() - t0) * 1000,
                )
            else:
                if avg_rtt and avg_rtt > self.config.latency_fail_ms:
                    sub_status = TrafficLight.FAIL
                elif avg_rtt and avg_rtt > self.config.latency_warn_ms:
                    sub_status = TrafficLight.WARN
                else:
                    sub_status = TrafficLight.OK

                return self._result(
                    "connectivity", sub_status,
                    f"{host}连通(0%丢包, RTT={avg_rtt:.0f}ms)" if avg_rtt else f"{host}连通(0%丢包)",
                    host=host,
                    packet_loss_pct=0,
                    avg_rtt_ms=avg_rtt,
                    response_time_ms=(time.monotonic() - t0) * 1000,
                )

        except subprocess.TimeoutExpired:
            return self._result(
                "connectivity",
                TrafficLight.FAIL,
                f"Ping {host}超时({self.config.ping_timeout_ms}ms)",
                host=host,
                response_time_ms=(time.monotonic() - t0) * 1000,
            )
        except FileNotFoundError:
            return self._result(
                "connectivity",
                TrafficLight.FAIL,
                "系统未找到ping命令",
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

    # ------------------------------------------------------------------
    # DNS resolution
    # ------------------------------------------------------------------

    def check_dns_resolution(self, test_domain: str = "baidu.com") -> CheckResult:
        t0 = time.monotonic()
        try:
            socket.getaddrinfo(test_domain, 80)
            elapsed = (time.monotonic() - t0) * 1000

            if elapsed > 2000:
                return self._result(
                    "dns_resolution",
                    TrafficLight.WARN,
                    f"DNS解析{test_domain}较慢({elapsed:.0f}ms)",
                    domain=test_domain,
                    resolution_ms=round(elapsed, 0),
                    response_time_ms=elapsed,
                )
            return self._result(
                "dns_resolution",
                TrafficLight.OK,
                f"DNS解析正常({test_domain}, {elapsed:.0f}ms)",
                domain=test_domain,
                resolution_ms=round(elapsed, 0),
                response_time_ms=elapsed,
            )
        except socket.gaierror:
            return self._result(
                "dns_resolution",
                TrafficLight.FAIL,
                f"DNS解析失败({test_domain})——检查路由器DNS设置",
                domain=test_domain,
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

    # ------------------------------------------------------------------
    # NTRIP endpoint (optional, validates RTK correction data path)
    # ------------------------------------------------------------------

    def check_ntrip_endpoint(self) -> CheckResult:
        if self.config.ntrip_host is None:
            return self._result("ntrip_endpoint", TrafficLight.SKIP, "未配置NTRIP主机，跳过")

        t0 = time.monotonic()
        host = self.config.ntrip_host
        port = self.config.ntrip_port

        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(5.0)
            sock.connect((host, port))
            sock.close()
            return self._result(
                "ntrip_endpoint",
                TrafficLight.OK,
                f"NTRIP服务器 {host}:{port} 可达——RTK差分数据链路正常",
                host=host,
                port=port,
                response_time_ms=(time.monotonic() - t0) * 1000,
            )
        except socket.timeout:
            return self._result(
                "ntrip_endpoint",
                TrafficLight.WARN,
                f"NTRIP服务器 {host}:{port} 连接超时——检查4G网络或NTRIP服务状态",
                host=host,
                port=port,
                response_time_ms=(time.monotonic() - t0) * 1000,
            )
        except ConnectionRefusedError:
            return self._result(
                "ntrip_endpoint",
                TrafficLight.FAIL,
                f"NTRIP服务器 {host}:{port} 拒绝连接——服务可能未启动",
                host=host,
                port=port,
                response_time_ms=(time.monotonic() - t0) * 1000,
            )
        except Exception as exc:
            return self._result(
                "ntrip_endpoint",
                TrafficLight.FAIL,
                f"NTRIP连接失败({host}:{port}): {exc}",
                host=host,
                port=port,
                exception=str(exc),
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

    # ------------------------------------------------------------------
    # Run all
    # ------------------------------------------------------------------

    def run_all_checks(self) -> List[CheckResult]:
        results: List[CheckResult] = []

        checks = [
            self.check_interface,
            self.check_connectivity,
            self.check_dns_resolution,
            self.check_ntrip_endpoint,
        ]
        for check_fn in checks:
            try:
                results.append(check_fn())
            except Exception as exc:
                results.append(
                    self._result(
                        check_fn.__name__.replace("check_", ""),
                        TrafficLight.FAIL,
                        f"检查异常: {exc}",
                        exception=str(exc),
                    )
                )
        return results


# Standalone entry point
if __name__ == "__main__":
    cfg = NetworkConfig()
    debugger = NetworkDebugger(cfg)
    for r in debugger.run_all_checks():
        print(f"[{r.status.value}] {r.check_name}: {r.message}")
