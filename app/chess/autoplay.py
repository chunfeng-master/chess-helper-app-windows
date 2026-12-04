"""Play one confirmed recommendation on the foreground Windows game board."""
import cv2
import numpy as np
import mss

from app.chess.play import move_squares, legal_result
from app.chess.vision_guard import screenshot_to_bgr


def play_recommendation(ctx, token, move, red_bottom, last_played, titles):
    import win32api
    import win32con
    import win32gui
    with ctx.pipeline_lock:
        session = ctx.session
        key = session, session.position_number
        capture = session.capture
        if (token != ctx.analysis_token or not session.ready or session.our_turn is not True
                or key == last_played or capture is None):
            return last_played, False
        report = ctx.get_recognizer().grid_classifier.last_report
        squares = move_squares(move, red_bottom)
        if (not squares or not report.get('grid_supported') or report.get('board') != session.board
                or legal_result(session.board, *squares, red_bottom, red_bottom) is None):
            return last_played, False
        region = ctx.regions['board']
        if tuple(region[k] for k in ('left', 'top', 'width', 'height')) != (
                capture.left, capture.top, capture.width, capture.height):
            return last_played, False
        handle = win32gui.GetForegroundWindow()
        if not handle or win32gui.GetWindowText(handle) not in titles:
            return last_played, True
        points = []
        for r, c in squares:
            x, y = report['centers'][r][c]
            point = (capture.left + round(x * capture.width / 800),
                     capture.top + round(y * capture.height / round(capture.height * 800 / capture.width)))
            points.append(point)

        def on_game(point):
            window = win32gui.WindowFromPoint(point)
            return window == handle or bool(window and win32gui.IsChild(handle, window))

        if not all(on_game(p) for p in points):
            return last_played, True
        with mss.mss() as screen:
            now = screenshot_to_bgr(screen.grab(region))
        difference = cv2.absdiff(screenshot_to_bgr(capture), now)
        # Compare locally: a single moved piece is tiny relative to the whole board.
        if np.max(cv2.resize(difference, (18, 20), interpolation=cv2.INTER_AREA)) > 8:
            return last_played, True
        for p in points:
            if win32gui.GetForegroundWindow() != handle or not on_game(p):
                break
            win32api.SetCursorPos(p)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)
        return key, False
