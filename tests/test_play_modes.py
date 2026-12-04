import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from app.chess.autoplay import play_recommendation
from app.chess.checker import PositionChecker
from app.chess.play import legal_result, move_squares, setup_error
from app.ui.study import StudyDialog


class PlayTests(unittest.TestCase):
    def test_study_reply_hints_and_setup(self):
        app = QApplication.instance() or QApplication([])
        with patch('app.ui.study.ChessEngine') as factory:
            engine = factory.return_value
            engine.get_bestmove.side_effect = [('a3a4', '', ['c3c4', 'e3e4']), ('a6a5', '', [])]
            study = StudyDialog()
            def wait(action):
                loop = QEventLoop()
                study.analysis_finished.connect(loop.quit)
                action()
                QTimer.singleShot(2000, loop.quit)
                loop.exec()
                study.analysis_finished.disconnect(loop.quit)
            try:
                wait(study.hint.click)
                self.assertIn('、', study.status.text())
                study.click_square(6, 0)
                study.click_square(6, 1)
                self.assertEqual(study.moves, [])
                wait(lambda: study.click_square(5, 0))
                self.assertEqual(study.moves, ['a3a4', 'a6a5'])
                self.assertTrue(study.red)
                self.assertNotIn('None', study.status.text())
                study.undo_button.click()
                self.assertEqual(study.moves, [])
                self.assertEqual(study.board, PositionChecker.START_RED)
                with patch.object(study, 'analyze'):
                    study.click_square(6, 2)
                    study.click_square(5, 2)
                    self.assertEqual(study.moves, ['c3c4'])
                    old_version = study.version
                    study.undo()
                    study.receive(old_version, False, ['a6a5'], '')
                    self.assertTrue(study.red)
                    self.assertEqual(study.board, PositionChecker.START_RED)
                study.toggle_setup()
                study.clear()
                study.undo()
                self.assertEqual(study.board, PositionChecker.START_RED)
                study.clear()
                study.click_square(9, 4)
                study.toggle_setup()
                self.assertTrue(study.editing)
                buttons = {b.property('piece'): b for b in study.tools.buttons()}
                buttons['k'].click()
                study.click_square(0, 3)
                study.display.board_canvas.square_right_clicked.emit(0, 3)
                self.assertEqual(study.board[0][3], '-')
                self.assertTrue(buttons['k'].isChecked())
                study.undo()
                buttons['move'].click()
                study.click_square(0, 3)
                study.click_square(1, 3)
                self.assertEqual(study.board[1][3], 'k')
                study.undo()
                self.assertEqual(study.board[0][3], 'k')
                study.toggle_setup()
                self.assertFalse(study.editing)
            finally:
                study.reject()

    @unittest.skipUnless(os.name == 'nt', 'Windows mouse adapter')
    def test_live_clicks_use_confirmed_geometry_once(self):
        import win32api
        import win32gui
        board = PositionChecker.START_RED
        image = np.full((540, 480, 4), 127, np.uint8)
        shot = SimpleNamespace(left=10, top=20, width=480, height=540, bgra=image.tobytes())
        session = SimpleNamespace(board=board, position_number=1, capture=shot, ready=True, our_turn=True)
        centers = [[(40+90*c, 45+90*r) for c in range(9)] for r in range(10)]
        report = dict(grid_supported=True, board=board, centers=centers)
        ctx = SimpleNamespace(session=session, analysis_token=2, pipeline_lock=threading.Lock(),
                              regions={'board': dict(left=10, top=20, width=480, height=540)},
                              get_recognizer=lambda: SimpleNamespace(grid_classifier=SimpleNamespace(last_report=report)))
        with patch.object(win32gui, 'GetForegroundWindow', return_value=42), \
                patch.object(win32gui, 'GetWindowText', return_value='JJ象棋'), \
                patch.object(win32gui, 'WindowFromPoint', return_value=42), \
                patch.object(win32api, 'SetCursorPos') as cursor, patch.object(win32api, 'mouse_event') as click, \
                patch('app.chess.autoplay.mss.mss') as grabber:
            grabber.return_value.__enter__.return_value.grab.return_value = shot
            key, retry = play_recommendation(ctx, 2, 'a3a4', True, None, ['JJ象棋'])
            self.assertFalse(retry)
            self.assertEqual([c.args[0] for c in cursor.call_args_list], [(34,371), (34,317)])
            play_recommendation(ctx, 2, 'a3a4', True, key, ['JJ象棋'])
            play_recommendation(ctx, 1, 'a3a4', True, None, ['JJ象棋'])
            self.assertEqual(click.call_count, 4)
        self.assertEqual(move_squares('a3a4', False), ((3,8), (4,8)))
