import time
from functools import reduce
from typing import Any, Dict, List, Optional, Tuple

from config import RTKDirectConfig
from utils.result_types import CheckResult, TrafficLight


class RTKDebugger:
    """RTK module direct diagnostics via UART1 (NMEA sentences)."""

    COMMON_BAUDRATES = [9600, 38400, 57600, 115200, 230400]

    def __init__(self, config: RTKDirectConfig):
        self.config = config
        self.ser = None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _skip(self, check_name: str, reason: str = "RTK UART1未连接树莓派(enabled=False)") -> CheckResult:
        return CheckResult(
            component="rtk_direct",
            check_name=check_name,
            status=TrafficLight.SKIP,
            message=reason,
        )

    def _result(self, check_name: str, status: TrafficLight, message: str, **details) -> CheckResult:
        return CheckResult(
            component="rtk_direct",
            check_name=check_name,
            status=status,
            message=message,
            details=details,
        )

    @staticmethod
    def _nmea_checksum(sentence: str) -> Tuple[bool, int, int]:
        """Validate NMEA checksum. Returns (valid, computed, expected)."""
        try:
            data, cs = sentence.split("*", 1)
            cs_expected = int(cs.strip(), 16)
            cs_computed = reduce(lambda x, y: x ^ y, (ord(c) for c in data.lstrip("$")), 0)
            return cs_computed == cs_expected, cs_computed, cs_expected
        except (ValueError, AttributeError):
            return False, 0, 0

    @staticmethod
    def parse_gga(sentence: str) -> Dict[str, Any]:
        """Parse a $--GGA sentence into a dict of parsed values."""
        fields = sentence.split(",")
        if len(fields) < 15:
            return {}

        def to_float(val: str) -> float:
            try:
                return float(val)
            except (ValueError, TypeError):
                return 0.0

        def to_int(val: str) -> int:
            try:
                return int(val)
            except (ValueError, TypeError):
                return 0

        lat_raw = float(fields[2]) if fields[2] else 0.0
        lat_deg = int(lat_raw / 100)
        lat_min = lat_raw - lat_deg * 100
        latitude = (lat_deg + lat_min / 60.0) * (-1 if fields[3] == "S" else 1)

        lon_raw = float(fields[4]) if fields[4] else 0.0
        lon_deg = int(lon_raw / 100)
        lon_min = lon_raw - lon_deg * 100
        longitude = (lon_deg + lon_min / 60.0) * (-1 if fields[5] == "W" else 1)

        return {
            "time_utc": fields[1],
            "latitude": round(latitude, 7),
            "latitude_dir": fields[3],
            "longitude": round(longitude, 7),
            "longitude_dir": fields[5],
            "fix_quality": to_int(fields[6]),
            "satellites": to_int(fields[7]),
            "hdop": to_float(fields[8]),
            "altitude_m": to_float(fields[9]),
            "altitude_unit": fields[10],
            "geoid_separation_m": to_float(fields[11]),
            "dgps_age_s": fields[13],
            "dgps_ref_id": fields[14].split("*")[0] if "*" in fields[14] else fields[14],
        }

    FIX_QUALITY_NAMES = {
        0: "无效", 1: "单点定位(GPS)", 2: "伪距差分(DGPS)",
        3: "PPS", 4: "RTK固定解", 5: "RTK浮点解",
        6: "推算定位", 7: "手动输入", 8: "仿真模式",
    }

    # ------------------------------------------------------------------
    # Connection + auto-baud
    # ------------------------------------------------------------------

    def connect(self) -> CheckResult:
        if not self.config.enabled:
            return self._skip("connect")

        t0 = time.monotonic()
        cfg = self.config.connection
        last_error = ""

        import serial

        baudrates = [cfg.baudrate] + [b for b in self.COMMON_BAUDRATES if b != cfg.baudrate]
        for baud in baudrates:
            try:
                ser = serial.Serial(
                    port=cfg.port,
                    baudrate=baud,
                    timeout=1.0,
                    parity=serial.PARITY_NONE,
                    stopbits=serial.STOPBITS_ONE,
                    bytesize=serial.EIGHTBITS,
                )
                # Try to read a valid NMEA sentence
                deadline = time.monotonic() + 3.0
                valid = False
                while time.monotonic() < deadline:
                    line = ser.readline()
                    if not line:
                        continue
                    try:
                        decoded = line.decode("ascii", errors="ignore").strip()
                    except Exception:
                        continue
                    if decoded.startswith("$") and "GGA" in decoded:
                        ok, _, _ = self._nmea_checksum(decoded)
                        if ok:
                            valid = True
                            break
                if valid:
                    self.ser = ser
                    msg = f"RTK模块 {cfg.port} @ {baud}baud 已连接"
                    if baud != cfg.baudrate:
                        msg += f"(自动探测，配置值为{cfg.baudrate})"
                    return self._result(
                        "connect", TrafficLight.OK, msg,
                        port=cfg.port, baudrate=baud, auto_detected=baud != cfg.baudrate,
                        response_time_ms=(time.monotonic() - t0) * 1000,
                    )
                ser.close()
            except Exception as exc:
                last_error = str(exc)
                continue

        return self._result(
            "connect",
            TrafficLight.FAIL,
            f"无法连接RTK模块 {cfg.port}。{last_error}。检查: (1)UART1接线(TX↔RX) (2)RTK模块供电 (3)波特率",
            port=cfg.port,
            baudrates_tried=baudrates,
            exception=last_error,
            response_time_ms=(time.monotonic() - t0) * 1000,
        )

    # ------------------------------------------------------------------
    # Read NMEA sentences
    # ------------------------------------------------------------------

    def read_nmea_sentences(self, duration: float = 5.0) -> CheckResult:
        if not self.config.enabled:
            return self._skip("read_nmea")
        if self.ser is None:
            return self._result("read_nmea", TrafficLight.FAIL, "RTK串口未打开")

        t0 = time.monotonic()
        deadline = t0 + duration
        sentence_counts: Dict[str, int] = {}
        total = 0
        checksum_fail = 0
        last_gga: Dict[str, Any] = {}

        while time.monotonic() < deadline:
            line = self.ser.readline()
            if not line:
                continue
            try:
                decoded = line.decode("ascii", errors="ignore").strip()
            except Exception:
                continue

            if not decoded.startswith("$"):
                continue

            ok, _, _ = self._nmea_checksum(decoded)
            if not ok:
                checksum_fail += 1
                continue

            total += 1
            # Identify NMEA sentence type
            parts = decoded.split(",")
            talker_sentence = parts[0].lstrip("$")
            if len(talker_sentence) >= 3:
                sentence_type = talker_sentence[-3:]
            else:
                sentence_type = "UNK"

            sentence_counts[sentence_type] = sentence_counts.get(sentence_type, 0) + 1

            if sentence_type == "GGA":
                last_gga = self.parse_gga(decoded)

        elapsed = time.monotonic() - t0
        checksum_fail_pct = (checksum_fail / max(checksum_fail + total, 1)) * 100

        status = TrafficLight.OK
        notes = []
        if total == 0:
            status = TrafficLight.FAIL
            notes.append("未收到有效NMEA语句")
        elif checksum_fail_pct > 20:
            status = TrafficLight.WARN
            notes.append(f"校验和失败率{checksum_fail_pct:.0f}%——可能波特率不匹配或UART线路噪声")
        else:
            notes.append(f"{total}条有效语句")

        if last_gga:
            notes.append(f"位置{last_gga.get('latitude', 0):.6f},{last_gga.get('longitude', 0):.6f}")

        return self._result(
            "read_nmea", status, "; ".join(notes) if notes else "NMEA读取完成",
            valid_sentences=total,
            checksum_failures=checksum_fail,
            checksum_fail_pct=round(checksum_fail_pct, 1),
            sentence_types=sentence_counts,
            last_position=f"{last_gga.get('latitude', 0):.6f},{last_gga.get('longitude', 0):.6f}" if last_gga else None,
            duration_s=round(elapsed, 1),
            response_time_ms=(time.monotonic() - t0) * 1000,
        )

    # ------------------------------------------------------------------
    # Check RTK fix quality (from GGA)
    # ------------------------------------------------------------------

    def check_fix_quality(self) -> CheckResult:
        if not self.config.enabled:
            return self._skip("check_fix")
        if self.ser is None:
            return self._result("check_fix", TrafficLight.FAIL, "RTK串口未打开")

        t0 = time.monotonic()
        deadline = t0 + self.config.fix_wait_timeout

        while time.monotonic() < deadline:
            line = self.ser.readline()
            if not line:
                continue
            try:
                decoded = line.decode("ascii", errors="ignore").strip()
            except Exception:
                continue

            if not decoded.startswith("$") or "GGA" not in decoded:
                continue

            ok, _, _ = self._nmea_checksum(decoded)
            if not ok:
                continue

            gga = self.parse_gga(decoded)
            fix_q = gga.get("fix_quality", 0)
            fix_name = self.FIX_QUALITY_NAMES.get(fix_q, f"未知({fix_q})")
            sats = gga.get("satellites", 0)

            if fix_q == 4:
                return self._result(
                    "check_fix",
                    TrafficLight.OK,
                    f"RTK固定解已获取({sats}颗卫星)",
                    fix_quality=fix_q,
                    fix_name=fix_name,
                    satellites=sats,
                    latitude=gga.get("latitude"),
                    longitude=gga.get("longitude"),
                    response_time_ms=(time.monotonic() - t0) * 1000,
                )
            elif fix_q == 5:
                return self._result(
                    "check_fix",
                    TrafficLight.WARN,
                    f"RTK浮点解({sats}颗卫星)，等待收敛",
                    fix_quality=fix_q,
                    fix_name=fix_name,
                    satellites=sats,
                    response_time_ms=(time.monotonic() - t0) * 1000,
                )

        # Timed out without RTK fix
        self.ser.flushInput()
        return self._result(
            "check_fix",
            TrafficLight.WARN,
            f"等待RTK固定解超时({self.config.fix_wait_timeout}s)。检查: (1)基准站是否上电 (2)RTCM数据是否通过UART2发出",
            wait_timeout_s=self.config.fix_wait_timeout,
            suggestion="确认RTK基准站已上电并播发差分数据，UART2连接到信号转换器",
            response_time_ms=(time.monotonic() - t0) * 1000,
        )

    # ------------------------------------------------------------------
    # Run all + cleanup
    # ------------------------------------------------------------------

    def run_all_checks(self) -> List[CheckResult]:
        if not self.config.enabled:
            return [self._skip("rtk_direct", "RTK UART1未连接树莓派，跳过全部直接测试。RTK状态通过飞控MAVLink间接验证。")]

        results: List[CheckResult] = []
        conn_result = self.connect()
        results.append(conn_result)
        if conn_result.status == TrafficLight.FAIL:
            return results

        for check_fn in [self.read_nmea_sentences, self.check_fix_quality]:
            try:
                results.append(check_fn())
            except Exception as exc:
                results.append(
                    self._result(
                        check_fn.__name__.replace("check_", "").replace("read_", ""),
                        TrafficLight.FAIL,
                        f"检查异常: {exc}",
                        exception=str(exc),
                    )
                )

        self.disconnect()
        return results

    def disconnect(self) -> None:
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None


# Standalone entry point
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="RTK Module Direct Diagnostic")
    parser.add_argument("--port", default="/dev/ttyAMA0", help="Serial port for RTK UART1")
    parser.add_argument("--baud", type=int, default=115200, help="Baud rate")
    parser.add_argument("--no-auto-baud", action="store_true", help="Disable auto-baud detection")
    args = parser.parse_args()

    from config import SerialPortConfig

    cfg = RTKDirectConfig(
        enabled=True,
        connection=SerialPortConfig(port=args.port, baudrate=args.baud),
    )
    debugger = RTKDebugger(cfg)
    for r in debugger.run_all_checks():
        print(f"[{r.status.value}] {r.check_name}: {r.message}")
        if r.details:
            for k, v in r.details.items():
                if k not in ("response_time_ms",):
                    print(f"  {k}: {v}")
