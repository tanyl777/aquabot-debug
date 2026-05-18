#!/usr/bin/env python3
"""
水产智能养殖船 - 硬件调试套件 CLI

用法:
    python run_debug.py all                    运行全部检查
    python run_debug.py flight_ctrl            仅飞控
    python run_debug.py rtk                    仅RTK模块(UART1直连)
    python run_debug.py camera                 仅水下摄像头
    python run_debug.py network                仅4G网络
    python run_debug.py flight_ctrl camera     多组件
    python run_debug.py all --json             JSON格式输出
    python run_debug.py all --log report.log   保存到日志文件
    python run_debug.py all --config cfg.json  加载配置文件
"""

import argparse
import json
import sys
from typing import Dict, List, Optional

from config import (
    CameraConfig,
    FlightControllerConfig,
    NetworkConfig,
    RTKDirectConfig,
    SerialPortConfig,
    SystemConfig,
)
from debug_system import SystemHealthChecker
from utils.result_types import TrafficLight


def load_config_json(filepath: str) -> SystemConfig:
    """Load SystemConfig from a JSON file."""
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)

    fc_data = data.get("flight_ctrl", {})
    conn_data = fc_data.get("connection", {})
    fc = FlightControllerConfig(
        connection=SerialPortConfig(
            port=conn_data.get("port", "/dev/ttyUSB0"),
            baudrate=conn_data.get("baudrate", 115200),
            timeout=conn_data.get("timeout", 2.0),
        ),
        mavlink_system_id=fc_data.get("mavlink_system_id", 255),
        heartbeat_timeout=fc_data.get("heartbeat_timeout", 5.0),
        min_satellites_warn=fc_data.get("min_satellites_warn", 8),
        min_satellites_fail=fc_data.get("min_satellites_fail", 4),
        min_battery_voltage=fc_data.get("min_battery_voltage", 10.5),
    )

    rtk_data = data.get("rtk_direct", {})
    rtk_conn = rtk_data.get("connection", {})
    rtk = RTKDirectConfig(
        enabled=rtk_data.get("enabled", False),
        connection=SerialPortConfig(
            port=rtk_conn.get("port", "/dev/ttyAMA0"),
            baudrate=rtk_conn.get("baudrate", 115200),
        ),
        nmea_timeout=rtk_data.get("nmea_timeout", 5.0),
        fix_wait_timeout=rtk_data.get("fix_wait_timeout", 60.0),
    )

    cam_data = data.get("camera", {})
    res = cam_data.get("target_resolution", [1920, 1080])
    camera = CameraConfig(
        device_index=cam_data.get("device_index", 0),
        target_resolution=(res[0], res[1]) if len(res) == 2 else (1920, 1080),
        target_fps=cam_data.get("target_fps", 30.0),
        snapshot_dir=cam_data.get("snapshot_dir", "./snapshots"),
    )

    net_data = data.get("network", {})
    network = NetworkConfig(
        test_host=net_data.get("test_host", "8.8.8.8"),
        ping_count=net_data.get("ping_count", 4),
        ping_timeout_ms=net_data.get("ping_timeout_ms", 2000),
        ntrip_host=net_data.get("ntrip_host"),
        ntrip_port=net_data.get("ntrip_port", 2101),
    )

    return SystemConfig(
        flight_ctrl=fc,
        rtk_direct=rtk,
        camera=camera,
        network=network,
        log_dir=data.get("log_dir", "./logs"),
        report_file=data.get("report_file"),
    )


def main():
    parser = argparse.ArgumentParser(
        description="水产智能养殖船 - 硬件调试套件",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "components", nargs="+",
        choices=["all", "flight_ctrl", "rtk", "camera", "network", "list"],
        help="要调试的组件 (多个可并列, 例如: flight_ctrl camera)",
    )
    parser.add_argument("--config", default=None, help="JSON配置文件路径")
    parser.add_argument("--log", default=None, help="将报告写入日志文件")
    parser.add_argument("--no-color", action="store_true", help="禁用ANSI彩色输出")
    parser.add_argument("--json", action="store_true", help="以JSON格式输出报告")
    parser.add_argument("--sys", action="store_true", help="额外检查系统资源(CPU温度/磁盘/内存)")
    args = parser.parse_args()

    # 'list' command
    if "list" in args.components:
        print("可检查的组件:")
        print("  all          - 运行全部硬件检查")
        print("  flight_ctrl  - 飞控诊断 (MAVLink心跳/GPS/RTK/姿态/电池)")
        print("  rtk          - RTK模块直接测试 (UART1 NMEA读取, 需接线)")
        print("  camera       - 水下摄像头 (采集/帧率/低光/截图)")
        print("  network      - 4G路由器网络连通性 (接口/Ping/DNS/NTRIP)")
        print("\n选项:")
        print("  --config FILE.json  从JSON文件加载端口/阈值配置")
        print("  --log FILE.log      将报告追加写入日志文件")
        print("  --no-color          禁用彩色输出")
        print("  --json              输出JSON格式(便于脚本处理)")
        print("  --sys               额外检查系统资源(CPU温度/磁盘/内存)")
        return

    # Load config
    if args.config:
        try:
            config = load_config_json(args.config)
        except Exception as exc:
            print(f"加载配置文件失败: {exc}")
            sys.exit(2)
    else:
        config = SystemConfig()

    # Override log file from CLI
    if args.log:
        config.report_file = args.log

    # Determine components
    if "all" in args.components:
        components = None
    else:
        components = args.components

    # Run checks
    checker = SystemHealthChecker(config)
    if components:
        report = checker.run_checks_for(components)
    else:
        report = checker.run_all_checks()

    # Optional system resource check
    if args.sys:
        report.results.append(checker.check_system_resources())
        # Recalculate summary
        summary = {st.value: 0 for st in TrafficLight}
        for r in report.results:
            summary[r.status.value] += 1
        report.summary = summary
        for st in [TrafficLight.FAIL, TrafficLight.WARN, TrafficLight.OK, TrafficLight.SKIP]:
            if summary.get(st.value, 0) > 0:
                report.overall_status = st
                break

    # Output
    if getattr(args, "json"):
        print(checker.generate_json_report(report))
    else:
        colored = not args.no_color
        print(checker.generate_console_report(report, colored=colored))

    # Write log
    if config.report_file:
        checker.generate_log_report(report, config.report_file)
        print(f"  日志已写入: {config.report_file}")

    # Exit code
    exit_map = {
        TrafficLight.OK: 0,
        TrafficLight.WARN: 1,
        TrafficLight.FAIL: 2,
        TrafficLight.SKIP: 0,
    }
    sys.exit(exit_map.get(report.overall_status, 0))


if __name__ == "__main__":
    main()
