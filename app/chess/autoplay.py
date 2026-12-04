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
    cell_size: float

    def matches_frame(self, capture, now):
        center = self.points[0][0] - capture.left, self.points[0][1] - capture.top
        if board_image_matches(capture, now, center, self.cell_size):
            return True
        # Some skins replace the selected glyph entirely. The source, turn and
        # destination were verified before pickup. Check the destination center
        # and all pixels outside the pickup animation against that position.
        before = screenshot_to_bgr(capture)
        if before.shape != now.shape:
            return False
        diff = cv2.absdiff(before, now)
        dx, dy = self.points[1][0] - capture.left, self.points[1][1] - capture.top
        inner = max(2, round(.2 * self.cell_size))
        target = diff[max(0, dy-inner):dy+inner+1, max(0, dx-inner):dx+inner+1]
        if not target.size or target.mean(axis=(0, 1)).max() > 8:
            return False
        x, y = center
        width = round(.83 * self.cell_size)
        diff[max(0, y-round(1.72*self.cell_size)):y+round(.58*self.cell_size)+1,
             max(0, x-width):x+width+1] = 0
        return cv2.resize(diff, (18, 20), interpolation=cv2.INTER_AREA).max() <= 8


def board_image_matches(capture, now, selected_center=None, cell_size=0):
    before = screenshot_to_bgr(capture)
    if before.shape != now.shape:
        return False
    difference = cv2.absdiff(before, now)
    if selected_center is not None:
        # Match the glyph at its new height before excluding the lifted sprite.
        x, y = selected_center
        radius = round(cell_size * .52)
        inner = max(2, round(cell_size * .20))
        rows = slice(max(0, y-inner), y+inner+1)
        cols = slice(max(0, x-inner), x+inner+1)
        core = difference[rows, cols]
        sprite_x, sprite_y = x, y
        sprite_radius = radius
        if core.size and core.mean(axis=(0, 1)).max() > 8:
            template = before[rows, cols]
            if template.std(axis=(0, 1)).max() < 8:
                return False
            # Away-side skins can raise AND enlarge the piece. Match the glyph,
            # then exclude only its observed footprint, including any overlap.
            left = max(0, x - round(.58 * cell_size))
            top = max(0, y - round(1.35 * cell_size))
            search = now[top:y+round(.48*cell_size)+1, left:x+round(.58*cell_size)+1]
            best_score = -1.
            for scale in (1., 1.12, 1.25, 1.4, 1.55, 1.7):
                glyph = cv2.resize(template, None, fx=scale, fy=scale)
                h, w = glyph.shape[:2]
                if h > search.shape[0] or w > search.shape[1]:
                    continue
                scores = cv2.matchTemplate(search, glyph, cv2.TM_CCOEFF_NORMED)
                _, score, _, (dx, dy) = cv2.minMaxLoc(scores)
                if score > best_score:
                    best_score = score
                    sprite_x, sprite_y = left + dx + w//2, top + dy + h//2
                    sprite_radius = round(radius * scale)
            if best_score < .79:
                return False
        difference[max(0, y-radius):y+radius+1, max(0, x-radius):x+radius+1] = 0
        cv2.circle(difference, (sprite_x, sprite_y), sprite_radius + 2, (0, 0, 0), -1)
    return np.max(cv2.resize(difference, (18, 20), interpolation=cv2.INTER_AREA)) <= 8


class AutoPlayer:
    def __init__(self):
        self.last_played = None
        self.selected = None
        self.notice = None

    def advance(self, ctx, token, move, red_bottom, thinking, titles):
        """Return True while the same recommendation needs another timer tick."""
        import win32api
        import win32con
        import win32gui

        selected = self.selected
        self.notice = '选子后局面或窗口发生变化，请核对棋盘并手动完成这一步。' if selected else None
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
            if selected and (bounds != selected.region or any(
                    abs(a - b) > 2 for p, q in zip(points, selected.points) for a, b in zip(p, q))):
                return False

            def on_game(point):
                window = win32gui.WindowFromPoint(point)
                return window == handle or bool(window and win32gui.IsChild(handle, window))

            if not all(on_game(p) for p in points):
                return selected is None
            with mss.mss() as screen:
                now = screenshot_to_bgr(screen.grab(region))
            cell_size = report.get('source_cell_pixels', min(capture.width / 9, capture.height / 10))
            matches = selected.matches_frame(capture, now) if selected else board_image_matches(capture, now)
            if not matches:
                if selected and time.monotonic() < selected.due + 1.0:
                    # Allow a fresh recognized frame to catch up with other visual effects.
                    self.selected = selected
                    return True
                if selected:
                    self.notice = '已选子，但落点画面仍未确认，请手动完成这一步。'
                return selected is None
            point = points[1] if selected else points[0]
            if win32gui.GetForegroundWindow() != handle or not on_game(point):
                return selected is None
            win32api.SetCursorPos(point)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0)
            try:
                # Some game clients poll input once per rendered frame.
                time.sleep(.035)
            finally:
                win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)
            if selected:
                self.notice = None
                session.autoplay_selection = None
                return False
            self.last_played = key
            self.selected = SelectedMove(token, move, red_bottom, handle, points, bounds,
                                         time.monotonic() + random.uniform(0.2, 0.4), cell_size)
            session.autoplay_selection = self.selected
            return True
