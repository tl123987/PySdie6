import sys
import cv2
import time
import threading
import math
from datetime import datetime
import numpy as np
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QVBoxLayout,
    QSpinBox, QFileDialog, QHBoxLayout, QFormLayout, QLineEdit
)
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtCore import QTimer


class CameraRecorder(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("摄像头录像 - 时间切片 (分钟)")
        self.resize(800, 680)

        # 摄像头画面显示
        self.label = QLabel("摄像头画面")
        self.label.setFixedSize(640, 480)

        # 控件
        self.start_btn = QPushButton("开始录制")
        self.stop_btn = QPushButton("停止录制")
        self.stop_btn.setEnabled(False)

        # 切片时长（分钟）
        self.slice_spin = QSpinBox()
        self.slice_spin.setRange(1, 120)  # 1 ~ 120 分钟
        self.slice_spin.setValue(1)

        # 摄像头选择（支持多个，逗号分隔设备号）
        self.device_ids_input = QLineEdit()
        self.device_ids_input.setPlaceholderText("输入设备编号，逗号分隔，例如: 0,1,2")
        self.device_ids_input.setText("0")

        self.select_path_btn = QPushButton("选择保存目录")
        self.save_dir = "./"

        # 状态显示
        self.status_label = QLabel("状态: 未录制")

        # 布局
        form_layout = QFormLayout()
        form_layout.addRow("切片时长 (分钟):", self.slice_spin)
        form_layout.addRow("摄像头设备编号:", self.device_ids_input)

        layout = QVBoxLayout()
        layout.addWidget(self.label)
        layout.addLayout(form_layout)
        layout.addWidget(self.select_path_btn)
        layout.addWidget(self.start_btn)
        layout.addWidget(self.stop_btn)
        layout.addWidget(self.status_label)
        self.setLayout(layout)

        # 信号
        self.start_btn.clicked.connect(self.start_recording)
        self.stop_btn.clicked.connect(self.stop_recording)
        self.select_path_btn.clicked.connect(self.select_dir)

        # 定时器
        self.timer = QTimer()
        self.timer.timeout.connect(self.update_frame)

        # 摄像头线程和缓存
        self.caps_threads = []          # 摄像头线程列表
        self.frames = {}                # idx -> (frame, timestamp)
        self.frames_lock = threading.Lock()
        self.stop_events = []

        self.recording = False
        self.video_writer = None
        self.slice_start_time = None
        self.current_filename = ""
        self.output_size = (640, 480)   # 合成后的视频尺寸 (w, h)

    def select_dir(self):
        path = QFileDialog.getExistingDirectory(self, "选择保存目录")
        if path:
            self.save_dir = path

    def start_recording(self):
        # 解析设备列表
        text = self.device_ids_input.text().strip()
        if not text:
            self.status_label.setText("错误: 请填写设备编号")
            return

        try:
            device_ids = [int(x.strip()) for x in text.split(",") if x.strip() != ""]
        except ValueError:
            self.status_label.setText("错误: 设备编号格式不正确")
            return

        # 启动每个摄像头的线程
        self.stop_events = []
        self.caps_threads = []
        self.frames = {}

        for idx, dev in enumerate(device_ids):
            stop_ev = threading.Event()
            worker = CameraWorker( dev, self.frames, self.frames_lock, idx, stop_ev)
            worker.start()
            self.caps_threads.append(worker)
            self.stop_events.append(stop_ev)

        if len(device_ids) == 0:
            self.status_label.setText("错误: 未检测到设备列表")
            return

        self.recording = True
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.slice_start_time = time.time()

        self.timer.start(30)  # 每 30ms 更新画面

    def stop_recording(self):
        # 停止采集线程
        for ev in getattr(self, 'stop_events', []):
            ev.set()
        for t in getattr(self, 'caps_threads', []):
            t.join(timeout=1.0)

        self.recording = False
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.timer.stop()
        if self.video_writer:
            self.video_writer.release()
            self.video_writer = None
        self.status_label.setText("状态: 未录制")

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
        self.label.setPixmap(QPixmap.fromImage(qimg))

        # 录制合成画面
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
