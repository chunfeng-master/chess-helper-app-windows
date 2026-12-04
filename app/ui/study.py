"""Local Xiangqi practice, independent of screen recognition and desktop input."""
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QButtonGroup, QDialog, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)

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
        self.display.board_canvas.square_right_clicked.connect(self.erase_square)
        self.palette = QWidget()
        grid = QGridLayout(self.palette)
        grid.setContentsMargins(0, 0, 0, 0)
        self.tools = QButtonGroup(self)
        for index, (code, label) in enumerate(zip('KABNRCPkabnrcp', '帅仕相马车炮兵将士象马车炮卒')):
            color = '红' if index < 7 else '黑'
            button = QPushButton(color + label)
            button.setToolTip('连续摆放' + color + label)
            button.setCheckable(True)
            button.setProperty('piece', code)
            self.tools.addButton(button)
            grid.addWidget(button, index // 7, index % 7)
            if index == 0:
                button.setChecked(True)
        for col, (code, label) in enumerate((('move', '移动棋子'), ('-', '擦除'))):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setProperty('piece', code)
            self.tools.addButton(button)
            grid.addWidget(button, 2, col * 2, 1, 2)
        self.tools.buttonClicked.connect(self.clear_selection)
        layout.addWidget(self.palette)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.undo_button = QPushButton('悔棋')
        self.undo_button.setShortcut('Ctrl+Z')
        self.undo_button.clicked.connect(self.undo)
        row.addWidget(self.undo_button)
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
        self.play_history = []
        self.edit_history = []
        self.undo_button.setText('悔棋')
        self.undo_button.setEnabled(False)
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
        self.clear_selection()
        self.edit_history = []
        self.undo_button.setText('撤销摆子')
        self.undo_button.setEnabled(False)
        self.palette.show()
        self.clear_button.show()
        self.hint.setEnabled(False)
        self.setup_button.setText('开始对练')
        self.display.update_arrow('', True)
        self.status.setText('选子后可连续摆放；右键点棋子即可擦除。「移动棋子」先点棋子，再点目标。')

    def clear_selection(self):
        self.selected = None
        self.display.update_board(self.board)

    def remember(self, history):
        history.append([row[:] for row in self.board])
        self.undo_button.setEnabled(True)

    def undo(self):
        history = self.edit_history if self.editing else self.play_history
        if not history:
            return
        self.version += 1
        self.board = history.pop()
        if not self.editing:
            # Each snapshot precedes one red move, even if black is still thinking.
            del self.moves[2 * len(history):]
            self.red = True
            self.hint.setText('红方提示')
            self.hint.setEnabled(True)
        self.clear_selection()
        self.display.update_arrow('', True)
        self.undo_button.setEnabled(bool(history))
        self.status.setText('已撤销上一次摆局操作' if self.editing else '已回到红方落子前，可以换招')

    def clear(self):
        if not any(piece != '-' for row in self.board for piece in row):
            return
        self.remember(self.edit_history)
        self.board = [['-'] * 9 for _ in range(10)]
        self.clear_selection()
        self.status.setText('棋盘已清空，请选子摆放')

    def erase_square(self, row, col):
        if self.editing and self.board[row][col] != '-':
            self.remember(self.edit_history)
            self.board[row][col] = '-'
            self.clear_selection()
            self.status.setText('已擦除棋子')

    def edit_allowed(self, piece, row, col, moving=False):
        if not PositionChecker.is_position_valid(piece, col, row, True):
            rules = {
                'k': '将帅只能摆在己方九宫内',
                'a': '仕士只能摆在己方九宫的四角或中心',
                'b': '相象只能摆在己方半场的七个象位',
                'p': '兵卒过河前只能摆在五个起兵点或各点正前方一步',
            }
            self.status.setText(rules[piece.lower()])
            return False
        limit = PositionChecker.START_COUNTS[piece]
        if not moving and sum(line.count(piece) for line in self.board) >= limit:
            label = self.tools.checkedButton().text()
            self.status.setText(f'{label}最多可摆 {limit} 枚。换位置请用「移动棋子」。')
            return False
        return True

    def click_square(self, row, col):
        if self.editing:
            tool = self.tools.checkedButton().property('piece')
            if tool == 'move':
                if self.selected is None:
                    if self.board[row][col] != '-':
                        self.selected = row, col
                        self.display.update_board(self.board, {'from_pos': self.selected, 'to_pos': self.selected})
                        self.status.setText('已选棋子，请点目标位置')
                    return
                if self.selected == (row, col):
                    self.clear_selection()
                    return
                r, c = self.selected
                if not self.edit_allowed(self.board[r][c], row, col, moving=True):
                    return
                self.remember(self.edit_history)
                self.board[row][col], self.board[r][c] = self.board[r][c], '-'
                self.status.setText('已移动棋子')
            elif self.board[row][col] != tool:
                if tool != '-' and not self.edit_allowed(tool, row, col):
                    return
                self.remember(self.edit_history)
                self.board[row][col] = tool
                self.status.setText('已擦除棋子' if tool == '-' else '已摆放，可继续点选落点')
            self.clear_selection()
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
                self.remember(self.play_history)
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
