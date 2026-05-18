from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class SerialPortConfig:
    port: str = "/dev/ttyUSB0"
    baudrate: int = 115200
    timeout: float = 2.0
    parity: str = "N"
    stopbits: int = 1
    bytesize: int = 8


@dataclass
class FlightControllerConfig:
    connection: SerialPortConfig = field(default_factory=SerialPortConfig)
    mavlink_system_id: int = 255
    mavlink_component_id: int = 0
    heartbeat_timeout: float = 5.0
    min_satellites_warn: int = 8
    min_satellites_fail: int = 4
    min_battery_voltage: float = 10.5
    rtk_fix_type_expected: int = 6


@dataclass
class RTKDirectConfig:
    enabled: bool = False
    connection: SerialPortConfig = field(default_factory=lambda: SerialPortConfig(port="/dev/ttyAMA0", baudrate=115200))
    nmea_timeout: float = 5.0
    fix_wait_timeout: float = 60.0


@dataclass
class CameraConfig:
    device_index: int = 0
    target_resolution: Tuple[int, int] = (1920, 1080)
    target_fps: float = 30.0
    fps_warn_threshold: float = 15.0
    snapshot_dir: str = "./snapshots"
    low_light_brightness_threshold: int = 50
    blank_frame_threshold: int = 5
    open_retries: int = 3


@dataclass
class NetworkConfig:
    test_host: str = "8.8.8.8"
    ping_count: int = 4
    ping_timeout_ms: int = 2000
    latency_warn_ms: float = 100.0
    latency_fail_ms: float = 500.0
    ntrip_host: Optional[str] = None
    ntrip_port: int = 2101


@dataclass
class SystemConfig:
    flight_ctrl: FlightControllerConfig = field(default_factory=FlightControllerConfig)
    rtk_direct: RTKDirectConfig = field(default_factory=RTKDirectConfig)
    camera: CameraConfig = field(default_factory=CameraConfig)
    network: NetworkConfig = field(default_factory=NetworkConfig)
    log_dir: str = "./logs"
    report_file: Optional[str] = None
