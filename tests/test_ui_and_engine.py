"""Headless Qt rendering and optional installed Pikafish smoke tests."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import queue
import threading
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFontDatabase
from app.chess.context import context
from app.chess.engine import ChessEngine
from app.chess.checker import PositionChecker
from app.chess.message import Message, MessageType
from app.tools.utils import convert_array_to_fen
from app.ui.board_display import BoardDisplay
from app.ui.main_window import MainWindow


class UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # Offscreen Qt lacks the Windows platform's normal font fallback.
        font = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts/msyh.ttc'
        if font.exists():
            QFontDatabase.addApplicationFont(str(font))

    def test_preview_proxy_and_arrow_clear_repaint(self):
        display = BoardDisplay()
        display.resize(430, 550)
        display.update_pieces(PositionChecker.START_RED, uncertain=[(8, 4)])
        self.assertEqual(len(display.board_canvas.pieces), 32)
        self.assertEqual(display.board_canvas.uncertain, [(8, 4)])
        display.update_arrow('a3a4', True)
        self.assertIsNotNone(display.board_canvas.move_arrow)
        display.update_arrow('', True)
        self.assertIsNone(display.board_canvas.move_arrow)
        display.update_board(PositionChecker.START_RED)
        self.assertEqual(display.board_canvas.uncertain, [])
        self.assertFalse(display.grab().isNull())
        display.close()

    def test_full_window_renders_endgame_without_starting_capture(self):
        with patch.object(MainWindow, 'check_platform_change'), patch.object(context, 'save_config'):
            window = MainWindow()
            try:
                self.assertIsNone(window.capture_manager)
                window.is_running = True
                board = [list(row) for row in
                         '---a-k---/-N-----R-/---abc---/--N------/---------/---------/---------/-n--B----/--p-p----/c--K--B--'.split('/')]
                window.ui_message_queue.put(Message(MessageType.CHANGE,
                    '棋盘已识别，请用「轮次」确认谁走', array=board, analysis_token=context.analysis_token))
                window.check_queue()
                self.assertEqual(len(window.board_display.board_canvas.pieces), 15)
                moved = [row[:] for row in board]
                moved[1][7], moved[1][6] = '-', 'R'
                window.ui_message_queue.put(Message(MessageType.MOVE_CODE, 'g8f8', array=moved,
                                                    is_red=True, analysis_token=context.analysis_token))
                window.check_queue()
                canvas = window.board_display.board_canvas
                self.assertIn(('R', 6, 1), canvas.pieces)
                self.assertNotIn(('R', 7, 1), canvas.pieces)
                self.assertEqual(canvas.move_arrow, ((1, 6), (1, 5)))
                self.assertFalse(window.grab().isNull())
                output = os.environ.get('CHESS_HELPER_UI_PREVIEW')
                if output:
                    self.assertTrue(window.grab().save(output))
            finally:
                window.check_timer.stop()
                window.is_running = False
                window.close()
                from app.chess.message_bus import message_bus
                message_bus.set_ui_queue(None)

    def test_manual_points_and_appearance_controls(self):
        with patch.object(MainWindow, 'check_platform_change'), patch.object(context, 'save_config'), \
                patch.object(context, '_engine_params', dict(context.get_engine_params())), \
                patch.object(context, '_board_index', 0):
            window = MainWindow()
            locator = window.manual_positioner
            try:
                self.assertEqual(len(window.skin_actions), 7)
                for index, action in enumerate(window.skin_actions):
                    action.trigger()
                    self.assertEqual(context.board_index, index)
                    self.assertFalse(window.board_display.board_canvas.board_bg.isNull())
                window.on_param_selected('movetime')
                window.on_increase_param()
                self.assertEqual(window.param_label.text(), f"{int(context.get_engine_params()['movetime']) / 1000:g} 秒")
                with patch.object(locator, 'start_mouse_listener'), \
                        patch.object(window.platform_detector, 'find_game_window', return_value=None):
                    from types import SimpleNamespace
                    platform = SimpleNamespace(regions={})
                    locator.context = SimpleNamespace(platform='JJ', get_platform=lambda _: platform,
                                                      save_config=lambda: None)
                    for scale in (1, 1.25, 1.5):
                        window.on_reposition(True)
                        self.assertIsNone(QApplication.activeModalWidget())
                        self.assertFalse(locator.is_positioning)
                        self.assertIn("四角精细校准", window.guide_text.text())
                        window.begin_points.click()
                        self.assertIs(window.board_pages.currentWidget(), window.board_display)
                        self.assertEqual(locator.positioning_coords, [])
                        marker = locator.position_dot
                        for step, (x, y) in enumerate(((60, 60), (460, 60), (465, 510), (55, 510)), 1):
                            self.assertIn(f"{step}/4", window.text_display.text())
                            locator.confirm_position(QPoint(round(x * scale), round(y * scale)))
                        self.assertFalse(marker.isVisible())
                        self.assertIsNone(locator.position_dot)
                        self.assertEqual(len(locator.context.manual_grid), 4)
                        left, top, width, height = locator.context.manual_coords
                        cx, cy = locator.context.manual_grid[0]
                        self.assertAlmostEqual(left + cx * width, round(60 * scale))
                        self.assertAlmostEqual(top + cy * height, round(60 * scale))
                    window.on_reposition()
                    self.assertIn("手动定位", window.guide_text.text())
                    window.begin_points.click()
                    locator.confirm_position(QPoint(10, 10))
                    locator.confirm_position(QPoint(12, 12))
                    self.assertIsNone(locator.position_dot)
                    locator.start_positioning()
                    locator.cancel_positioning()
                    self.assertIsNone(locator.position_dot)
            finally:
                window.close()

    def test_ui_drains_batch_and_rejects_stale_messages(self):
        # Exercise the actual queue handler without starting window detection or capture.
        class Receiver:
            check_queue = MainWindow.check_queue
            def __init__(self):
                self.ui_message_queue = queue.Queue()
                self.is_running = True
                self.board_display = BoardDisplay()
                self.texts = []
            def update_text(self, *args):
                self.texts.append(args[0])
        receiver = Receiver()
        receiver.ui_message_queue.put(Message(MessageType.STATUS, 'stale', analysis_token=-1))
        for i in range(15):
            receiver.ui_message_queue.put(Message(MessageType.STATUS, str(i), analysis_token=context.analysis_token))
        receiver.ui_message_queue.put(Message(MessageType.PIECES, array=PositionChecker.START_RED))
        receiver.check_queue()
        self.assertTrue(receiver.ui_message_queue.empty())
        self.assertNotIn('stale', receiver.texts)
        self.assertEqual(len(receiver.texts), 15)
        self.assertEqual(len(receiver.board_display.board_canvas.pieces), 32)
        receiver.board_display.close()


class InstalledEngineTests(unittest.TestCase):
    def test_real_pikafish_startpos_endgame_and_alternative(self):
        root = Path(__file__).resolve().parents[1]
        executable = root / 'app/Pikafish/src' / ('pikafish.exe' if os.name == 'nt' else 'pikafish')
        if not executable.exists():
            self.skipTest('Pikafish is not installed locally')
        engine = ChessEngine(str(executable), threads=1, hash_size=32)
        try:
            self.assertTrue(engine.start())
            with patch.object(context, 'get_engine_params', return_value={'goParam': 'depth', 'depth': '6'}):
                fen, _ = convert_array_to_fen(PositionChecker.START_RED, True)
                move, _, pvs = engine.get_bestmove(fen, True, use_startpos=False, multipv=2)
                self.assertRegex(move, r'^[a-i][0-9][a-i][0-9]$')
                self.assertGreaterEqual(len(pvs), 2)
                predictions = []
                move, _, _ = engine.get_bestmove('', True, on_prediction=predictions.append)
                self.assertEqual(len(predictions), 1)
                hit = threading.Event()
                timer = threading.Timer(.15, hit.set)
                timer.start()
                response, _, _ = engine.get_bestmove('', True, moves=f'{move} {predictions[0]}',
                                                     ponder_hit=hit)
                self.assertTrue(hit.is_set())
                self.assertRegex(response, r'^[a-i][0-9][a-i][0-9]$')
                # Real screenshot 309, including both elephants and off-center king.
                endgame = '3a1k3/1N5R1/3abc3/2N6/9/9/9/1n2B4/2p1p4/c2K2B2'
                move, fen_string, _ = engine.get_bestmove(endgame, True, use_startpos=False)
                self.assertRegex(move, r'^[a-i][0-9][a-i][0-9]$')
                self.assertTrue(fen_string.endswith(' w - - 0 1'))
        finally:
            engine.quit()


if __name__ == '__main__':
    unittest.main()
