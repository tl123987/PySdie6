import sys
import cv2
import time
from datetime import datetime
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QVBoxLayout,
    QSpinBox, QFileDialog, QHBoxLayout, QFormLayout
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

        # 摄像头选择
        self.device_spin = QSpinBox()
        self.device_spin.setRange(0, 10)  # 默认最多 10 个摄像头
        self.device_spin.setValue(0)

        self.select_path_btn = QPushButton("选择保存目录")
        self.save_dir = "./"

        # 状态显示
        self.status_label = QLabel("状态: 未录制")

        # 布局
        form_layout = QFormLayout()
        form_layout.addRow("切片时长 (分钟):", self.slice_spin)
        form_layout.addRow("摄像头设备编号:", self.device_spin)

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

        # 摄像头
        self.cap = None
        self.recording = False
        self.video_writer = None
        self.slice_start_time = None
        self.current_filename = ""

    def select_dir(self):
        path = QFileDialog.getExistingDirectory(self, "选择保存目录")
        if path:
            self.save_dir = path

    def start_recording(self):
        device_id = self.device_spin.value()
        self.cap = cv2.VideoCapture(device_id)

        if not self.cap.isOpened():
            self.status_label.setText(f"错误: 无法打开摄像头 {device_id}")
            return

        self.recording = True
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.slice_start_time = time.time()

        self.timer.start(30)  # 每 30ms 更新画面

    def stop_recording(self):
        self.recording = False
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.timer.stop()
        if self.video_writer:
            self.video_writer.release()
            self.video_writer = None
        if self.cap:
            self.cap.release()
        self.status_label.setText("状态: 未录制")

    def update_frame(self):
        if not self.cap or not self.cap.isOpened():
            return

        ret, frame = self.cap.read()
        if not ret:
            return

        # 显示到界面
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        qimg = QImage(rgb.data, w, h, ch * w, QImage.Format_RGB888)
        self.label.setPixmap(QPixmap.fromImage(qimg))

        # 如果在录制，写入视频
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
                    self.current_filename, fourcc, fps, (w, h))
                self.slice_start_time = time.time()
                print(f"开始新片段: {self.current_filename}")

            # 写入帧
            self.video_writer.write(frame)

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


if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = CameraRecorder()
    win.show()
    sys.exit(app.exec())
