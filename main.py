import sys
import json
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

# ===== 硬编码默认配置 (作为最后的保底) =====
DEFAULT_CONFIG = {
    "gestures": {
        "U": "复制",
        "D": "粘贴",
        "D-R": "删除",
        "L": "终端",
        "R": "向右",

        # === 下面是完美还原 StrokesPlus 的全选手势 ===
        "U-D": "全选",  # 你原本的：先上后下
        "UR-DR-L": "全选",  # 👑 原版经典：画大写字母 A
        "R-D-L-U": "全选",  # 👑 原版经典：顺时针画一个圆圈
        "U-R-D-L": "全选"  # 画圆圈的另一种起笔习惯
    },
    "commands": {
        "复制": "copy",
        "粘贴": "paste",
        "删除": "delete",
        "全选": "select_all",
        "终端": "konsole",
        "向右": "echo Right"
    }
}


def get_config_paths():
    user_config = os.path.expanduser("~/.config/strokesplus-linux/config.json")
    sys_config = "/opt/strokesplus-linux/config.json"
    return user_config, sys_config


def load_config():
    user_path, sys_path = get_config_paths()
    if os.path.exists(user_path):
        try:
            with open(user_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass

    if os.path.exists(sys_path):
        try:
            with open(sys_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            os.makedirs(os.path.dirname(user_path), exist_ok=True)
            with open(user_path, "w", encoding="utf-8") as f_out:
                json.dump(data, f_out, indent=4, ensure_ascii=False)
            return data
        except Exception:
            pass

    return DEFAULT_CONFIG


CONFIG = load_config()


def execute_action(action_name):
    action = CONFIG.get("commands", {}).get(action_name, action_name)
    action_lower = action.lower()
    try:
        if action_lower == "copy":
            with kb.pressed(Key.ctrl):
                kb.press('c');
                kb.release('c')
        elif action_lower == "paste":
            with kb.pressed(Key.ctrl):
                kb.press('v');
                kb.release('v')
        elif action_lower == "select_all":
            with kb.pressed(Key.ctrl):
                kb.press('a');
                kb.release('a')
        elif action_lower == "delete":
            kb.press(Key.delete);
            kb.release(Key.delete)
        else:
            subprocess.Popen(action, shell=True)
    except Exception as e:
        print(f"执行出错: {e}")


def recognize_strokesplus(points):
    """
    顶级手势识别算法：基于 空间等距重采样 + 低通均值滤波 + 权重状态机防抖
    (融合了 $1 Unistroke Recognizer 的预处理精髓 与 WGesture 的矢量抽取逻辑)
    """
    if len(points) < 5:
        return None

    # 计算两点欧氏距离
    def dist(p1, p2):
        return math.hypot(p2[0] - p1[0], p2[1] - p1[1])

    # 1. 基础过滤：手势总长度太短直接舍弃 (过滤误触与原地点击)
    total_length = sum(dist(points[i - 1], points[i]) for i in range(1, len(points)))
    if total_length < 30:
        return None

    # ==========================================
    # 核心优化 1：空间等距重采样 (Spatial Resampling)
    # 作用：彻底消除“鼠标回报率差异”和“划线快慢”带来的坐标点疏密不均问题。
    # ==========================================
    resample_len = max(2.0, total_length / 50.0)  # 动态步长，将轨迹均匀切割为约 50 段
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

    # ==========================================
    # 核心优化 2：局部低通均值滤波 (Moving Average)
    # 作用：消除手腕生理颤抖、鼠标垫不平带来的锯齿微观毛刺。
    # ==========================================
    smoothed = []
    window = 2  # 前后各 2 个点，共 5 点滑动窗口平滑
    for i in range(len(resampled)):
        start = max(0, i - window)
        end = min(len(resampled), i + window + 1)
        pts = resampled[start:end]
        avg_x = sum(p[0] for p in pts) / len(pts)
        avg_y = sum(p[1] for p in pts) / len(pts)
        smoothed.append((avg_x, avg_y))

    # ==========================================
    # 核心优化 3：八方向矢量量化
    # ==========================================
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

    # 提取方向流，使用固定步长(step)进一步忽略极其微小的方向漂移
    raw_dirs = []
    step = 3
    for i in range(0, len(smoothed) - step):
        dx = smoothed[i + step][0] - smoothed[i][0]
        dy = smoothed[i + step][1] - smoothed[i][1]
        if math.hypot(dx, dy) > 1.0:
            d = get_direction(dx, dy)
            if d: raw_dirs.append(d)

    if not raw_dirs: return None

    # ==========================================
    # 核心优化 4：权重状态机 与 过渡角消除
    # 作用：比如画直角 D 转 R 时，必然经过 DR。通过权重判断，抹除停留时间太短的过渡方向
    # ==========================================
    compressed_dirs = []
    current_dir = raw_dirs[0]
    count = 0

    # 允许的最短连续向量阈值 (低于此值的方向会被视为转角过渡或微小手抖并丢弃)
    weight_threshold = max(3, len(raw_dirs) // 12)

    for d in raw_dirs:
        if d == current_dir:
            count += 1
        else:
            if count >= weight_threshold:
                if not compressed_dirs or compressed_dirs[-1] != current_dir:
                    compressed_dirs.append(current_dir)
            current_dir = d
            count = 1

    # 处理最后一段尾巴
    if count >= weight_threshold:
        if not compressed_dirs or compressed_dirs[-1] != current_dir:
            compressed_dirs.append(current_dir)

    # ==========================================
    # 核心优化 5：终极 A-B-A 模式纠错防抖
    # 作用：容错手腕瞬间的无意识回勾 (比如 R-UR-R，会自动覆盖成纯净的 R)
    # ==========================================
    final_dirs = []
    for d in compressed_dirs:
        if len(final_dirs) >= 2 and final_dirs[-2] == d:
            # 出现 A-B-A 夹心模式，撤销中间的错误变向
            final_dirs.pop()
        elif not final_dirs or final_dirs[-1] != d:
            final_dirs.append(d)

    return "-".join(final_dirs) if final_dirs else None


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
        self.points = []
        self.fade_timer = QtCore.QTimer()
        self.fade_timer.timeout.connect(self.process_fade)
        self.current_opacity = 1.0

        signals.start.connect(self.on_start)
        signals.move.connect(self.on_move)
        signals.stop.connect(self.on_stop)

        # 初始化系统托盘
        self.setup_tray()

    def setup_tray(self):
        # ⬇️ 新增修改：优先使用我们在 QApplication 设置好的全局程序图标 ⬇️
        icon = QtWidgets.qApp.windowIcon()
        if icon.isNull():
            icon = QtGui.QIcon.fromTheme("input-mouse", QtGui.QIcon.fromTheme("cursor-arrow"))
        # ⬆️ ========================================================= ⬆️

        self.tray = QtWidgets.QSystemTrayIcon(icon, self)
        self.tray.setToolTip("StrokesPlus Linux (鼠标手势)")

        # 托盘菜单
        menu = QtWidgets.QMenu()

        title_action = menu.addAction(f"StrokesPlus v1.2")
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
                readable, _, _ = select.select([x11_fd], [], [], 0.1)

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