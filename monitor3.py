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
    QSizePolicy, QMenuBar, QProgressBar
)
from PySide6.QtGui import QImage, QPixmap, QKeySequence, QAction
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

        self.save_dir = "."  # 当前目录

        # 状态显示
        self.status_label = QLabel("状态: 未录制")
        self.status_label.setStyleSheet(
            "padding: 5px; background-color: #f0f0f0; border: 1px solid #ccc;")

        # 录制进度条
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_bar.setStyleSheet(
            "QProgressBar { border: 1px solid #ccc; border-radius: 3px; text-align: center; }")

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
        self.preview_action.setShortcut(QKeySequence("Ctrl+P"))

        record_menu = self.menuBar.addMenu("录制")
        self.record_action = record_menu.addAction(
            "开始录制", self.start_recording)
        self.record_action.setShortcut(QKeySequence("Ctrl+R"))
        self.stop_action = record_menu.addAction("停止录制", self.stop_recording)
        self.stop_action.setShortcut(QKeySequence("Ctrl+S"))
        self.stop_action.setEnabled(False)

        # 设置菜单（已移除质量设置）

        # 工具菜单
        tools_menu = self.menuBar.addMenu("工具")
        tools_menu.addAction("打开保存目录", self.open_save_directory)
        tools_menu.addAction("删除录制文件", self.delete_recorded_files)

        layout = QVBoxLayout()
        layout.setMenuBar(self.menuBar)
        layout.addWidget(self.label)
        layout.addLayout(form_layout)
        layout.addWidget(self.progress_bar)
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

        # 录制设置（固定配置）
        self.recording_fps = 30
        self.recording_quality = "mp4v"  # 编码格式
        self.recording_resolution = (640, 480)

        # 自动检测可用摄像头
        self.detect_available_cameras()

    def update_status_display(self):
        """更新状态显示"""
        if not self.recording and not self.previewing:
            self.status_label.setText(f"状态: 未录制 | 保存目录: {self.save_dir}")

    def detect_available_cameras(self):
        """检测可用的摄像头设备"""
        available_cameras = []

        for i in range(5):  # 检测前5个设备
            cap = cv2.VideoCapture(i)
            if cap.isOpened():
                ret, frame = cap.read()
                if ret and frame is not None:
                    available_cameras.append(i)
                cap.release()
            else:
                cap.release()

        if available_cameras:
            # 更新设备输入框
            self.device_ids_input.setText(
                ",".join(map(str, available_cameras)))
        else:
            self.status_label.setText("状态: 未录制 | 警告: 未检测到摄像头")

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
            try:
                cap = cv2.VideoCapture(dev)
                time.sleep(0.1)
                if not cap.isOpened():
                    failed_ids.append(dev)
                else:
                    # 尝试读取一帧
                    ret, frame = cap.read()
                    if ret and frame is not None:
                        successful_ids.append(dev)
                    else:
                        failed_ids.append(f"{dev}(无帧)")
                    try:
                        cap.release()
                    except Exception:
                        pass
            except Exception as e:
                failed_ids.append(f"{dev}(错误:{str(e)})")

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
        self.update_status_display()  # 更新状态显示

    def select_dir(self):
        path = QFileDialog.getExistingDirectory(self, "选择保存目录")
        if path:
            self.save_dir = path
            self.update_status_display()

    def open_save_directory(self):
        """打开保存目录"""
        import os
        import subprocess
        import platform

        if os.path.exists(self.save_dir):
            try:
                if platform.system() == "Windows":
                    os.startfile(self.save_dir)
                elif platform.system() == "Darwin":  # macOS
                    subprocess.run(["open", self.save_dir])
                else:  # Linux
                    subprocess.run(["xdg-open", self.save_dir])
                self.status_label.setText(f"已打开目录: {self.save_dir}")
            except Exception as e:
                self.status_label.setText(f"无法打开目录: {str(e)}")
        else:
            self.status_label.setText("保存目录不存在")

    def delete_recorded_files(self):
        """删除录制文件"""
        from PySide6.QtWidgets import QMessageBox, QInputDialog
        import os
        import glob

        # 询问保留天数
        days, ok = QInputDialog.getInt(self, "删除录制文件", "保留最近几天的文件？", 5, 1, 365)
        if not ok:
            return

        try:
            # 查找所有视频文件
            pattern = os.path.join(self.save_dir, "video_*.mp4")
            files = glob.glob(pattern)

            if not files:
                QMessageBox.information(self, "删除完成", "没有找到需要删除的文件")
                return

            # 计算截止时间
            from datetime import datetime, timedelta
            cutoff_date = datetime.now() - timedelta(days=days)

            deleted_count = 0
            total_size = 0
            kept_count = 0

            for file_path in files:
                filename = os.path.basename(file_path)

                # 从文件名中提取时间戳 (video_YYYYMMDD_HHMMSS.mp4)
                import re
                match = re.match(r'video_(\d{8})_(\d{6})\.mp4', filename)
                if match:
                    date_str = match.group(1)  # YYYYMMDD
                    time_str = match.group(2)  # HHMMSS

                    try:
                        # 解析文件名中的时间
                        file_date = datetime.strptime(
                            f"{date_str}_{time_str}", "%Y%m%d_%H%M%S")

                        # 根据文件名时间判断是否删除
                        if file_date < cutoff_date:
                            file_size = os.path.getsize(file_path)
                            try:
                                os.remove(file_path)
                                deleted_count += 1
                                total_size += file_size
                            except Exception as e:
                                print(f"删除文件失败 {file_path}: {e}")
                        else:
                            kept_count += 1
                    except ValueError:
                        # 如果文件名格式不匹配，使用文件修改时间作为备选
                        if os.path.getmtime(file_path) < cutoff_date.timestamp():
                            file_size = os.path.getsize(file_path)
                            try:
                                os.remove(file_path)
                                deleted_count += 1
                                total_size += file_size
                            except Exception as e:
                                print(f"删除文件失败 {file_path}: {e}")
                        else:
                            kept_count += 1
                else:
                    # 如果文件名不匹配预期格式，使用文件修改时间
                    if os.path.getmtime(file_path) < cutoff_date.timestamp():
                        file_size = os.path.getsize(file_path)
                        try:
                            os.remove(file_path)
                            deleted_count += 1
                            total_size += file_size
                        except Exception as e:
                            print(f"删除文件失败 {file_path}: {e}")
                    else:
                        kept_count += 1

            size_mb = total_size / (1024 * 1024)
            QMessageBox.information(self, "删除完成",
                                    f"已删除 {deleted_count} 个文件\n保留 {kept_count} 个文件\n释放空间: {size_mb:.1f} MB")
            self.status_label.setText(
                f"删除完成: 删除 {deleted_count} 个文件，保留 {kept_count} 个文件，释放 {size_mb:.1f} MB")

        except Exception as e:
            QMessageBox.critical(self, "删除失败", f"删除过程中出错: {str(e)}")
            self.status_label.setText(f"删除失败: {str(e)}")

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

        # 显示进度条
        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(self.slice_spin.value() * 60)  # 总秒数
        self.progress_bar.setValue(0)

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

        # 隐藏进度条
        self.progress_bar.setVisible(False)
        self.update_status_display()  # 更新状态显示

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
        self.timer.start(16)  # 约60fps更新频率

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
            device_count = len([x for x in self.device_ids_input.text().split(',') if x.strip() != ''])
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
            # 取帧（增加过期时间到3秒）
            if i in frames_copy and (time.time() - frames_copy[i][1]) < 3.0:
                src = frames_copy[i][0]
                try:
                    resized = cv2.resize(src, (tile_w, tile_h))
                except Exception:
                    resized = cv2.resize(src, (tile_w, tile_h), interpolation=cv2.INTER_AREA)
            else:
                # 黑屏填充
                resized = np.zeros((tile_h, tile_w, 3), dtype=np.uint8)
                cv2.putText(resized, 'No Signal', (10, tile_h//2),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)

            composed[y0:y0+tile_h, x0:x0+tile_w] = resized

        # 显示到界面 (Qt expects RGB)
        timestamp_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cv2.putText(
            composed, timestamp_text, (10, 35),
            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2, cv2.LINE_AA
        )

        rgb = cv2.cvtColor(composed, cv2.COLOR_BGR2RGB)
        h, w, ch = rgb.shape
        qimg = QImage(rgb.data, w, h, ch * w, QImage.Format_RGB888)
        pix = QPixmap.fromImage(qimg)

        # 直接缩放并显示，提高流畅度
        lbl_w = max(1, self.label.width())
        lbl_h = max(1, self.label.height())
        scaled = pix.scaled(
            lbl_w, lbl_h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)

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
                fourcc = cv2.VideoWriter_fourcc(*self.recording_quality)
                self.video_writer = cv2.VideoWriter(
                    self.current_filename, fourcc, self.recording_fps, (out_w, out_h))
                self.slice_start_time = time.time()
                print(f"开始新片段: {self.current_filename}")


            # 写入帧（VideoWriter 接受 BGR）
            self.video_writer.write(composed)

            # 更新进度条
            progress_value = min(int(elapsed), self.progress_bar.maximum())
            self.progress_bar.setValue(progress_value)

            # 更新状态显示
            remaining = max(0, slice_duration - int(elapsed))
            remaining_min = remaining // 60
            remaining_sec = remaining % 60
            file_size = ""
            try:
                import os
                if os.path.exists(self.current_filename):
                    size_mb = os.path.getsize(
                        self.current_filename) / (1024 * 1024)
                    file_size = f" | 文件大小: {size_mb:.1f}MB"
            except:
                pass

            self.status_label.setText(
                f"录制中: {self.current_filename}\n剩余切片时间: {remaining_min}分{remaining_sec}秒{file_size}"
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

            # 设置摄像头参数
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            self.cap.set(cv2.CAP_PROP_FPS, 30)

            if not self.cap.isOpened():
                return

            consecutive_failures = 0

            while not self.stop_event.is_set():
                ret, frame = self.cap.read()
                if not ret:
                    consecutive_failures += 1

                    # 如果连续失败太多次，尝试重新打开摄像头
                    if consecutive_failures > 100:
                        try:
                            self.cap.release()
                            time.sleep(0.2)
                            self.cap = cv2.VideoCapture(self.device_id)
                            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                            self.cap.set(cv2.CAP_PROP_FPS, 30)
                            if self.cap.isOpened():
                                consecutive_failures = 0
                        except Exception:
                            pass

                    time.sleep(0.005)  # 减少等待时间
                    continue

                consecutive_failures = 0  # 重置失败计数

                with self.lock:
                    self.frames[self.idx] = (frame, time.time())

                # 减少循环间隔，提高帧率
                time.sleep(0.005)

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
