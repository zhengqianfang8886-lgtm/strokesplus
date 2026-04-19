import sys
import math
import subprocess
import os
import time
import select

try:
    from Xlib.display import Display
    from Xlib import X
    from Xlib.ext import xtest
except ImportError:
    print("❌ 请先安装依赖: pip install python-xlib 或 sudo apt install python3-xlib")
    sys.exit(1)

from pynput.keyboard import Controller as KeyboardController, Key
from PyQt5 import QtWidgets, QtCore, QtGui, QtNetwork

APP_ID = "strokesplus-linux-singleton"

# ===== 模拟键盘控制器 =====
kb = KeyboardController()

# ===== 手势与命令配置 (去除外部文件，直接在此处硬编码) =====
CONFIG = {
    "gestures": {
        "U": "复制",
        "D": "粘贴",
        "UL": "返回",
        "UL-L": "返回",
        "UL-U": "返回",
        "U-UL": "返回",

        # --- 删除手势容错 ---
        "DR": "删除",
        "DR-R": "删除",
        "D-DR-R": "删除",  # 拐角圆滑时的识别结果

        "L": "确认",
        "R": "向右",

        "DL": "截图",
        "DL-D": "截图",

        # --- 全选手势容错 ---
        "U-D": "全选",  # 直上直下

        "U-UR-D": "全选",  # 稍微带点弧度的上回下
        "U-UL-D": "全选",
        "U-UR-DR": "全选",
        "UR-DR": "全选",
        "U-UR-D-DR": "全选",
        "U-UR-DR-D": "全选",
        "U-UR-R-DR": "全选",

        # 顺时针/逆时针圆圈的多种写法容错
        "R-D-L-U": "全选",
        "R-DR-D-DL-L-UL-U": "全选",  # 极其圆滑的圆圈
        "U-R-D-L": "全选",
        "U-UR-R-DR-D-DL-L-UL": "全选",

        # A 字形手势容错
        "UR-DR-L": "全选",
        "UR-R-DR-D-L": "全选"
    },
    "commands": {
        "复制": "copy",
        "粘贴": "paste",
        "删除": "delete",
        "返回": "esc",
        "全选": "select_all",
        "确认": "enter",
        "向右": "echo_right",
        "截图": "print_screen"
    }
}


def execute_action(action_name):
    action = CONFIG.get("commands", {}).get(action_name, action_name)
    action_lower = action.lower()
    try:
        if action_lower == "copy":
            with kb.pressed(Key.ctrl):
                kb.press('c')
                kb.release('c')
        elif action_lower == "paste":
            with kb.pressed(Key.ctrl):
                kb.press('v')
                kb.release('v')
        elif action_lower == "select_all":
            with kb.pressed(Key.ctrl):
                kb.press('a')
                kb.release('a')
        elif action_lower == "delete":
            kb.press(Key.delete)
            kb.release(Key.delete)
        elif action_lower == "enter":
            kb.press(Key.enter)
            kb.release(Key.enter)
        elif action_lower == "print_screen":
            kb.press(Key.print_screen)
            kb.release(Key.print_screen)
        elif action_lower == "esc":
            kb.press(Key.esc)
            kb.release(Key.esc)
        elif action_lower == "echo_right":
            with kb.pressed(Key.ctrl):
                kb.press(Key.space)
                kb.release(Key.space)
        else:
            subprocess.Popen(action, shell=True)
    except Exception as e:
        print(f"执行出错: {e}")


def recognize_strokesplus(points):
    """
    顶级手势识别算法：基于 空间等距重采样 + 低通均值滤波 + 权重状态机防抖
    (增加了针对细微转折的容错率和灵敏度)
    """
    if len(points) < 5:
        return None

    # 计算两点欧氏距离
    def dist(p1, p2):
        return math.hypot(p2[0] - p1[0], p2[1] - p1[1])

    # 1. 基础过滤：降低阈值，对短促手势更友好
    total_length = sum(dist(points[i - 1], points[i]) for i in range(1, len(points)))
    if total_length < 20:
        return None

    # 2. 空间等距重采样：提高采样点密度
    resample_len = max(1.5, total_length / 60.0)
    resampled = [points[0]]
    D = 0.0
    for i in range(1, len(points)):
        d = dist(points[i - 1], points[i])
        if d == 0: continue
        D += d
        while D >= resample_len:
            D -= resample_len
            t = 1.0 - (D / d)
            qx = points[i - 1][0] + t * (points[i][0] - points[i - 1][0])
            qy = points[i - 1][1] + t * (points[i][1] - points[i - 1][1])
            resampled.append((qx, qy))

    if len(resampled) < 3:
        resampled = points

    # 3. 局部低通均值滤波：减小窗口，保留转角细节
    smoothed =[]
    window = 1
    for i in range(len(resampled)):
        start = max(0, i - window)
        end = min(len(resampled), i + window + 1)
        pts = resampled[start:end]
        avg_x = sum(p[0] for p in pts) / len(pts)
        avg_y = sum(p[1] for p in pts) / len(pts)
        smoothed.append((avg_x, avg_y))

    # 4. 八方向矢量量化
    def get_direction(dx, dy):
        angle = math.degrees(math.atan2(dy, dx))
        if -22.5 <= angle < 22.5: return 'R'
        if 22.5 <= angle < 67.5: return 'DR'
        if 67.5 <= angle < 112.5: return 'D'
        if 112.5 <= angle < 157.5: return 'DL'
        if angle >= 157.5 or angle < -157.5: return 'L'
        if -157.5 <= angle < -112.5: return 'UL'
        if -112.5 <= angle < -67.5: return 'U'
        if -67.5 <= angle < -22.5: return 'UR'
        return None

    raw_dirs =[]
    step = 2  # 从 3 降到 2，捕捉更敏感的转折
    for i in range(0, len(smoothed) - step):
        dx = smoothed[i + step][0] - smoothed[i][0]
        dy = smoothed[i + step][1] - smoothed[i][1]
        if math.hypot(dx, dy) > 0.8:  # 降低移动灵敏度
            d = get_direction(dx, dy)
            if d: raw_dirs.append(d)

    if not raw_dirs: return None

    # 5. 权重状态机 与 过渡角消除
    compressed_dirs = []
    current_dir = raw_dirs[0]
    count = 0

    # 降低权重阈值，使得短小的笔划也能被记录
    weight_threshold = max(2, len(raw_dirs) // 30)

    for d in raw_dirs:
        if d == current_dir:
            count += 1
        else:
            if count >= weight_threshold:
                if not compressed_dirs or compressed_dirs[-1] != current_dir:
                    compressed_dirs.append(current_dir)
            current_dir = d
            count = 1

    if count >= weight_threshold:
        if not compressed_dirs or compressed_dirs[-1] != current_dir:
            compressed_dirs.append(current_dir)

    # 6. 终极 A-B-A 模式纠错防抖
    final_dirs =[]
    for d in compressed_dirs:
        if len(final_dirs) >= 2 and final_dirs[-2] == d:
            final_dirs.pop()
        elif not final_dirs or final_dirs[-1] != d:
            final_dirs.append(d)

    result = "-".join(final_dirs) if final_dirs else None

    # 【核心调试代码】在终端打印出你划出的手势，方便你定制
    if result:
        print(f"🖍️ 动作识别: {result}")

    return result


class MouseSignals(QtCore.QObject):
    start = QtCore.pyqtSignal(int, int)
    move = QtCore.pyqtSignal(int, int)
    stop = QtCore.pyqtSignal()


signals = MouseSignals()


# ===== 极速界面主控 & 托盘管理 =====
class GestureOverlay(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            QtCore.Qt.FramelessWindowHint |
            QtCore.Qt.WindowStaysOnTopHint |
            QtCore.Qt.Tool |
            QtCore.Qt.WindowTransparentForInput
        )
        self.setAttribute(QtCore.Qt.WA_TranslucentBackground)

        rect = QtCore.QRect()
        for screen in QtWidgets.QApplication.screens():
            rect = rect.united(screen.geometry())
        self.setGeometry(rect)

        self.buffer = QtGui.QPixmap(self.size())
        self.buffer.fill(QtCore.Qt.transparent)
        self.points =[]
        self.fade_timer = QtCore.QTimer()
        self.fade_timer.timeout.connect(self.process_fade)
        self.current_opacity = 1.0

        signals.start.connect(self.on_start)
        signals.move.connect(self.on_move)
        signals.stop.connect(self.on_stop)

        # 初始化系统托盘
        self.setup_tray()

    def setup_tray(self):
        icon = QtWidgets.qApp.windowIcon()
        if icon.isNull():
            icon = QtGui.QIcon.fromTheme("input-mouse", QtGui.QIcon.fromTheme("cursor-arrow"))

        self.tray = QtWidgets.QSystemTrayIcon(icon, self)
        self.tray.setToolTip("StrokesPlus Linux (鼠标手势)")

        menu = QtWidgets.QMenu()

        title_action = menu.addAction(f"StrokesPlus v1.3")
        title_action.setEnabled(False)
        menu.addSeparator()

        exit_action = menu.addAction("退出程序")
        exit_action.triggered.connect(QtWidgets.qApp.quit)

        self.tray.setContextMenu(menu)
        self.tray.show()

    def on_start(self, x, y):
        self.fade_timer.stop()
        self.setWindowOpacity(1.0)
        wx = x - self.geometry().x()
        wy = y - self.geometry().y()
        self.points = [(wx, wy)]
        self.buffer.fill(QtCore.Qt.transparent)
        self.show()
        self.repaint()

    def on_move(self, x, y):
        if not self.points: return
        p1 = self.points[-1]
        wx = x - self.geometry().x()
        wy = y - self.geometry().y()
        p2 = (wx, wy)
        self.points.append(p2)
        painter = QtGui.QPainter(self.buffer)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        pen = QtGui.QPen(QtGui.QColor(0, 150, 255, 255), 5, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap,
                         QtCore.Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(p1[0], p1[1], p2[0], p2[1])
        painter.end()
        update_rect = QtCore.QRect(QtCore.QPoint(p1[0], p1[1]), QtCore.QPoint(p2[0], p2[1])).normalized()
        update_rect.adjust(-30, -30, 30, 30)
        self.update(update_rect)

    def on_stop(self):
        gesture = recognize_strokesplus(self.points)
        gestures_map = CONFIG.get("gestures", {})
        if gesture and gesture in gestures_map:
            action_name = gestures_map[gesture]
            self.draw_success_trail(action_name)
            self.current_opacity = 1.0
            self.fade_timer.start(15)
            execute_action(action_name)
        else:
            if gesture:
                print(f"⚠️ 未配置的手势: {gesture} (如果你想使用该手势，请将其添加到代码顶部的 CONFIG 中)")
            self.hide()
            self.points.clear()

    def draw_success_trail(self, action_name):
        self.buffer.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(self.buffer)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        pen = QtGui.QPen(QtGui.QColor(0, 255, 0, 255), 6, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap, QtCore.Qt.RoundJoin)
        painter.setPen(pen)
        path = QtGui.QPainterPath()
        path.moveTo(self.points[0][0], self.points[0][1])
        for p in self.points[1:]:
            path.lineTo(p[0], p[1])
        painter.drawPath(path)
        last_p = self.points[-1]
        font = QtGui.QFont("Arial", 16, QtGui.QFont.Bold)
        painter.setFont(font)
        text = f"✓ {action_name}"
        painter.setPen(QtGui.QColor(0, 0, 0, 180))
        painter.drawText(last_p[0] + 22, last_p[1] + 22, text)
        painter.setPen(QtGui.QColor(0, 255, 0, 255))
        painter.drawText(last_p[0] + 20, last_p[1] + 20, text)
        painter.end()
        self.repaint()

    def process_fade(self):
        self.current_opacity -= 0.25
        if self.current_opacity <= 0:
            self.fade_timer.stop()
            self.hide()
            self.points.clear()
        else:
            self.setWindowOpacity(self.current_opacity)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.drawPixmap(event.rect(), self.buffer, event.rect())


# ===== X11 事件拦截核心 =====
class X11MouseInterceptor(QtCore.QThread):
    def __init__(self):
        super().__init__()
        self._running = True

    def run(self):
        disp = Display()
        root = disp.screen().root
        # 捕获右键
        root.grab_button(3, X.AnyModifier, 0,
                         X.ButtonPressMask | X.ButtonReleaseMask | X.PointerMotionMask,
                         X.GrabModeAsync, X.GrabModeAsync, X.NONE, X.NONE)

        is_drawing = False
        start_pos = (0, 0)
        last_emit_pos = (0, 0)
        has_moved_enough = False

        # 核心改进：获取 X11 Server 连接的底层文件描述符 (File Descriptor)
        x11_fd = disp.fileno()

        while self._running:
            # 1. 检查 Xlib 客户端队列中是否已经有缓冲的事件
            if disp.pending_events() == 0:
                # 2. 队列为空时，不再 sleep 盲目死循环，而是让 OS 阻塞监听 Socket
                # 设置 0.1 秒的超时时间，保证线程能够定期醒来检查 self._running 标志位从而优雅退出
                readable, _, _ = select.select([x11_fd], [],[], 0.1)

                if not readable:
                    # 超时未收到数据（过去 0.1 秒内鼠标没动静），继续下一轮循环
                    continue

            # 3. 执行到这里，说明要么队列里有事件，要么 Socket 刚刚收到了新数据
            # 此时调用 next_event() 不会造成长时间阻塞
            event = disp.next_event()

            if event.type == X.ButtonPress and event.detail == 3:
                is_drawing = True
                has_moved_enough = False
                start_pos = (event.root_x, event.root_y)
                last_emit_pos = start_pos
                signals.start.emit(event.root_x, event.root_y)

            elif event.type == X.MotionNotify and is_drawing:
                if not has_moved_enough and math.hypot(event.root_x - start_pos[0], event.root_y - start_pos[1]) > 10:
                    has_moved_enough = True
                if math.hypot(event.root_x - last_emit_pos[0], event.root_y - last_emit_pos[1]) >= 3:
                    signals.move.emit(event.root_x, event.root_y)
                    last_emit_pos = (event.root_x, event.root_y)

            elif event.type == X.ButtonRelease and event.detail == 3:
                if not is_drawing: continue
                is_drawing = False
                signals.stop.emit()
                if not has_moved_enough:
                    root.ungrab_button(3, X.AnyModifier)
                    disp.sync()
                    time.sleep(0.005)
                    xtest.fake_input(disp, X.ButtonPress, 3)
                    xtest.fake_input(disp, X.ButtonRelease, 3)
                    disp.sync()
                    time.sleep(0.005)
                    root.grab_button(3, X.AnyModifier, 0,
                                     X.ButtonPressMask | X.ButtonReleaseMask | X.PointerMotionMask,
                                     X.GrabModeAsync, X.GrabModeAsync, X.NONE, X.NONE)
                    disp.sync()

    def stop(self):
        self._running = False


def is_already_running():
    socket = QtNetwork.QLocalSocket()
    socket.connectToServer(APP_ID)
    if socket.waitForConnected(100):
        return True
    return False


def create_server():
    server = QtNetwork.QLocalServer()
    # 防止崩溃残留
    if QtNetwork.QLocalServer.removeServer(APP_ID):
        pass
    server.listen(APP_ID)
    return server


if __name__ == "__main__":
    app = QtWidgets.QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    # 🚫 单例检测
    if is_already_running():
        print("⚠️ 程序已经在运行")
        sys.exit(0)

    server = create_server()

    # ========= 你的图标代码 =========
    icon_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "strokesplus.png")

    if os.path.exists(icon_path):
        app_icon = QtGui.QIcon(icon_path)
    else:
        app_icon = QtGui.QIcon.fromTheme("input-mouse", QtGui.QIcon.fromTheme("cursor-arrow"))

    app.setWindowIcon(app_icon)
    # ==============================

    overlay = GestureOverlay()

    interceptor = X11MouseInterceptor()
    interceptor.start()


    def cleanup():
        print("清理并退出...")
        interceptor.stop()
        interceptor.wait()


    app.aboutToQuit.connect(cleanup)

    print("🚀 StrokesPlus Linux 已启动 (单例模式)")
    sys.exit(app.exec_())
