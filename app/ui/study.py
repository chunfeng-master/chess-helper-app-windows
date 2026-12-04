"""Local Xiangqi practice, independent of screen recognition and desktop input."""
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from app.chess.checker import PositionChecker
from app.chess.engine import ChessEngine
from app.chess.play import legal_result, move_squares, setup_error
from app.tools.utils import convert_array_to_fen, convert_coords_to_move, convert_move_to_chinese
from app.ui.board_display import BoardDisplay


class StudyDialog(QDialog):
    analysis_finished = Signal(int, bool, object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('学棋 · 执红对练')
        self.resize(480, 640)
        layout = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.display = BoardDisplay()
        layout.addWidget(self.display, 1)
        self.display.board_canvas.square_clicked.connect(self.click_square)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.palette = QComboBox()
        for code, label in zip('KABNRCPkabnrcp-', ('红帅','红仕','红相','红马','红车','红炮','红兵',
                                                     '黑将','黑士','黑象','黑马','黑车','黑炮','黑卒','擦除')):
            self.palette.addItem(label, code)
        row.addWidget(self.palette)
        self.setup_button = QPushButton('摆局')
        self.setup_button.clicked.connect(self.toggle_setup)
        row.addWidget(self.setup_button)
        self.clear_button = QPushButton('清空')
        self.clear_button.clicked.connect(self.clear)
        row.addWidget(self.clear_button)
        self.hint = QPushButton('红方提示')
        self.hint.clicked.connect(self.analyze)
        row.addWidget(self.hint)
        reset = QPushButton('新开局')
        reset.clicked.connect(self.reset)
        row.addWidget(reset)
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.engine = ChessEngine()
        self.version = 0
        self.analysis_finished.connect(self.receive)
        self.finished.connect(self.shutdown)
        self.reset()

    def reset(self):
        self.board = [row[:] for row in PositionChecker.START_RED]
        self.start_play()

    def start_play(self):
        self.version += 1
        self.editing = False
        self.red = True
        self.selected = None
        self.anchor = convert_array_to_fen(self.board, True)[0]
        self.moves = []
        self.palette.hide()
        self.clear_button.hide()
        self.hint.setEnabled(True)
        self.hint.setText('红方提示')
        self.display.update_arrow('', True)
        self.setup_button.setText('摆局')
        self.display.update_board(self.board)
        self.status.setText('红方先行。点红子，再点目标位置；也可以查看红方候选着法。')

    def toggle_setup(self):
        if self.editing:
            error = setup_error(self.board)
            if error:
                self.status.setText(error)
            else:
                self.start_play()
            return
        self.version += 1
        self.editing = True
        self.palette.show()
        self.clear_button.show()
        self.hint.setEnabled(False)
        self.setup_button.setText('开始对练')
        self.display.update_arrow('', True)
        self.status.setText('选择棋子后点交叉点放置，可覆盖或擦除。摆好后点「开始对练」。')

    def clear(self):
        self.board = [['-'] * 9 for _ in range(10)]
        self.display.update_board(self.board)

    def click_square(self, row, col):
        if self.editing:
            self.board[row][col] = self.palette.currentData()
            self.display.update_board(self.board)
        elif self.red:
            if self.board[row][col].isupper():
                self.selected = row, col
                self.display.board_canvas.move_from = self.selected
                self.display.board_canvas.move_to = self.selected
                self.display.board_canvas.update()
                self.status.setText('已选红子，请点目标位置')
            elif self.selected is not None:
                dst = row, col
                after = legal_result(self.board, self.selected, dst, True)
                if after is None:
                    self.status.setText('这步不合法，请重新选择落点')
                    return
                self.moves.append(convert_coords_to_move(self.selected, dst, True))
                self.board = after
                self.red = False
                self.selected = None
                self.display.update_board(after)
                self.analyze()

    def analyze(self):
        self.version += 1
        version, red, anchor, moves = self.version, self.red, self.anchor, ' '.join(self.moves)
        self.hint.setEnabled(False)
        self.status.setText('正在分析红方候选着法…' if red else '黑方思考中…')

        def search():
            def current():
                return version == self.version
            try:
                if not current():
                    return
                if not self.engine.is_initialized and not self.engine.start():
                    raise RuntimeError('皮卡鱼未能启动')
                move, _, choices = self.engine.get_bestmove(
                    anchor, True, use_startpos=False, moves=moves, multipv=3 if red else 1,
                    is_current=current)
                if current():
                    self.analysis_finished.emit(version, red, list(dict.fromkeys([move, *choices])), '')
            except Exception as exc:
                if current():
                    self.analysis_finished.emit(version, red, [], str(exc))
        self.worker.submit(search)

    def receive(self, version, red, choices, error):
        if version != self.version:
            return
        self.hint.setEnabled(True)
        self.hint.setText('红方提示' if red else '重试黑方应对')
        if error:
            self.status.setText(error)
            return
        legal = []
        for move in choices:
            squares = move_squares(move, True)
            if squares and legal_result(self.board, *squares, red) is not None:
                legal.append(move)
        if not legal:
            self.red = False
            self.hint.setEnabled(False)
            self.status.setText('当前局面无可用着法，可重新摆局或新开局')
            return
        best = legal[0]
        if red:
            self.display.update_arrow(best, True)
            self.status.setText('红方候选：' + '、'.join(convert_move_to_chinese(m, self.board, True) for m in legal))
        else:
            src, dst = move_squares(best, True)
            black_view = [line[::-1] for line in reversed(self.board)]
            name = convert_move_to_chinese(best, black_view, False)
            self.board = legal_result(self.board, src, dst, False)
            self.moves.append(best)
            self.red = True
            self.display.update_board(self.board, {'from_pos': src, 'to_pos': dst})
            self.hint.setText('红方提示')
            self.status.setText(f'黑方走了{name}，轮到红方')

    def shutdown(self):
        self.version += 1
        self.worker.submit(self.engine.quit)
        self.worker.shutdown(wait=False)
