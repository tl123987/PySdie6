import sys
import cv2
import time
import threading
import math
from datetime import datetime
import numpy as np
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QVBoxLayout,
    QSpinBox, QFileDialog, QHBoxLayout, QFormLayout, QLineEdit,
    QSizePolicy, QMenuBar
)
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtCore import QTimer, Qt


class CameraRecorder(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("摄像头录像 - 时间切片 (分钟)")
        self.resize(800, 680)

        # 摄像头画面显示（可随窗口拉伸）
        self.label = QLabel("摄像头画面")
        self.label.setMinimumSize(320, 240)
        self.label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.label.setStyleSheet("background-color: black;")

        # 移除隐藏的按钮控件，直接使用菜单功能

        # 切片时长（分钟）
        self.slice_spin = QSpinBox()
        self.slice_spin.setRange(1, 120)  # 1 ~ 120 分钟
        self.slice_spin.setValue(1)

        # 摄像头选择（支持多个，逗号分隔设备号）
        self.device_ids_input = QLineEdit()
        self.device_ids_input.setPlaceholderText("输入设备编号，逗号分隔，例如: 0,1,2")
        self.device_ids_input.setText("0")

        self.save_dir = "./"

        # 状态显示
        self.status_label = QLabel("状态: 未录制")
        self.status_label.setStyleSheet("padding: 5px; background-color: #f0f0f0; border: 1px solid #ccc;")

        # 布局
        form_layout = QFormLayout()
        form_layout.addRow("切片时长 (分钟):", self.slice_spin)
        form_layout.addRow("摄像头设备编号:", self.device_ids_input)

        # 添加说明文本
        info_label = QLabel("提示：设备编号用逗号分隔，如：0,1,2")
        info_label.setStyleSheet("color: gray; font-size: 10px;")
        form_layout.addRow("", info_label)

        # 菜单栏
        self.menuBar = QMenuBar()
        file_menu = self.menuBar.addMenu("文件")
        file_menu.addAction("选择保存目录", self.select_dir)
        file_menu.addAction("退出", self.close)

        preview_menu = self.menuBar.addMenu("预览")
        self.preview_action = preview_menu.addAction(
            "开始预览", self.toggle_preview)

        record_menu = self.menuBar.addMenu("录制")
        self.record_action = record_menu.addAction(
            "开始录制", self.start_recording)
        self.stop_action = record_menu.addAction("停止录制", self.stop_recording)
        self.stop_action.setEnabled(False)

        layout = QVBoxLayout()
        layout.setMenuBar(self.menuBar)
        layout.addWidget(self.label)
        layout.addLayout(form_layout)
        layout.addWidget(self.status_label)
        self.setLayout(layout)

        # 定时器
        self.timer = QTimer()
        self.timer.timeout.connect(self.update_frame)

        # 摄像头线程和缓存
        self.caps_threads = []          # 摄像头线程列表
        self.frames = {}                # idx -> (frame, timestamp)
        self.frames_lock = threading.Lock()
        self.stop_events = []

        self.recording = False
        self.previewing = False
        self.video_writer = None
        self.slice_start_time = None
        self.current_filename = ""
        self.output_size = (640, 480)   # 合成后的视频尺寸 (w, h)

    def toggle_preview(self):
        if not self.previewing:
            self.start_preview()
        else:
            self.stop_preview()

    def start_preview(self):
        """启动仅预览（不录制）的摄像头采集与画面更新。"""
        # 解析设备列表
        text = self.device_ids_input.text().strip()
        if not text:
            self.status_label.setText("错误: 请填写设备编号")
            return

        try:
            device_ids = [int(x.strip())
                          for x in text.split(",") if x.strip() != ""]
        except ValueError:
            self.status_label.setText("错误: 设备编号格式不正确")
            return

        # 先尝试打开每个设备，记录打开失败的设备号
        successful_ids = []
        failed_ids = []
        for dev in device_ids:
            cap = cv2.VideoCapture(dev)
            time.sleep(0.15)
            if not cap.isOpened():
                failed_ids.append(dev)
            else:
                successful_ids.append(dev)
                try:
                    cap.release()
                except Exception:
                    pass

        if len(successful_ids) == 0:
            self.status_label.setText(f"错误: 所有设备打开失败: {failed_ids}")
            return

        # 启动采集线程
        self.start_capture_threads(successful_ids)

        if failed_ids:
            self.status_label.setText(
                f"部分设备打开失败: {failed_ids}，已启动: {successful_ids}\n提示：可以直接点击录制开始录像")
        else:
            self.status_label.setText(
                f"预览中: {successful_ids}\n提示：可以直接点击录制开始录像")

        # UI 状态
        self.device_ids_input.setEnabled(False)
        # 预览状态下保持录制按钮可用，允许直接切换到录制
        self.record_action.setEnabled(True)
        self.preview_action.setText("停止预览")
        self.previewing = True

    def stop_preview(self):
        self.stop_capture_threads()
        self.previewing = False
        self.device_ids_input.setEnabled(True)
        self.record_action.setEnabled(True)
        self.preview_action.setText("开始预览")
        self.status_label.setText("状态: 未录制/未预览")

    def select_dir(self):
        path = QFileDialog.getExistingDirectory(self, "选择保存目录")
        if path:
            self.save_dir = path

    def start_recording(self):
        # 如果正在预览，先停止预览并复用设备（更稳妥的做法是重启采集线程以保证录制时的线程索引与文件一致）
        if getattr(self, 'previewing', False):
            self.stop_preview()
            # 给一点时间让预览完全停止
            time.sleep(0.1)

        # 解析设备列表
        text = self.device_ids_input.text().strip()
        if not text:
            self.status_label.setText("错误: 请填写设备编号")
            return

        try:
            device_ids = [int(x.strip())
                          for x in text.split(",") if x.strip() != ""]
        except ValueError:
            self.status_label.setText("错误: 设备编号格式不正确")
            return

        # 先尝试打开每个设备，记录打开失败的设备号
        successful_ids = []
        failed_ids = []
        for dev in device_ids:
            cap = cv2.VideoCapture(dev)
            # 给摄像头驱动一点时间
            time.sleep(0.15)
            if not cap.isOpened():
                failed_ids.append(dev)
            else:
                successful_ids.append(dev)
                try:
                    cap.release()
                except Exception:
                    pass

        if len(successful_ids) == 0:
            self.status_label.setText(f"错误: 所有设备打开失败: {failed_ids}")
            return

        # 启动采集线程
        self.start_capture_threads(successful_ids)

        # 在状态栏提示哪些设备打开失败（如果有）
        if failed_ids:
            self.status_label.setText(
                f"部分设备打开失败: {failed_ids}，已启动: {successful_ids}")

        if len(device_ids) == 0:
            self.status_label.setText("错误: 未检测到设备列表")
            return

        self.recording = True
        # 禁用设备选择，防止录制过程中修改
        self.device_ids_input.setEnabled(False)
        self.record_action.setEnabled(False)
        self.stop_action.setEnabled(True)
        self.preview_action.setEnabled(False)
        self.slice_start_time = time.time()

        self.timer.start(30)  # 每 30ms 更新画面

    def stop_recording(self):
        # 停止采集线程
        self.stop_capture_threads()

        self.recording = False
        # 恢复设备选择
        self.device_ids_input.setEnabled(True)
        self.record_action.setEnabled(True)
        self.stop_action.setEnabled(False)
        self.preview_action.setEnabled(True)
        self.timer.stop()
        if self.video_writer:
            self.video_writer.release()
            self.video_writer = None
        self.status_label.setText("状态: 未录制")

    def start_capture_threads(self, successful_ids):
        """根据成功的设备编号启动 CameraWorker 线程并开始定时更新画面。"""
        self.stop_events = []
        self.caps_threads = []
        self.frames = {}

        for idx, dev in enumerate(successful_ids):
            stop_ev = threading.Event()
            worker = CameraWorker(
                dev, self.frames, self.frames_lock, idx, stop_ev)
            worker.start()
            self.caps_threads.append(worker)
            self.stop_events.append(stop_ev)

        # 启动画面更新定时器
        self.timer.start(30)

    def stop_capture_threads(self):
        for ev in getattr(self, 'stop_events', []):
            ev.set()
        for t in getattr(self, 'caps_threads', []):
            t.join(timeout=1.0)
        # 清空线程与事件
        self.stop_events = []
        self.caps_threads = []
        # 停止画面更新，如果没有在录制中
        if not getattr(self, 'recording', False):
            self.timer.stop()

    def update_frame(self):
        # 从各线程读取最近画面并合成网格
        with self.frames_lock:
            frames_copy = dict(self.frames)

        num = max(1, len(frames_copy))
        # 如果没有任何有效帧，尝试使用空黑屏（根据启动时设备数量推断）
        # 以用户输入的设备数为准
        try:
            device_count = len(
                [x for x in self.device_ids_input.text().split(',') if x.strip() != ''])
        except Exception:
            device_count = num

        n = max(device_count, num)
        cols = math.ceil(math.sqrt(n))
        rows = math.ceil(n / cols)

        out_w, out_h = self.output_size
        tile_w = out_w // cols
        tile_h = out_h // rows

        # 创建黑色画布
        composed = np.zeros((out_h, out_w, 3), dtype=np.uint8)

        for i in range(n):
            # 计算放置位置
            r = i // cols
            c = i % cols
            x0 = c * tile_w
            y0 = r * tile_h
            # 取帧
            if i in frames_copy and (time.time() - frames_copy[i][1]) < 1.0:
                src = frames_copy[i][0]
                try:
                    resized = cv2.resize(src, (tile_w, tile_h))
                except Exception:
                    resized = cv2.resize(
                        src, (tile_w, tile_h), interpolation=cv2.INTER_AREA)
            else:
                # 黑屏填充
                resized = np.zeros((tile_h, tile_w, 3), dtype=np.uint8)
                cv2.putText(resized, 'No Signal', (10, tile_h//2),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)

            composed[y0:y0+tile_h, x0:x0+tile_w] = resized

        # 显示到界面 (Qt expects RGB)
        rgb = cv2.cvtColor(composed, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        qimg = QImage(rgb.data, w, h, ch * w, QImage.Format_RGB888)
        pix = QPixmap.fromImage(qimg)
        # 将用于显示的 pixmap 缩放到 label 的当前尺寸以实现拉伸效果
        lbl_w = max(1, self.label.width())
        lbl_h = max(1, self.label.height())
        scaled = pix.scaled(
            lbl_w, lbl_h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.label.setPixmap(scaled)
        if self.recording:
            elapsed = time.time() - self.slice_start_time
            slice_duration = self.slice_spin.value() * 60  # 分钟 -> 秒

            # 判断是否需要开启新文件
            if self.video_writer is None or elapsed >= slice_duration:
                # 关闭旧文件
                if self.video_writer:
                    self.video_writer.release()

                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                self.current_filename = f"{self.save_dir}/video_{timestamp}.mp4"
                fourcc = cv2.VideoWriter_fourcc(*"mp4v")  # 保存 MP4
                fps = 30
                self.video_writer = cv2.VideoWriter(
                    self.current_filename, fourcc, fps, (out_w, out_h))
                self.slice_start_time = time.time()
                print(f"开始新片段: {self.current_filename}")

            # 写入帧（VideoWriter 接受 BGR）
            self.video_writer.write(composed)

            # 更新状态显示
            remaining = max(0, slice_duration - int(elapsed))
            remaining_min = remaining // 60
            remaining_sec = remaining % 60
            self.status_label.setText(
                f"录制中: {self.current_filename}\n剩余切片时间: {remaining_min}分{remaining_sec}秒"
            )

    def closeEvent(self, event):
        self.stop_recording()
        event.accept()


class CameraWorker(threading.Thread):
    """后台线程：持续读取指定设备的帧，最新帧保存在共享字典中。"""

    def __init__(self, device_id, frames_dict, lock, idx, stop_event):
        super().__init__(daemon=True)
        self.device_id = device_id
        self.frames = frames_dict
        self.lock = lock
        self.idx = idx
        self.stop_event = stop_event
        self.cap = None

    def run(self):
        try:
            self.cap = cv2.VideoCapture(self.device_id)
            if not self.cap.isOpened():
                # 无法打开，直接返回（主线程会看到没有帧并显示黑屏）
                return

            while not self.stop_event.is_set():
                ret, frame = self.cap.read()
                if not ret:
                    # 读取失败，短暂停
                    time.sleep(0.05)
                    continue

                with self.lock:
                    self.frames[self.idx] = (frame, time.time())

        finally:
            if self.cap:
                try:
                    self.cap.release()
                except Exception:
                    pass


if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = CameraRecorder()
    win.show()
    sys.exit(app.exec())
