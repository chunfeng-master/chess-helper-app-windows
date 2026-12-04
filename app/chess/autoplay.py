"""Play one confirmed recommendation on the foreground Windows game board."""
from dataclasses import dataclass
import random
import time

import cv2
import numpy as np
import mss

from app.chess.play import move_squares, legal_result
from app.chess.vision_guard import screenshot_to_bgr


@dataclass(frozen=True)
class SelectedMove:
    token: int
    move: str
    red_bottom: bool
    handle: int
    points: tuple
    region: tuple
    due: float


class AutoPlayer:
    def __init__(self):
        self.last_played = None
        self.selected = None

    def advance(self, ctx, token, move, red_bottom, thinking, titles):
        """Return True while the same recommendation needs another timer tick."""
        import win32api
        import win32con
        import win32gui

        selected = self.selected
        with ctx.pipeline_lock:
            session = ctx.session
            key = session, session.position_number
            capture = session.capture
            if (token != ctx.analysis_token or not session.ready or session.our_turn is not True
                    or capture is None):
                self.selected = None
                return False
            if selected and (key != self.last_played or token != selected.token
                             or move != selected.move or red_bottom != selected.red_bottom):
                self.selected = selected = None
            if selected is None and key == self.last_played:
                return False
            if selected is None and time.monotonic() < session.position_seen_at + thinking:
                return True
            handle = win32gui.GetForegroundWindow()
            if not handle or win32gui.GetWindowText(handle) not in titles or (selected and handle != selected.handle):
                self.selected = None
                return selected is None
            if selected and time.monotonic() < selected.due:
                return True

            # Consume the selection before checking the destination. A failed
            # check must never replay a source click on an already selected piece.
            self.selected = None
            report = ctx.get_recognizer().grid_classifier.last_report
            squares = move_squares(move, red_bottom)
            if (not squares or not report.get('grid_supported') or report.get('board') != session.board
                    or legal_result(session.board, *squares, red_bottom, red_bottom) is None):
                return False
            region = ctx.regions['board']
            bounds = tuple(region[k] for k in ('left', 'top', 'width', 'height'))
            if bounds != (capture.left, capture.top, capture.width, capture.height):
                return False
            points = []
            for r, c in squares:
                x, y = report['centers'][r][c]
                points.append((capture.left + round(x * capture.width / 800),
                               capture.top + round(y * capture.height / round(capture.height * 800 / capture.width))))
            points = tuple(points)
            if selected and (points != selected.points or bounds != selected.region):
                return False

            def on_game(point):
                window = win32gui.WindowFromPoint(point)
                return window == handle or bool(window and win32gui.IsChild(handle, window))

            if not all(on_game(p) for p in points):
                return selected is None
            with mss.mss() as screen:
                now = screenshot_to_bgr(screen.grab(region))
            difference = cv2.absdiff(screenshot_to_bgr(capture), now)
            # Compare against the latest recognized frame, including selection highlights.
            if np.max(cv2.resize(difference, (18, 20), interpolation=cv2.INTER_AREA)) > 8:
                return selected is None
            point = points[1] if selected else points[0]
            if win32gui.GetForegroundWindow() != handle or not on_game(point):
                return selected is None
            win32api.SetCursorPos(point)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)
            if selected:
                return False
            self.last_played = key
            self.selected = SelectedMove(token, move, red_bottom, handle, points, bounds,
                                         time.monotonic() + random.uniform(0.4, 0.8))
            return True
