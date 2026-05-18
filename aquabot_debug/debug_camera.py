import os
import time
from typing import List, Optional

import numpy as np

from config import CameraConfig
from utils.result_types import CheckResult, TrafficLight


class CameraDebugger:
    """Underwater USB camera diagnostics using OpenCV."""

    def __init__(self, config: CameraConfig):
        self.config = config
        self.cap = None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _result(self, check_name: str, status: TrafficLight, message: str, **details) -> CheckResult:
        return CheckResult(
            component="camera",
            check_name=check_name,
            status=status,
            message=message,
            details=details,
        )

    # ------------------------------------------------------------------
    # Open camera
    # ------------------------------------------------------------------

    def open_camera(self) -> CheckResult:
        t0 = time.monotonic()
        device = self.config.device_index
        last_error = ""

        for attempt in range(self.config.open_retries):
            try:
                import cv2

                self.cap = cv2.VideoCapture(device, cv2.CAP_V4L2)
                if self.cap.isOpened():
                    width = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                    height = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                    fps = self.cap.get(cv2.CAP_PROP_FPS)
                    backend = self.cap.get(cv2.CAP_PROP_BACKEND)

                    backend_names = {200: "V4L2", 1400: "GSTREAMER", 1900: "MSMF", 2000: "DSHOW"}
                    backend_name = backend_names.get(int(backend), f"backend_{int(backend)}")

                    return self._result(
                        "open_camera",
                        TrafficLight.OK,
                        f"摄像头 /dev/video{device} 已打开 ({width}x{height}, {fps:.1f}fps, {backend_name})",
                        device=f"/dev/video{device}",
                        width=width,
                        height=height,
                        claimed_fps=fps,
                        backend=backend_name,
                        attempt=attempt + 1,
                        response_time_ms=(time.monotonic() - t0) * 1000,
                    )
            except Exception as exc:
                last_error = str(exc)

            if attempt < self.config.open_retries - 1:
                time.sleep(1.0)

        # List available video devices for diagnostics
        available = self._list_video_devices()
        hint = f"可用视频设备: {available}" if available else "未找到任何 /dev/video* 设备"
        return self._result(
            "open_camera",
            TrafficLight.FAIL,
            f"无法打开 /dev/video{device}: {last_error}。{hint}。检查USB连接和水下摄像头供电",
            device=f"/dev/video{device}",
            available_devices=available,
            attempts=self.config.open_retries,
            exception=last_error,
            response_time_ms=(time.monotonic() - t0) * 1000,
        )

    @staticmethod
    def _list_video_devices() -> List[str]:
        import glob
        return sorted(glob.glob("/dev/video*"))

    # ------------------------------------------------------------------
    # Capture frames
    # ------------------------------------------------------------------

    def capture_frame(self, num_frames: int = 10) -> CheckResult:
        if self.cap is None:
            return self._result("capture_frame", TrafficLight.FAIL, "摄像头未打开，跳过采集")

        t0 = time.monotonic()
        captured = 0
        blank_count = 0
        mean_brightness = 0.0

        for _ in range(num_frames):
            ret, frame = self.cap.read()
            if not ret:
                continue
            captured += 1
            gray = np.mean(frame) if frame.size > 0 else 0
            mean_brightness += gray
            if gray < self.config.blank_frame_threshold:
                blank_count += 1

        if captured == 0:
            return self._result(
                "capture_frame",
                TrafficLight.FAIL,
                f"无法采集帧({num_frames}次尝试全部失败)。检查USB线缆是否松动或过长(当前10m)导致信号衰减",
                total_attempts=num_frames,
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

        mean_brightness /= max(captured, 1)
        success_rate = captured / num_frames * 100

        status = TrafficLight.OK
        notes = []
        if blank_count > 0:
            if blank_count == captured:
                status = TrafficLight.FAIL
                notes.append(f"全部{blank_count}帧为黑屏——检查镜头盖是否已取下，或LED补光灯是否故障")
            else:
                status = TrafficLight.WARN
                notes.append(f"{blank_count}帧黑屏")

        if success_rate < 80:
            status = max(status, TrafficLight.WARN)
            notes.append(f"丢帧率{100 - success_rate:.0f}%——可能USB线缆过长导致信号衰减")

        msg = ", ".join(notes) if notes else f"采集正常({captured}/{num_frames}帧, 平均亮度{mean_brightness:.1f})"

        return self._result(
            "capture_frame",
            status,
            msg,
            captured=captured,
            total_attempts=num_frames,
            success_rate_pct=round(success_rate, 1),
            blank_frames=blank_count,
            mean_brightness=round(mean_brightness, 1),
            response_time_ms=(time.monotonic() - t0) * 1000,
        )

    # ------------------------------------------------------------------
    # Test resolution
    # ------------------------------------------------------------------

    def test_resolution(self, width: int = 1920, height: int = 1080) -> CheckResult:
        if self.cap is None:
            return self._result("test_resolution", TrafficLight.FAIL, "摄像头未打开")

        t0 = time.monotonic()
        try:
            import cv2
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
            actual_w = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            actual_h = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

            w_ok = abs(actual_w - width) / max(width, 1) < 0.05
            h_ok = abs(actual_h - height) / max(height, 1) < 0.05
            ok = w_ok and h_ok

            status = TrafficLight.OK if ok else TrafficLight.WARN
            msg = f"分辨率 {actual_w}x{actual_h}" if ok else f"期望{width}x{height}, 实际{actual_w}x{actual_h}(摄像头不支持目标分辨率)"

            return self._result(
                "test_resolution", status, msg,
                requested=f"{width}x{height}",
                actual=f"{actual_w}x{actual_h}",
                response_time_ms=(time.monotonic() - t0) * 1000,
            )
        except Exception as exc:
            return self._result(
                "test_resolution",
                TrafficLight.FAIL,
                f"设置分辨率失败: {exc}",
                exception=str(exc),
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

    # ------------------------------------------------------------------
    # Test framerate
    # ------------------------------------------------------------------

    def test_framerate(self, duration_seconds: float = 5.0) -> CheckResult:
        if self.cap is None:
            return self._result("test_framerate", TrafficLight.FAIL, "摄像头未打开")

        t0 = time.monotonic()
        deadline = t0 + duration_seconds
        frame_count = 0

        while time.monotonic() < deadline:
            ret, _ = self.cap.read()
            if ret:
                frame_count += 1

        elapsed = time.monotonic() - t0
        actual_fps = frame_count / elapsed if elapsed > 0 else 0

        if actual_fps < 1.0:
            status = TrafficLight.FAIL
            msg = f"帧率极低({actual_fps:.1f}fps)——USB带宽可能不足或摄像头故障"
        elif actual_fps < self.config.fps_warn_threshold:
            status = TrafficLight.WARN
            msg = f"帧率偏低({actual_fps:.1f}fps, 目标{self.config.target_fps}fps)——检查USB线缆或降低分辨率"
        elif actual_fps < self.config.target_fps:
            status = TrafficLight.OK
            msg = f"帧率{actual_fps:.1f}fps(接近目标{self.config.target_fps}fps)"
        else:
            status = TrafficLight.OK
            msg = f"帧率正常({actual_fps:.1f}fps)"

        return self._result(
            "test_framerate", status, msg,
            actual_fps=round(actual_fps, 1),
            target_fps=self.config.target_fps,
            duration_s=round(elapsed, 1),
            frames_captured=frame_count,
            response_time_ms=(time.monotonic() - t0) * 1000,
        )

    # ------------------------------------------------------------------
    # Low-light / LED fill light check
    # ------------------------------------------------------------------

    def check_low_light_behavior(self) -> CheckResult:
        if self.cap is None:
            return self._result("low_light", TrafficLight.FAIL, "摄像头未打开")

        t0 = time.monotonic()
        readings = []
        for _ in range(5):
            ret, frame = self.cap.read()
            if ret:
                readings.append(np.mean(frame))
            time.sleep(0.1)

        if not readings:
            return self._result(
                "low_light",
                TrafficLight.WARN,
                "无法评估低光性能——采集失败",
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

        avg_brightness = np.mean(readings)
        brightness_std = np.std(readings) if len(readings) > 1 else 0

        if avg_brightness < self.config.blank_frame_threshold:
            return self._result(
                "low_light",
                TrafficLight.FAIL,
                f"画面极暗({avg_brightness:.1f})——LED补光灯可能未工作或摄像头处于完全黑暗环境。检查补光灯供电",
                avg_brightness=round(avg_brightness, 1),
                brightness_std=round(brightness_std, 1),
                response_time_ms=(time.monotonic() - t0) * 1000,
            )
        elif avg_brightness < self.config.low_light_brightness_threshold:
            return self._result(
                "low_light",
                TrafficLight.WARN,
                f"环境较暗({avg_brightness:.1f}<{self.config.low_light_brightness_threshold})——补光灯可能启动中或环境照度不足",
                avg_brightness=round(avg_brightness, 1),
                threshold=self.config.low_light_brightness_threshold,
                response_time_ms=(time.monotonic() - t0) * 1000,
            )
        else:
            return self._result(
                "low_light",
                TrafficLight.OK,
                f"画面亮度正常({avg_brightness:.1f})",
                avg_brightness=round(avg_brightness, 1),
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

    # ------------------------------------------------------------------
    # Save snapshot
    # ------------------------------------------------------------------

    def save_snapshot(self, filepath: Optional[str] = None) -> CheckResult:
        if self.cap is None:
            return self._result("save_snapshot", TrafficLight.FAIL, "摄像头未打开")

        t0 = time.monotonic()
        try:
            import cv2
            from datetime import datetime

            ret, frame = self.cap.read()
            if not ret:
                return self._result(
                    "save_snapshot",
                    TrafficLight.FAIL,
                    "无法抓取快照",
                    response_time_ms=(time.monotonic() - t0) * 1000,
                )

            if filepath is None:
                os.makedirs(self.config.snapshot_dir, exist_ok=True)
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                filepath = os.path.join(self.config.snapshot_dir, f"snapshot_{ts}.jpg")

            cv2.imwrite(filepath, frame)
            size_kb = os.path.getsize(filepath) / 1024

            return self._result(
                "save_snapshot",
                TrafficLight.OK,
                f"截图已保存: {filepath} ({size_kb:.1f}KB)",
                filepath=filepath,
                size_kb=round(size_kb, 1),
                response_time_ms=(time.monotonic() - t0) * 1000,
            )
        except Exception as exc:
            return self._result(
                "save_snapshot",
                TrafficLight.FAIL,
                f"保存截图失败: {exc}",
                exception=str(exc),
                response_time_ms=(time.monotonic() - t0) * 1000,
            )

    # ------------------------------------------------------------------
    # Run all + cleanup
    # ------------------------------------------------------------------

    def run_all_checks(self) -> List[CheckResult]:
        results: List[CheckResult] = []

        open_result = self.open_camera()
        results.append(open_result)
        if open_result.status == TrafficLight.FAIL:
            return results

        checks = [
            self.capture_frame,
            lambda: self.test_resolution(*self.config.target_resolution),
            self.test_framerate,
            self.check_low_light_behavior,
            self.save_snapshot,
        ]
        for check_fn in checks:
            try:
                results.append(check_fn())
            except Exception as exc:
                results.append(
                    self._result(
                        check_fn.__name__,
                        TrafficLight.FAIL,
                        f"检查异常: {exc}",
                        exception=str(exc),
                    )
                )

        self.release()
        return results

    def release(self) -> None:
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None
            try:
                import cv2
                cv2.destroyAllWindows()
            except Exception:
                pass


# Standalone entry point
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Underwater Camera Diagnostic")
    parser.add_argument("--device", type=int, default=0, help="Camera device index")
    parser.add_argument("--resolution", type=str, default="1920x1080", help="Target resolution WxH")
    args = parser.parse_args()

    w, h = (int(x) for x in args.resolution.split("x"))
    cfg = CameraConfig(device_index=args.device, target_resolution=(w, h))

    debugger = CameraDebugger(cfg)
    for r in debugger.run_all_checks():
        print(f"[{r.status.value}] {r.check_name}: {r.message}")
