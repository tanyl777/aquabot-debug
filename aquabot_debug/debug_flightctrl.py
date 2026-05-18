import time
from typing import Any, Dict, List, Optional

from config import FlightControllerConfig
from utils.result_types import CheckResult, TrafficLight


class FlightControllerDebugger:
    """PX4/Pixhawk flight controller diagnostics via MAVLink."""

    def __init__(self, config: FlightControllerConfig):
        self.config = config
        self.mav = None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _fail(self, check_name: str, message: str, **details: Any) -> CheckResult:
        return CheckResult(
            component="flight_controller",
            check_name=check_name,
            status=TrafficLight.FAIL,
            message=message,
            details=details,
        )

    def _ok(self, check_name: str, message: str, **details: Any) -> CheckResult:
        return CheckResult(
            component="flight_controller",
            check_name=check_name,
            status=TrafficLight.OK,
            message=message,
            details=details,
        )

    def _warn(self, check_name: str, message: str, **details: Any) -> CheckResult:
        return CheckResult(
            component="flight_controller",
            check_name=check_name,
            status=TrafficLight.WARN,
            message=message,
            details=details,
        )

    def _read_message(self, msg_type: str, deadline: float) -> Optional[Any]:
        """Read one MAVLink message of *msg_type* before *deadline*."""
        while time.monotonic() < deadline:
            msg = self.mav.recv_match(type=msg_type, blocking=False, timeout=0.5)
            if msg is not None:
                return msg
        return None

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------

    def connect(self) -> CheckResult:
        """Open serial port and wait for MAVLink heartbeat."""
        t0 = time.monotonic()
        cfg = self.config.connection
        try:
            from pymavlink import mavutil  # type: ignore

            self.mav = mavutil.mavlink_connection(
                cfg.port,
                baud=cfg.baudrate,
                source_system=self.config.mavlink_system_id,
                source_component=self.config.mavlink_component_id,
            )
        except Exception as exc:
            return self._fail(
                "connect",
                f"无法打开串口 {cfg.port}: {exc}。请检查: (1)端口是否正确 (2)设备是否已连接 (3)权限: sudo usermod -aG dialout $USER",
                port=cfg.port,
                baudrate=cfg.baudrate,
                response_time_ms=(time.monotonic() - t0) * 1000,
                exception=str(exc),
            )

        return self._ok(
            "connect",
            f"成功连接到 {cfg.port} @ {cfg.baudrate} baud",
            port=cfg.port,
            baudrate=cfg.baudrate,
            response_time_ms=(time.monotonic() - t0) * 1000,
        )

    # ------------------------------------------------------------------
    # Heartbeat
    # ------------------------------------------------------------------

    def check_heartbeat(self) -> CheckResult:
        t0 = time.monotonic()
        deadline = t0 + self.config.heartbeat_timeout

        try:
            msg = self.mav.recv_match(type="HEARTBEAT", blocking=True, timeout=self.config.heartbeat_timeout)
        except Exception as exc:
            return self._fail(
                "heartbeat",
                f"接收心跳失败: {exc}",
                response_time_ms=(time.monotonic() - t0) * 1000,
                exception=str(exc),
            )

        if msg is None:
            return self._fail(
                "heartbeat",
                f"未收到心跳(超时{self.config.heartbeat_timeout}s)。检查: (1)飞控是否上电 (2)TELEM1/USB接线是否正确",
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

        type_map = {
            2: "固定翼", 3: "多旋翼", 10: "地面站",
            17: "水面船", 18: "水下ROV", 19: "水面艇",
        }
        autopilot_map = {
            0: "无", 3: "ArduPilot", 8: "PX4", 12: "PX4",
        }
        sys_status_map = {
            0: "未初始化", 1: "未激活", 2: "未解锁",
            3: "待机", 4: "激活", 5: "紧急",
        }

        veh_type = getattr(msg, "type", "?")
        veh_name = type_map.get(veh_type, f"未知类型({veh_type})")
        ap_type = getattr(msg, "autopilot", "?")
        ap_name = autopilot_map.get(ap_type, f"未知({ap_type})")
        base_mode = getattr(msg, "base_mode", 0)
        is_armed = bool(base_mode & 128)
        sys_status = getattr(msg, "system_status", "?")
        status_name = sys_status_map.get(sys_status, f"未知({sys_status})")
        mav_ver = getattr(msg, "mavlink_version", "?")

        return self._ok(
            "heartbeat",
            f"心跳正常 - {ap_name} | {veh_name} | {'已解锁' if is_armed else '未解锁'} | {status_name}",
            vehicle_type=veh_name,
            autopilot=ap_name,
            armed=is_armed,
            system_status=status_name,
            mavlink_version=mav_ver,
            response_time_ms=(time.monotonic() - t0) * 1000,
        )

    # ------------------------------------------------------------------
    # System Status (battery, sensors)
    # ------------------------------------------------------------------

    def check_system_status(self) -> CheckResult:
        t0 = time.monotonic()
        deadline = t0 + 5.0

        msg = self._read_message("SYS_STATUS", deadline)
        if msg is None:
            return self._fail(
                "system_status",
                "未收到SYS_STATUS消息。飞控可能未完全启动或传感器未就绪",
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

        voltage = round(getattr(msg, "voltage_battery", 0) / 1000.0, 2)
        current = round(getattr(msg, "current_battery", 0) / 100.0, 2)
        battery_remaining = getattr(msg, "battery_remaining", -1)
        sensors_present = getattr(msg, "onboard_control_sensors_present", 0)
        sensors_enabled = getattr(msg, "onboard_control_sensors_enabled", 0)
        sensors_health = getattr(msg, "onboard_control_sensors_health", 0)

        sensor_names = {
            0: "3D陀螺仪", 1: "3D加速度计", 2: "3D磁力计",
            3: "气压计", 4: "差分气压", 5: "GPS",
            6: "光流", 8: "3D视觉位置", 10: "激光定位",
            11: "外部视觉位置", 12: "3D角速率控制", 13: "3D姿态稳定",
        }
        unhealthy = []
        for bit, name in sensor_names.items():
            mask = 1 << bit
            if (sensors_present & mask) and (sensors_enabled & mask) and not (sensors_health & mask):
                unhealthy.append(name)

        status = TrafficLight.OK
        warnings = []

        battery_pct = battery_remaining if battery_remaining >= 0 else None
        if battery_pct is not None:
            if battery_pct < 10:
                status = TrafficLight.FAIL
                warnings.append(f"电量严重不足({battery_pct}%)")
            elif battery_pct < 30:
                status = max(status, TrafficLight.WARN)
                warnings.append(f"电量偏低({battery_pct}%)")

        if voltage < self.config.min_battery_voltage:
            status = max(status, TrafficLight.FAIL)
            warnings.append(f"电池电压过低({voltage}V < {self.config.min_battery_voltage}V)")

        if unhealthy:
            status = max(status, TrafficLight.WARN)
            warnings.append(f"传感器异常: {', '.join(unhealthy)}")

        msg_text = "; ".join(warnings) if warnings else "所有传感器正常"

        return CheckResult(
            component="flight_controller",
            check_name="system_status",
            status=status,
            message=msg_text,
            details={
                "voltage_v": voltage,
                "current_a": current,
                "battery_pct": battery_pct,
                "unhealthy_sensors": unhealthy,
                "sensors_present_hex": hex(sensors_present),
                "sensors_health_hex": hex(sensors_health),
                "response_time_ms": (time.monotonic() - t0) * 1000,
            },
        )

    # ------------------------------------------------------------------
    # GPS Status
    # ------------------------------------------------------------------

    FIX_NAMES = {
        0: "无定位", 1: "无修正", 2: "2D定位",
        3: "3D定位", 4: "DGPS", 5: "RTK浮点解", 6: "RTK固定解",
    }

    def check_gps_status(self) -> CheckResult:
        t0 = time.monotonic()
        deadline = t0 + 5.0

        msg = self._read_message("GPS_RAW_INT", deadline)
        if msg is None:
            return self._fail(
                "gps_status",
                "未收到GPS数据。检查GPS模块是否已连接飞控",
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

        fix_type = getattr(msg, "fix_type", 0)
        fix_name = self.FIX_NAMES.get(fix_type, f"未知({fix_type})")
        satellites = getattr(msg, "satellites_visible", 0)
        lat = getattr(msg, "lat", 0) / 1e7
        lon = getattr(msg, "lon", 0) / 1e7
        alt = getattr(msg, "alt", 0) / 1000.0
        eph = getattr(msg, "eph", 65535)  # cm, 65535=unknown

        status = TrafficLight.OK
        notes = [f"{satellites}颗卫星", f"HDOP精度{eph}cm" if eph != 65535 else "精度未知"]

        if fix_type < 2:
            status = TrafficLight.FAIL
            notes.append("无法定位")
        elif fix_type < 3:
            status = TrafficLight.WARN
            notes.append("仅2D定位")
        elif satellites < self.config.min_satellites_fail:
            status = TrafficLight.FAIL
            notes.append(f"卫星数不足({satellites}<{self.config.min_satellites_fail})")
        elif satellites < self.config.min_satellites_warn:
            status = TrafficLight.WARN
            notes.append(f"卫星数偏低({satellites}<{self.config.min_satellites_warn})")

        if eph > 200 and eph != 65535:
            status = max(status, TrafficLight.WARN)
            notes.append("定位精度差")

        return CheckResult(
            component="flight_controller",
            check_name="gps_status",
            status=status,
            message=f"{fix_name} | {', '.join(notes)}",
            details={
                "fix_type": fix_type,
                "fix_name": fix_name,
                "satellites": satellites,
                "latitude": lat,
                "longitude": lon,
                "altitude_m": alt,
                "eph_cm": eph if eph != 65535 else None,
                "response_time_ms": (time.monotonic() - t0) * 1000,
            },
        )

    # ------------------------------------------------------------------
    # RTK Status (verifies RTK UART2 -> Signal Converter -> FC serial path)
    # ------------------------------------------------------------------

    def check_rtk_status(self) -> CheckResult:
        t0 = time.monotonic()
        deadline = t0 + 5.0

        msg = self._read_message("GPS_RTK", deadline)
        if msg is not None:
            baseline_mm = getattr(msg, "baseline_mm", 0)
            rtk_sats = getattr(msg, "rtk_num_satellites_locked", 0)
            return self._ok(
                "rtk_status",
                f"RTK数据正常，基线精度{baseline_mm}mm，锁定{rtk_sats}颗卫星",
                baseline_mm=baseline_mm,
                rtk_satellites=rtk_sats,
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

        # GPS_RTK not available — check GPS_RAW_INT.fix_type instead
        gps_msg = self._read_message("GPS_RAW_INT", t0 + 3.0)
        if gps_msg is None:
            return self._fail(
                "rtk_status",
                "无法验证RTK链路——未收到GPS数据",
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

        fix = getattr(gps_msg, "fix_type", 0)
        if fix == 6:
            return self._ok(
                "rtk_status",
                "RTK固定解已获取，RTK链路(UART2→信号转换器→飞控)验证通过",
                fix_type=fix,
                fix_name="RTK固定解",
                response_time_ms=(time.monotonic() - t0) * 1000,
            )
        elif fix == 5:
            return self._warn(
                "rtk_status",
                "RTK仅浮点解，等待收敛为固定解。基准站信号可能偏弱",
                fix_type=fix,
                fix_name="RTK浮点解",
                response_time_ms=(time.monotonic() - t0) * 1000,
            )
        elif fix == 4:
            return self._warn(
                "rtk_status",
                "仅DGPS定位，RTK差分数据可能未到达飞控。检查信号转换器接线",
                fix_type=fix,
                fix_name="DGPS",
                suggestion="检查信号转换器VCC/GND/VH1/OT1接线，确认RTK基准站已开启",
                response_time_ms=(time.monotonic() - t0) * 1000,
            )
        else:
            return self._warn(
                "rtk_status",
                f"等待RTK定位({self.FIX_NAMES.get(fix, '未知')})。冷启动可能需要数分钟",
                fix_type=fix,
                fix_name=self.FIX_NAMES.get(fix, "未知"),
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

    # ------------------------------------------------------------------
    # Attitude
    # ------------------------------------------------------------------

    def check_attitude(self) -> CheckResult:
        t0 = time.monotonic()
        msg = self._read_message("ATTITUDE", t0 + 3.0)
        if msg is None:
            return self._fail(
                "attitude",
                "未收到姿态数据",
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

        roll = getattr(msg, "roll", 0.0)
        pitch = getattr(msg, "pitch", 0.0)
        yaw = getattr(msg, "yaw", 0.0)

        notes = []
        status = TrafficLight.OK
        max_tilt = 30.0  # degrees — unsafe for a surface boat

        if abs(roll) > max_tilt:
            status = TrafficLight.FAIL
            notes.append(f"横滚异常({roll:.1f}°)")
        elif abs(roll) > 10:
            status = max(status, TrafficLight.WARN)
            notes.append(f"横滚偏大({roll:.1f}°)")

        if abs(pitch) > max_tilt:
            status = TrafficLight.FAIL
            notes.append(f"俯仰异常({pitch:.1f}°)")
        elif abs(pitch) > 10:
            status = max(status, TrafficLight.WARN)
            notes.append(f"俯仰偏大({pitch:.1f}°)")

        msg_text = "姿态正常" if not notes else "; ".join(notes)

        return CheckResult(
            component="flight_controller",
            check_name="attitude",
            status=status,
            message=msg_text,
            details={
                "roll_deg": round(roll, 2),
                "pitch_deg": round(pitch, 2),
                "yaw_deg": round(yaw, 2),
                "response_time_ms": (time.monotonic() - t0) * 1000,
            },
        )

    # ------------------------------------------------------------------
    # Servo / Motor output (verify MAIN OUT activity)
    # ------------------------------------------------------------------

    def check_servo_output(self) -> CheckResult:
        t0 = time.monotonic()
        msg = self._read_message("SERVO_OUTPUT_RAW", t0 + 3.0)
        if msg is None:
            return self._warn(
                "servo_output",
                "未检测到舵机/电机输出信号(可能未解锁)",
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

        # PX4 reports 8 MAIN + 6 AUX in a single msg
        outputs = []
        for i in range(1, 15):
            pwm = getattr(msg, f"servo{i}_raw", 0)
            outputs.append(pwm)

        active = [f"OUT{i+1}={pwm}" for i, pwm in enumerate(outputs) if pwm > 1000]
        active_count = len(active)
        all_zero = all(pwm < 100 for pwm in outputs)

        if active_count == 0 and not all_zero:
            return self._ok(
                "servo_output",
                "PWM通道活动(中位值)",
                active_count=active_count,
                outputs=active[:8],
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

        return CheckResult(
            component="flight_controller",
            check_name="servo_output",
            status=TrafficLight.OK,
            message=f"{active_count}/14个PWM通道有输出" if active_count else "所有通道空闲",
            details={
                "active_count": active_count,
                "active_outputs": active[:8],
                "response_time_ms": (time.monotonic() - t0) * 1000,
            },
        )

    # ------------------------------------------------------------------
    # Run all + cleanup
    # ------------------------------------------------------------------

    def run_all_checks(self) -> List[CheckResult]:
        results: List[CheckResult] = []
        conn_result = self.connect()
        results.append(conn_result)

        if conn_result.status == TrafficLight.FAIL:
            return results

        checks = [
            self.check_heartbeat,
            self.check_system_status,
            self.check_gps_status,
            self.check_rtk_status,
            self.check_attitude,
            self.check_servo_output,
        ]
        for check_fn in checks:
            try:
                result = check_fn()
            except Exception as exc:
                result = self._fail(
                    check_fn.__name__.replace("check_", ""),
                    f"检查异常: {exc}",
                    exception=str(exc),
                )
            results.append(result)

        self.disconnect()
        return results

    def disconnect(self) -> None:
        if self.mav is not None:
            try:
                self.mav.close()
            except Exception:
                pass
            self.mav = None


# Standalone entry point
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Flight Controller Hardware Diagnostic")
    parser.add_argument("--port", default="/dev/ttyUSB0", help="Serial port")
    parser.add_argument("--baud", type=int, default=115200, help="Baud rate")
    args = parser.parse_args()

    from config import SerialPortConfig

    cfg = FlightControllerConfig(
        connection=SerialPortConfig(port=args.port, baudrate=args.baud),
    )
    debugger = FlightControllerDebugger(cfg)
    for r in debugger.run_all_checks():
        print(f"[{r.status.value}] {r.check_name}: {r.message}")
        if r.details:
            for k, v in r.details.items():
                if k != "response_time_ms":
                    print(f"  {k}: {v}")
