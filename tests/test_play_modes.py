import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import cv2
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from app.chess.autoplay import AutoPlayer, SelectedMove
from app.chess.processor import ChessProcess
from app.chess.session import BoardSession
from app.chess.checker import PositionChecker
from app.chess.engine import thinking_seconds
from app.chess.play import legal_result, move_squares, setup_error
from app.ui.study import StudyDialog


class PlayTests(unittest.TestCase):
    def test_lifted_piece_preserves_position_until_destination_click(self):
        rng = np.random.default_rng(17)
        before = rng.integers(50, 190, (210, 180, 4), dtype=np.uint8)
        lifted = before.copy()
        lifted[102:119, 42:59] = 90
        lifted[96:113, 42:59] = before[102:119, 42:59]
        session = BoardSession()
        session.capture = SimpleNamespace(left=0, top=0, width=180, height=210, bgra=before.tobytes())
        session.board = PositionChecker.START_RED
        session.our_turn = session.ready = True
        selection = SelectedMove(5, 'a3a4', True, 42, ((50,110),(50,90)), (0,0,180,210), 11., 20)
        session.autoplay_selection = selection
        proc = object.__new__(ChessProcess)
        proc.context = SimpleNamespace(session=session, analysis_token=5)
        with patch('app.chess.processor.time.monotonic', return_value=10.9):
            self.assertTrue(proc._process_image(lifted).observation.accepted)
        self.assertTrue(selection.matches_frame(session.capture, lifted[:, :, :3]))
        lifted[79:94, 43:58] = 0
        self.assertFalse(selection.matches_frame(session.capture, lifted[:, :, :3]))

        # A 1.55x sprite raised almost one rank covers the neighboring piece.
        lifted = before.copy()
        sprite = cv2.resize(before[100:121, 40:61], (33, 33))
        mask = np.zeros((33, 33), np.uint8)
        cv2.circle(mask, (16,16), 16, 1, -1)
        lifted[100:121, 40:61] = 90
        lifted[77:110, 34:67][mask.astype(bool)] = sprite[mask.astype(bool)]
        self.assertTrue(selection.matches_frame(session.capture, lifted[:, :, :3]))
        with patch('app.chess.processor.time.monotonic', return_value=11.01):
            self.assertTrue(proc._process_image(lifted).observation.accepted)
        lifted[40:57, 92:109] = 0
        self.assertFalse(selection.matches_frame(session.capture, lifted[:, :, :3]))
        # A different sprite replaces the character and covers the piece above.
        side_move = SelectedMove(5, 'a3b3', True, 42, ((50,110),(70,110)), (0,0,180,210), 11., 20)
        lifted = before.copy()
        lifted[83:120, 39:62] = 20
        self.assertTrue(side_move.matches_frame(session.capture, lifted[:, :, :3]))
        lifted[106:115, 66:75] = 0
        self.assertFalse(side_move.matches_frame(session.capture, lifted[:, :, :3]))

    def test_autoplay_difficulty_uses_search_stability(self):
        def delay(moves):
            return thinking_seconds([f'info depth {i} multipv 1 pv {move}'
                                     for i, move in enumerate(moves, 1)])
        self.assertEqual(delay([]), 2)
        self.assertEqual(delay(['a3a4'] * 5), 1)
        self.assertLess(delay(['a3a4'] + ['c3c4'] * 4), delay(['a3a4'] * 4 + ['c3c4']))
        self.assertEqual(delay(['a3a4', 'c3c4'] * 3), 3)

    def test_setup_limits_and_move_retry(self):
        app = QApplication.instance() or QApplication([])
        with patch('app.ui.study.ChessEngine'):
            study = StudyDialog()
            self.addCleanup(study.reject)
            study.toggle_setup()
            buttons = {b.property('piece'): b for b in study.tools.buttons()}
            for piece, target in [('K', (8, 4)), ('k', (1, 4)), ('R', (4, 4)), ('p', (4, 2))]:
                buttons[piece].click()
                study.click_square(*target)
                self.assertEqual(study.edit_history, [])
                self.assertIn('最多', study.status.text())
            study.clear()
            for piece, target in [('K', (6, 4)), ('a', (1, 3)), ('B', (5, 4)), ('p', (4, 1))]:
                buttons[piece].click()
                study.click_square(*target)
                self.assertEqual(len(study.edit_history), 1)
                self.assertEqual(study.board[target[0]][target[1]], '-')
            buttons['K'].click()
            study.click_square(7, 3)
            buttons['move'].click()
            study.click_square(7, 3)
            study.click_square(6, 3)
            self.assertEqual(study.selected, (7, 3))
            self.assertEqual(len(study.edit_history), 2)
            study.click_square(9, 5)
            self.assertEqual(study.board[9][5], 'K')
            self.assertIsNone(study.selected)
            study.erase_square(9, 5)
            buttons['K'].click()
            study.click_square(8, 4)
            self.assertEqual(study.board[8][4], 'K')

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
        session = SimpleNamespace(board=board, position_number=1, position_seen_at=99, capture=shot, ready=True, our_turn=True)
        centers = [[(40+90*c, 45+90*r) for c in range(9)] for r in range(10)]
        report = dict(grid_supported=True, board=board, centers=centers)
        ctx = SimpleNamespace(session=session, analysis_token=2, pipeline_lock=threading.Lock(),
                              regions={'board': dict(left=10, top=20, width=480, height=540)},
                              get_recognizer=lambda: SimpleNamespace(grid_classifier=SimpleNamespace(last_report=report)))
        with patch.object(win32gui, 'GetForegroundWindow', return_value=42), \
                patch.object(win32gui, 'GetWindowText', return_value='JJ象棋'), \
                patch.object(win32gui, 'WindowFromPoint', return_value=42), \
                patch.object(win32api, 'SetCursorPos') as cursor, patch.object(win32api, 'mouse_event') as click, \
                patch('app.chess.autoplay.mss.mss') as grabber, \
                patch('app.chess.autoplay.time.monotonic') as clock, \
                patch('app.chess.autoplay.random.uniform', return_value=0.3) as delay:
            grabber.return_value.__enter__.return_value.grab.return_value = shot
            player = AutoPlayer()
            def advance():
                return player.advance(ctx, 2, 'a3a4', True, 2, ['JJ象棋'])
            clock.return_value = 100
            self.assertTrue(advance())
            self.assertEqual(click.call_count, 0)
            clock.return_value = 101
            self.assertTrue(advance())
            delay.assert_called_once_with(0.2, 0.4)
            # The screen already shows a bright selection frame, while recognition
            # still has the capture made before the source click.
            marked = image.copy()
            marked[328:375, 1:48] = 255
            marked[336:367, 9:40] = 127
            screen = grabber.return_value.__enter__.return_value
            screen.grab.return_value = marked
            clock.return_value = 101.29
            self.assertTrue(advance())
            self.assertEqual(click.call_count, 2)
            clock.return_value = 101.3
            self.assertFalse(advance())
            self.assertEqual([c.args[0] for c in cursor.call_args_list], [(34,371), (34,317)])
            self.assertFalse(advance())
            self.assertEqual(click.call_count, 4)
            screen.grab.return_value = shot
            session.position_number += 1
            self.assertTrue(advance())
            ctx.analysis_token += 1
            clock.return_value = 105
            self.assertFalse(advance())
            self.assertEqual(click.call_count, 6)
            ctx.analysis_token = 2
            session.position_number += 1
            self.assertTrue(advance())
            with patch.object(win32gui, 'GetForegroundWindow', return_value=99):
                self.assertFalse(advance())
            clock.return_value = 110
            self.assertFalse(advance())
            self.assertEqual(click.call_count, 8)
            session.position_number += 1
            self.assertTrue(advance())
            clock.return_value = 110.31
            # Extra markers at the destination must wait for recognition.
            extras = marked.copy()
            extras[280:310, 10:40] = 0
            screen.grab.return_value = extras
            self.assertTrue(advance())
            self.assertEqual(click.call_count, 10)
            session.capture = SimpleNamespace(**{**vars(shot), 'bgra': extras.tobytes()})
            self.assertFalse(advance())
            self.assertEqual(click.call_count, 12)
        self.assertEqual(move_squares('a3a4', False), ((3,8), (4,8)))
