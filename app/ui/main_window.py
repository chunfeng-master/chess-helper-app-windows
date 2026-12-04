import os
import queue
import threading
import time
import sys
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                             QLabel, QPushButton, QApplication, QMenu)
from PySide6.QtCore import Qt, QSize, QTimer, Signal
from PySide6.QtGui import QFont, QPixmap, QIcon
from app.tools.utils import resource_path
from app.chess.screenshot import ChessCaptureManager
from app.chess.board_locator import BoardLocator
from app.chess.engine import ChessEngine
from app.chess.checker import PositionChecker
from app.chess.history import MoveHistory
from app.chess.message import Message, MessageType
from app.chess.message_bus import message_bus
from app.chess.context import context
from app.chess.autoplay import AutoPlayer
from app.ui.board_display import BoardDisplay, SKIN_NAMES
from app.chess.processor import ChessProcess
from app.themes.theme_manager import ThemeManager

class MainWindow(QMainWindow):
    resume_polling_signal = Signal()  # 定义信号用于在主线程恢复轮询


    def __init__(self):
        super().__init__()
        self.lifecycle_lock = threading.Lock()
        self.setWindowTitle("象棋助手")
        
        # 获取屏幕信息
        screen = QApplication.primaryScreen()
        screen_height = screen.size().height()
        screen_width = screen.size().width()
        
        # 将屏幕尺寸保存到上下文对象中，供其他模块使用
        context.screen_size = (screen_width, screen_height)
        
        # 加载棋盘图片并计算其宽高比
        # 使用存在的图片计算比例，避免因文件缺失导致窗口比例异常
        board_img = QPixmap(resource_path('images', 'media', 'chessboard3.png'))
        if board_img.isNull():
            board_ratio = 1.0
        else:
            board_ratio = board_img.width() / board_img.height()
        
        # 使用屏幕高度 x 80% x 0.56 作为窗口宽度, 看着更协调些,
        nice_height = int(screen_height * 0.8)
        width = max(358, int(nice_height * 0.56))
        
        # 计算棋盘图片在窗口中的实际高度
        board_height = int(width / board_ratio)
        
        # 计算其他UI元素的总高度
        other_heights = (
            100 +  # 顶部文本显示区域
            35 +   # 中间按钮行
            35 +   # 底部控制区域
            30 -   # 布局间距
            11     # 棋盘容器内边距
        )
        
        # 设置窗口高度为棋盘高度加上其他UI元素的高度
        height = board_height + other_heights
        
        print(f"Screen size: {screen_width}x{screen_height}")
        print(f"Window size: {width}x{height}")
        
        # 设置窗口固定大小
        self.setFixedSize(width, height)
        
        # 设置窗口初始位置（屏幕左上角，距离左边缘20像素，距离上边缘50像素）
        window_x = 20
        window_y = 50
        self.move(window_x, window_y)
        
        # 创建中央部件
        central_widget = QWidget()
        central_widget.setObjectName("centralWidget")
        self.setCentralWidget(central_widget)
        
        # 创建主布局
        main_layout = QVBoxLayout(central_widget)
        
        # 计算动态间距 (约为窗口宽度的 1.5%)
        self.spacing_base = max(5, int(width * 0.015))
        self.spacing_tight = max(2, int(self.spacing_base * 0.4))
        
        main_layout.setSpacing(self.spacing_base * 2)  # 垂直间距稍大
        main_layout.setContentsMargins(self.spacing_base, self.spacing_base, self.spacing_base, self.spacing_base)
        
        # 初始化上下文
        self.engine_params = context.get_engine_params()
        
        # 连接信号与槽
        self.resume_polling_signal.connect(lambda: self.check_platform_change(notify_always=False, schedule_next=True))
        
        # 顶部文本显示区域
        self.text_display = QLabel()
        self.text_display.setAlignment(Qt.AlignCenter)
        self.text_display.setWordWrap(True)
        self.text_display.setFont(QFont("Arial", 18, QFont.Bold))
        self.text_display.setFixedHeight(100)  # 设置固定高度
        self.text_display.setObjectName("textDisplay")
        # 移除内联样式，使用主题样式表
        self.text_display.setStyleSheet("")
        main_layout.addWidget(self.text_display)
        
        # 添加中间按钮行
        middle_buttons_layout = QHBoxLayout()
        middle_buttons_layout.setSpacing(5)
        middle_buttons_layout.setContentsMargins(0, 0, 0, 0)  # 移除底部边距，保持与主布局间距一致
        
        
        # 移除游戏选择按钮及菜单
        
        # 创建手动刷新按钮
        self.manual_refresh_btn = QPushButton("刷新")
        self.manual_refresh_btn.setFixedSize(75, 35)  # 与游戏平台按钮保持一致
        self.manual_refresh_btn.setFont(QFont("Arial", 11))
        self.manual_refresh_btn.setObjectName("secondary")
        # 移除内联样式，使用主题样式表
        self.manual_refresh_btn.setStyleSheet("")
        self.manual_refresh_btn.clicked.connect(self.on_manual_capture)
        middle_buttons_layout.addWidget(self.manual_refresh_btn)

        # 创建变招按钮
        self.change_move_btn = QPushButton("变招")
        self.change_move_btn.setFixedSize(75, 35)  # 与其他按钮保持一致
        self.change_move_btn.setFont(QFont("Arial", 11))
        self.change_move_btn.setObjectName("secondary")
        # 移除内联样式，使用主题样式表
        self.change_move_btn.setStyleSheet("")
        self.change_move_btn.clicked.connect(self.on_change_move)
        middle_buttons_layout.addWidget(self.change_move_btn)

        self.turn_btn = QPushButton("对局")
        self.turn_btn.setFixedSize(65, 35)
        self.turn_btn.setObjectName("secondary")
        self.turn_btn.setToolTip("中残局首次识别后确认谁走；此后按实际落子自动切换")
        self.turn_menu = QMenu(self)
        self.turn_menu.addAction("现在我方走棋", lambda: self.on_confirm_turn(True))
        self.turn_menu.addAction("现在对方走棋", lambda: self.on_confirm_turn(False))
        self.turn_menu.addSeparator()
        self.turn_menu.addAction("学棋 · 摆局与对练", self.open_study)
        self.auto_action = self.turn_menu.addAction("自动行棋（按难度思考后选子）")
        self.auto_action.setCheckable(True)
        self.auto_action.setEnabled(sys.platform == 'win32')
        self.auto_action.toggled.connect(self.auto_toggled)
        self.pending_auto = None
        self.latest_recommendation = None
        self.auto_player = AutoPlayer()
        self.auto_timer = QTimer(self)
        self.auto_timer.setTimerType(Qt.PreciseTimer)
        self.auto_timer.timeout.connect(self.try_auto_move)
        self.turn_btn.setMenu(self.turn_menu)
        middle_buttons_layout.addWidget(self.turn_btn)
        
        # 添加其他按钮
        self.start_btn = QPushButton("开始")
        self.start_btn.setFixedHeight(35)
        self.start_btn.setFont(QFont("Arial", 13))
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self.on_start)
        middle_buttons_layout.addWidget(self.start_btn)
        
        main_layout.addLayout(middle_buttons_layout)
        
        # 中间棋盘区域
        self.board_display = BoardDisplay()
        # 移除固定高度设置，让棋盘自适应图片大小
        main_layout.addWidget(self.board_display, 1)

        # 底部控制区域
        control_layout = QHBoxLayout()
        control_layout.setSpacing(self.spacing_base)
        control_layout.setContentsMargins(0, 0, 0, 0)  # 移除内边距
        
        # 创建退出按钮
        self.exit_btn = QPushButton("退出")
        self.exit_btn.setFixedHeight(35)
        self.exit_btn.setFont(QFont("Arial", 11))
        self.exit_btn.setObjectName("exitBtn")
        # 移除内联样式，使用主题样式表
        self.exit_btn.setStyleSheet("padding: 4px 7px;")
        self.exit_btn.clicked.connect(self.on_exit)
        control_layout.addWidget(self.exit_btn, 1)  # Stretch factor 1
        
        self.appearance_btn = QPushButton("外观")
        self.appearance_btn.setObjectName("tertiary")
        self.appearance_btn.setFixedHeight(35)
        self.appearance_btn.setFont(QFont("Arial", 11))
        control_layout.addWidget(self.appearance_btn, 2)
        appearance = QMenu(self)
        self.skin_actions = []
        canvas = self.board_display.board_canvas
        for index, name in enumerate(SKIN_NAMES):
            action = appearance.addAction(name)
            action.setCheckable(True)
            action.triggered.connect(lambda checked, i=index: canvas.select_skin(i))
            self.skin_actions.append(action)
        appearance.aboutToShow.connect(self.update_skin_checks)
        appearance.addSeparator()
        appearance.addAction("切换明暗主题", self.on_change_theme)
        self.appearance_btn.clicked.connect(lambda: appearance.exec(
            self.appearance_btn.mapToGlobal(self.appearance_btn.rect().bottomLeft())))

        self.param_btn = QPushButton("引擎")
        self.param_btn.setFixedHeight(35)
        self.param_btn.setFont(QFont("Arial", 11))
        self.param_btn.setObjectName("tertiary")
        # 加载并设置箭头图标
        # arrow_icon = QIcon('app/images/pulldown_arrow.png')
        # self.param_btn.setIcon(arrow_icon)
        self.param_btn.setIconSize(QSize(12, 12))
        # 移除内联样式，使用主题样式表
        self.param_btn.setStyleSheet("")
        self.param_btn.clicked.connect(self.show_param_menu)
        control_layout.addWidget(self.param_btn, 2)  # Stretch factor 2 (Wider, same as others)
        
        # 创建参数菜单
        self.param_menu = QMenu(self)
        self.param_menu.setStyleSheet("")
        self.depth_action = self.param_menu.addAction("搜索深度（层）")
        self.movetime_action = self.param_menu.addAction("每步用时（秒）")
        self.depth_action.setCheckable(True)
        self.movetime_action.setCheckable(True)
        self.depth_action.triggered.connect(lambda: self.on_param_selected("depth"))
        self.movetime_action.triggered.connect(lambda: self.on_param_selected("movetime"))
        self.param_menu.addSeparator()
        self.param_menu.addAction("快棋预设（0.3 秒）", self.select_blitz_time)
        
        # 设置初始选中状态
        if self.engine_params["goParam"] == "depth":
            self.depth_action.setChecked(True)
        else:
            self.movetime_action.setChecked(True)
        
        # 创建参数调整按钮
        param_layout = QHBoxLayout()
        param_layout.setSpacing(self.spacing_tight)
        
        self.decrease_btn = QPushButton("−")
        self.decrease_btn.setFixedSize(20, 35) 
        self.decrease_btn.setFont(QFont("Arial", 16))
        self.decrease_btn.setObjectName("paramBtn")
        # 移除内联样式，使用主题样式表
        self.decrease_btn.setStyleSheet("")
        self.decrease_btn.clicked.connect(self.on_decrease_param)
        param_layout.addWidget(self.decrease_btn)
        
        self.param_label = QLabel(self.param_text())
        self.param_label.setAlignment(Qt.AlignCenter)
        self.param_label.setFixedHeight(35)
        self.param_label.setMinimumWidth(45)
        self.param_label.setObjectName("paramLabel")
        # 移除内联样式，使用主题样式表
        self.param_label.setStyleSheet("")
        param_layout.addWidget(self.param_label)
        
        self.increase_btn = QPushButton("+")
        self.increase_btn.setFixedSize(20, 35) 
        self.increase_btn.setFont(QFont("Arial", 16))
        self.increase_btn.setObjectName("paramBtn")
        # 移除内联样式，使用主题样式表
        self.increase_btn.setStyleSheet("")
        self.increase_btn.clicked.connect(self.on_increase_param)
        param_layout.addWidget(self.increase_btn)
        
        control_layout.addLayout(param_layout, 3)  # Stretch factor 3 (Most space for value)
        main_layout.addLayout(control_layout)
        
        # 初始化UI消息队列和定时器（保持一直运行）
        self.ui_message_queue = queue.Queue()
        # 设置全局消息总线
        message_bus.set_ui_queue(self.ui_message_queue)
        self.check_timer = QTimer()
        self.check_timer.timeout.connect(self.check_queue)
        self.check_timer.start(100)  # 100ms间隔，性能开销极小

        # 初始化线程和队列
        self.capture_thread = None
        # 初始化截图管理器
        self.capture_manager = None  # Start workers only when the user starts analysis.
        # 初始化状态
        self.is_running = False
        self.is_stopping = False  # 添加停止标志，防止手动停止与自动停止冲突
        self.lines = ["", "", ""]
        self.update_text("等待获取棋局...", MessageType.STATUS)
        
        # 应用当前主题
        ThemeManager.apply_theme(context.theme)
        
        # 初始化图标
        self.update_icons()
        
        # 初始化状态
        self.last_detected_platform = None
        
        # 初始化平台检测器
        self.platform_detector = BoardLocator(context)
        
        # 启动时执行一次平台检测（延迟执行以确保窗口完全加载），并强制显示结果，未检测到则开启轮询
        QTimer.singleShot(100, lambda: self.check_platform_change(notify_always=True, schedule_next=True))

    def check_platform_change(self, notify_always=False, schedule_next=False):
        """
        检测当前运行的游戏平台并自动切换
        Args:
            notify_always: 是否即使平台未变化也显示通知
            schedule_next: 如果未检测到，是否调度下一次检测（2秒后）
        """
        if self.is_running or self.is_stopping:
            return
        try:
            # 1. 尝试查找当前平台窗口
            current_found = self.platform_detector.find_game_window(context.platform)
            
            result = current_found
            
            if result:
                detected_platform = result['platform']
                platform_display_name = result.get('platform_name', detected_platform)
                
                # 更新最后检测到的平台状态
                self.last_detected_platform = detected_platform

                # 如果检测到的平台与当前上下文不一致，则切换
                if detected_platform != context.platform:
                    print(f"Auto-switch platform: {context.platform} -> {detected_platform}")
                    context.set_platform(detected_platform)
                    self.update_text(f"自动切换到游戏: {platform_display_name}", MessageType.STATUS)
                else:
                     # 即使未变化，也显示当前检测到的平台（因为可能是启动时的确认，或者是轮询成功的通知）
                     self.update_text(f"检测到游戏: {platform_display_name}", MessageType.STATUS)
            else:
                # 情况1: 之前检测到了游戏，现在没了 -> 游戏被关闭
                if self.last_detected_platform is not None:
                     self.update_text("游戏窗口已关闭，等待重新启动...", MessageType.ERROR)
                     self.last_detected_platform = None
                
                # 情况2: 强制通知（如启动时或点击开始时）
                elif notify_always:
                    self.update_text("未检测到象棋游戏窗口", MessageType.ERROR)
                    if schedule_next:
                         print("未检测到象棋游戏窗口，2秒后重试...")
                
            # 只要不是正在运行状态，且要求调度，就继续轮询（允许用户先开一个游戏再换另一个）
            if schedule_next and not self.is_running:
                QTimer.singleShot(2000, lambda: self.check_platform_change(notify_always=False, schedule_next=True))
                    
        except Exception as e:
            print(f"自动检测平台失败: {e}")

    
    def on_engine_param_changed(self, param):
        """处理引擎参数改变"""
        self.engine_params["goParam"] = param
        self.param_label.setText(self.param_text())
        context.update_engine_params(self.engine_params)

    def on_increase_param(self):
        """增加参数值"""
        # 获取当前参数
        engine_params = context.get_engine_params()
        key = engine_params["goParam"]
        param_value = int(engine_params[key])
        
        if key == "depth" and param_value < 200:
            param_value += 1
        elif key == "movetime" and param_value < 20000:
            param_value = min(20000, param_value + (100 if param_value < 1000 else 2000))
        
        # 更新参数
        engine_params[key] = str(param_value)
        self.engine_params = engine_params
        context.update_engine_params(engine_params)
        
        # 更新显示
        self.param_label.setText(self.param_text())

    def on_decrease_param(self):
        """减少参数值"""
        # 获取当前参数
        engine_params = context.get_engine_params()
        key = engine_params["goParam"]
        param_value = int(engine_params[key])
        
        if key == "depth" and param_value > 1:
            param_value -= 1
        elif key == "movetime":
            param_value = max(100, param_value - (100 if param_value <= 1000 else
                                                   min(2000, param_value - 1000)))
        
        # 更新参数
        engine_params[key] = str(param_value)
        self.engine_params = engine_params
        context.update_engine_params(engine_params)
        
        # 更新显示
        self.param_label.setText(self.param_text())

    def on_start(self):
        """开始/停止按钮事件"""
        if self.is_stopping:
            self.update_text("正在停止，请稍候", MessageType.STATUS)
            return
        if not self.is_running:
            # 点击开始时，再次确认一下平台并显示结果 (不需要轮询)
            self.check_platform_change(notify_always=True, schedule_next=False)
            
            self.is_running = True
            self.start_btn.setText("停止")
            self.create_queue()
        else:
            self.on_stop()
 
    def on_stop(self):
        """停止事件"""
        if self.is_stopping: 
            return
        self.is_stopping = True
        self.latest_recommendation = None
        self.auto_action.setChecked(False)
        # 立即更新UI状态
        self.is_running = False
        context.analysis_token += 1  # Immediately reject queued callbacks on the UI thread.
        if self.capture_manager:
            self.capture_manager.stop_event.set()
        self.start_btn.setText("开始")
        
        # 清空界面状态
        self.board_display.clear_board()
        self.lines[2] = "" # 确保清除着法缓存
        self.update_text("点击开始，为你推荐最佳着法~", MessageType.STATUS)
        
        # 异步执行停止操作，避免阻塞UI
        def stop_worker():
            try:
                with self.lifecycle_lock:
                    if self.capture_manager is not None:
                        self.capture_manager.stop_capture()
                    context.quit_engine()
                    context.reset_pipeline()
            except Exception as e:
                print(f"停止操作失败: {e}")
            finally:
                self.is_stopping = False
                # 停止完成后，通过信号触发主线程恢复平台轮询检测
                print("停止完成，正在恢复平台轮询...")
                self.resume_polling_signal.emit()
        
        # 在后台线程中执行停止操作
        import threading
        stop_thread = threading.Thread(target=stop_worker, daemon=True)
        stop_thread.start() 
        
    def create_queue(self):
        """创建队列和启动分析线程"""
        # 异步执行所有耗时操作，避免阻塞UI
        def start_worker():
            try:
                with self.lifecycle_lock:
                    if not self.is_running:
                        return
                    if self.capture_manager is not None:
                        self.capture_manager.stop_capture()
                    context.reset_pipeline()
                    context.set_checker(PositionChecker())
                    context.history = MoveHistory()
                    self.capture_manager = ChessCaptureManager()
                    self.capture_manager.start_capture()
                    context.set_engine(ChessEngine())
                    if not context.engine.start():
                        message_bus.publish_status("引擎启动失败，仍可识别棋盘")
                    if not self.is_running:
                        return

                # 执行主处理流程（阻塞调用）
                self.capture_manager.main_process_flow()
            except Exception as e:
                print(f"开始操作发生错误: {e}")
        
        # 在后台线程中执行所有操作
        start_thread = threading.Thread(target=start_worker, daemon=True)
        start_thread.start()

    def check_queue(self):
        """检查结果队列"""
        for _ in range(100):
            try:
                result = self.ui_message_queue.get_nowait()
            except queue.Empty:
                break

            if isinstance(result, Message):
                token = result.kwargs.get('analysis_token')
                if result.type == MessageType.CHANGE and 'board_session' in result.kwargs:
                    if (not self.is_running or result.kwargs['board_session'] is not context.session
                            or result.kwargs['position'] != context.session.position_number):
                        continue
                elif token is not None and (token != context.analysis_token or not self.is_running):
                    continue
                if result.type == MessageType.STOP:
                    if not self.is_stopping:  # 防止手动停止与自动停止冲突
                        self.on_stop()
                    return
                if result.type == MessageType.CHANGE:
                    self.board_display.update_board(
                        result.kwargs['array'], 
                        step_info=result.kwargs.get('step_info')
                    )
                    self.update_text(result.content, result.type)
                elif result.type == MessageType.PIECES:
                    # 更新棋子位置
                    self.board_display.update_pieces(result.kwargs['array'], uncertain=result.kwargs.get('uncertain'))
                elif result.type == MessageType.MOVE_CODE:
                    # 更新着法箭头
                    if result.content and 'array' in result.kwargs:
                        self.board_display.update_pieces(result.kwargs['array'])
                    self.board_display.update_arrow(result.content, result.kwargs['is_red'])
                    self.latest_recommendation = (token, result.content, result.kwargs['is_red'],
                                                  result.kwargs.get('thinking', 2.0)) if result.content else None
                    if self.auto_action.isChecked():
                        self.pending_auto = self.latest_recommendation
                elif result.type == MessageType.MOVE_TEXT:
                    # 显示着法文本
                    self.update_text(result.content, result.type)
                elif result.type == MessageType.STATUS:
                    # 显示状态消息
                    self.update_text(result.content, result.type)
                elif result.type == MessageType.ERROR:
                    # 显示错误消息
                    self.update_text(result.content, result.type)
                elif result.type == MessageType.NON_GAME_SCREEN:
                    # 非棋局画面：清空棋盘并显示提示
                    self.board_display.clear_board()
                    self.update_text(result.content, MessageType.STATUS)
    
    def open_study(self):
        from app.ui.study import StudyDialog
        self.auto_action.setChecked(False)
        if self.is_running:
            self.on_stop()
        dialog = StudyDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def auto_toggled(self, enabled):
        self.pending_auto = None
        self.auto_player.selected = None
        if enabled:
            self.auto_timer.start(75)
            self.update_text("自动行棋已开启，请切回游戏窗口。按难度思考 1–3 秒，选子后随机等待 0.2–0.4 秒落子。", MessageType.STATUS)
            self.pending_auto = self.latest_recommendation
        else:
            self.auto_timer.stop()

    def try_auto_move(self):
        self.auto_timer.setInterval(75)
        if self.pending_auto is None or not self.is_running:
            self.auto_player.selected = None
            return
        try:
            retry = self.auto_player.advance(
                context, *self.pending_auto, self.platform_detector.game_titles[context.platform])
            if retry and self.auto_player.selected:
                remaining = self.auto_player.selected.due - time.monotonic()
                if 0 < remaining < .075:
                    self.auto_timer.setInterval(max(1, round(remaining * 1000)))
            if not retry:
                self.pending_auto = None
                if self.auto_player.notice:
                    self.update_text(self.auto_player.notice, MessageType.STATUS)
        except Exception as exc:
            self.auto_action.setChecked(False)
            self.update_text(f"自动行棋已暂停：{exc}", MessageType.ERROR)

    def close_queue(self):
        """销毁截图线程"""
        if self.capture_manager is not None:
            self.capture_manager.stop_capture()  # 停止截图和工作线程

    def update_text(self, text, message_type=None):
        """
        更新显示文本
        Args:
            text: 要显示的文本内容
            message_type: 消息类型，用于确定显示颜色和样式
        """
        # 定义不同消息类型的颜色和样式
        message_styles = {
            MessageType.MOVE_TEXT: {
                'color': '#2C3E50',  # 深蓝灰色，更易读
                'font_size': '45pt',
                'is_move': True
            },
            MessageType.STATUS: {
                'color': '#3498DB',  # 明亮蓝色
                'font_size': '18pt',
                'is_move': False
            },
            MessageType.ERROR: {
                'color': '#E74C3C',  # 明亮红色
                'font_size': '18pt',
                'is_move': False
            },
            MessageType.CHANGE: {
                'color': '#27AE60',  # 明亮绿色
                'font_size': '18pt',
                'is_move': False
            }
        }
        
        # 默认样式
        default_style = {
            'color': '#3498DB',  # 明亮蓝色
            'font_size': '18pt',
            'is_move': False
        }
        
        # 获取样式配置
        style = message_styles.get(message_type, default_style)
        
        # 处理多行文本
        lines = text.split('\n') if '\n' in text else [text]
        
        # 限制最多显示2行
        if len(lines) > 2:
            lines = lines[:2]
        
        # 根据消息类型更新显示内容
        if style['is_move']:
            # 着法消息：显示在第3行（大字体）
            self.lines = ["", "", lines[0]]
        else:
            # 状态消息：显示在第1行和第2行
            if len(lines) == 1:
                self.lines = [lines[0], "", self.lines[2]]  # 保留第3行的着法
            else:
                self.lines = [lines[0], lines[1], ""] 
        
        # 生成HTML显示文本
        display_text = ""
        for i, line in enumerate(self.lines):
            if i == 0 and line:  # 第1行
                display_text += f'<span style="color: {style["color"]}; font-size: {style["font_size"]}; line-height: 1;">{line}</span><br>'
            elif i == 1 and line:  # 第2行
                display_text += f'<span style="color: {style["color"]}; font-size: {style["font_size"]}; line-height: 1;">{line}</span><br>'
            elif i == 2 and line:  # 第3行（着法）
                display_text += f'<span style="font-family: \'Songti SC\', \'SimSun\', \'STSong\', serif; font-weight: bold; font-size: 45pt; line-height: 1;">{line}</span>'
        
        self.text_display.setText(display_text)

    
    def update_skin_checks(self):
        for index, action in enumerate(self.skin_actions):
            action.setChecked(index == self.board_display.board_canvas.current_board_index)

    def param_text(self):
        key = self.engine_params["goParam"]
        value = int(self.engine_params[key])
        return f"{value} 层" if key == "depth" else f"{value / 1000:g} 秒"

    def on_manual_capture(self):
        if self.capture_manager and self.is_running:
            self.update_text("正在清空缓存并重新识别...", MessageType.STATUS)
            threading.Thread(target=self.capture_manager.manually_capture_once, daemon=True).start()
        else:
            self.update_text("请先点击开始按钮", MessageType.STATUS)

    def on_confirm_turn(self, ours):
        if not self.is_running:
            self.update_text("请先点击开始按钮", MessageType.STATUS)
            return
        session = context.session
        def confirm():
            with context.pipeline_lock:
                if self.is_running and context.session is session:
                    ChessProcess.from_context(context).confirm_turn(ours)
        threading.Thread(target=confirm, daemon=True).start()

    def on_change_move(self):
        if not self.is_running:
            return
        session = context.session
        def change():
            with context.pipeline_lock:
                if self.is_running and context.session is session:
                    ChessProcess.from_context(context).request_alternative_move()
        threading.Thread(target=change, daemon=True).start()

    def show_param_menu(self):
        """显示参数菜单"""
        self.param_menu.exec_(self.param_btn.mapToGlobal(self.param_btn.rect().bottomLeft()))
    
    def select_blitz_time(self):
        self.engine_params["movetime"] = "300"
        self.on_param_selected("movetime")

    def on_param_selected(self, param):
        """处理参数选择"""
        # 更新选中状态
        self.depth_action.setChecked(param == "depth")
        self.movetime_action.setChecked(param == "movetime")
        
        self.engine_params["goParam"] = param
        self.param_label.setText(self.param_text())
        context.update_engine_params(self.engine_params)

    def on_change_board_bg(self):
        """更换棋盘底图"""
        self.board_display.next_board()
    
    def on_change_theme(self):
        """更换主题"""
        new_theme = ThemeManager.toggle_theme()
        self.update_icons()
        print(f"Theme switched to: {new_theme}")

    def update_icons(self):
        """根据当前主题更新图标"""
        # Determine icon name based on theme
        # Light theme -> black arrow, Dark theme -> white arrow
        icon_name = 'pulldown_arrow_black.png' if context.theme == 'light' else 'pulldown_arrow.png'
        icon_path = resource_path('images', icon_name)
        
        # Check if file exists to avoid crash if generation failed
        if not os.path.exists(icon_path):
            icon_path = resource_path('images', 'pulldown_arrow.png')
            
        arrow_icon = QIcon(icon_path)
        
        # Update buttons if they exist
        if hasattr(self, 'game_btn'):
            self.game_btn.setIcon(arrow_icon)
        if hasattr(self, 'appearance_btn'):
            self.appearance_btn.setIcon(arrow_icon)
            self.appearance_btn.setIconSize(QSize(12, 12))
        if hasattr(self, 'param_btn'):
            self.param_btn.setIcon(arrow_icon)
    
    def on_exit(self):
        """优雅安全规范地退出程序"""
        # 停止所有线程和监听器

        self.close_queue()
        
        # 完全退出引擎
        context.quit_engine()
        
        # 保存配置
        context.save_config()
        
        # 优雅退出
        QApplication.quit()
    
    def show_game_menu(self):
        """显示游戏选择菜单"""
        self.game_menu.exec_(self.game_btn.mapToGlobal(self.game_btn.rect().bottomLeft()))
    
    def on_game_selected(self, game):
        """游戏选择回调"""
        # 更新选中状态
        self.jj_action.setChecked(game == "JJ象棋")
        self.tt_action.setChecked(game == "天天象棋")
        
        # 更新平台
        platform = "JJ" if game == "JJ象棋" else "TT"
        context.set_platform(platform)

    def closeEvent(self, event):
        """窗口关闭时处理"""
        # 停止所有线程和监听器
        self.close_queue()
        
        # 完全退出引擎
        context.quit_engine()
        
        super().closeEvent(event)

def main():
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
