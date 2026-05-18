# AquaBot Debug - 水产智能养殖船硬件调试套件

基于树莓派的智能养殖船硬件诊断工具，用于现场快速验证各子系统是否正常工作。

## 硬件架构

```
┌─────────────────────────────────────────────────────┐
│                    智能养殖船                        │
│                                                     │
│  ┌──────────┐  ┌──────────┐  ┌──────────────────┐  │
│  │ RTK 定位  │  │ 信号转换器 │  │    飞控 (PX4)    │  │
│  │ (GNSS)   │──│ (电平转换) │──│  MAIN/AUX OUT    │  │
│  │ UART1/2  │  │ VH1/OT1   │  │  GPS/RTK/IMU    │  │
│  └──────────┘  └──────────┘  └──────────────────┘  │
│                                                     │
│  ┌──────────┐  ┌──────────┐  ┌──────────────────┐  │
│  │ 4G 路由器  │  │ 树莓派    │  │  水下摄像头        │  │
│  │ NTRIP/   │  │ 调试套件   │  │  15m防水/自动补光  │  │
│  │ 远程监控   │  │           │  │  10m线缆          │  │
│  └──────────┘  └──────────┘  └──────────────────┘  │
│                                                     │
│  ┌──────────┐                                       │
│  │ DC 电源   │                                       │
│  │ 滤波/稳压  │                                       │
│  └──────────┘                                       │
└─────────────────────────────────────────────────────┘
```
##实物图
![Uploading f7a4c2af323bc042918984d86fcfdb64.jpg…]()


## 项目结构

```
aquabot_debug/
├── config.py                  # 硬件配置参数（串口/波特率/阈值）
├── debug_flightctrl.py        # 飞控诊断：MAVLink通信、GPS、RTK、姿态、电池
├── debug_rtk.py               # RTK模块直接测试：UART1 NMEA读取
├── debug_camera.py            # 水下摄像头诊断：采集/帧率/低光/截图
├── debug_network.py           # 4G路由器测试：接口/Ping/DNS/NTRIP
├── debug_system.py            # 系统编排器：聚合检查 + 系统资源
├── run_debug.py               # CLI入口
├── requirements.txt           # Python依赖
└── utils/
    ├── result_types.py        # 统一返回结构
    └── report_formatter.py    # 输出格式化
```

## 依赖要求

- **平台**: Raspberry Pi OS (树莓派)
- **语言**: Python 3.9+
- **硬件**: 飞控(PX4/ArduPilot)、RTK模块、USB摄像头、4G路由器

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
# 树莓派上建议使用 headless 版 OpenCV
pip install opencv-python-headless
```

### 2. 串口权限

```bash
sudo usermod -aG dialout $USER
# 注销后重新登录生效
```

### 3. 运行诊断

```bash
# 查看所有可用组件
python run_debug.py list

# 运行全部硬件检查
python run_debug.py all

# 仅检查飞控和网络
python run_debug.py flight_ctrl network

# JSON输出（供脚本解析）
python run_debug.py all --json

# 保存日志 + 系统资源检查
python run_debug.py all --sys --log field_test.log
```

## 诊断组件

| 组件 | 命令 | 检查内容 |
|------|------|----------|
| 飞控 | `flight_ctrl` | MAVLink心跳、GPS定位、RTK状态、姿态角、PWM输出、电池电压 |
| RTK | `rtk` | NMEA语句读取、定位质量、RTK固定解等待 |
| 摄像头 | `camera` | 画面采集、分辨率、帧率、低光检测、截图保存 |
| 网络 | `network` | 网口状态、Ping连通性、DNS解析、NTRIP端口 |
| 系统 | `--sys` | CPU温度、磁盘空间、内存使用率 |

## 状态判定

| 状态 | 含义 |
|------|------|
| `OK` | 硬件在线，数值正常 |
| `WARN` | 硬件在线但指标偏差（电量<30%、仅2D定位） |
| `FAIL` | 硬件无响应、超时、关键值越界 |
| `SKIP` | 该检查未执行 |

## 退出码

| 退出码 | 含义 |
|--------|------|
| 0 | 全部OK或全部SKIP |
| 1 | 存在WARN（无FAIL） |
| 2 | 存在FAIL |

## JSON配置文件

可通过 `--config` 加载自定义配置：

```json
{
  "flight_ctrl": {
    "connection": { "port": "/dev/ttyUSB0", "baudrate": 115200 },
    "heartbeat_timeout": 5.0,
    "min_satellites_warn": 8,
    "min_satellites_fail": 4
  },
  "camera": {
    "device_index": 0,
    "target_resolution": [1920, 1080]
  },
  "network": {
    "test_host": "8.8.8.8",
    "ping_count": 4
  }
}
```

## 常见故障排查

| 现象 | 可能原因 | 解决 |
|------|----------|------|
| 飞控连接FAIL | 串口权限不足 | `sudo usermod -aG dialout $USER` |
| 飞控无心跳 | 波特率不匹配 | TELEM默认57600，USB默认115200 |
| GPS无定位 | 冷启动中 | 等待3-5分钟 |
| RTK仅DGPS | 信号转换器接线问题 | 检查VCC/GND/VH1/OT1 |
| 摄像头黑屏 | 补光灯/镜头盖 | 检查LED补光灯 |
| 网络无接口 | 路由器未上电 | 检查电源和网线 |

## 详细文档

完整使用手册请参阅 [aquabot_debug/使用手册.md](aquabot_debug/使用手册.md)

硬件接口说明请参阅 [智控文档.md](智控文档.md)
