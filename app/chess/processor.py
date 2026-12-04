"""Single-owner recognition pipeline with cancellable, versioned engine output."""
from dataclasses import dataclass
import queue
import threading
import time

from app.chess.context import context
from app.chess.message import Message, MessageType
from app.chess.message_bus import message_bus
from app.chess.recognizer import ChessRecognizer, RecognitionErrorType
from app.chess.session import Observation
from app.chess.vision_guard import frame_quality, screenshot_to_bgr
from app.tools import utils
from app.tools.log_config import get_logger

logger = get_logger(__name__)


@dataclass
class BoardAnalysisState:
    observation: object = None
    timestamp: int = 0
    preview: object = None
    uncertain: object = None


@dataclass
class PonderSearch:
    anchor: str
    red: bool
    moves: tuple
    hit: threading.Event


class ChessProcess:
    @staticmethod
    def _is_fatal_recognition_error(error_type):
        return error_type not in (RecognitionErrorType.MARKER_MISSING,
                                  RecognitionErrorType.LOW_CONFIDENCE)

    @classmethod
    def from_context(cls, ctx):
        return cls(ctx.get_checker(), ctx.get_engine(), ctx.history, ctx)

    def __init__(self, checker, engine, history, context):
        self.checker, self.engine, self.history, self.context = checker, engine, history, context
        self.recognizer = context.get_recognizer()
        if self.recognizer is None:
            self.recognizer = ChessRecognizer(context)
            context.set_recognizer(self.recognizer)

    def publish(self, kind, content=None, **kwargs):
        message_bus.publish(Message(kind, content, analysis_token=self.context.analysis_token, **kwargs))

    def _process_image(self, img, capture_time=0):
        session = self.context.session
        preview, uncertain_positions = None, None
        try:
            frame = screenshot_to_bgr(img)
            quality, reason = frame_quality(frame)
        except (ValueError, TypeError, AttributeError):
            quality, reason = False, 'format'
        if not quality:
            observation = session.invalidate("截图暂不可用，正在重试（" + reason + "）")
        else:
            selection = session.autoplay_selection
            if selection and session.ready and selection.token == self.context.analysis_token:
                now = time.monotonic()
                if (now < selection.due or
                        (now <= selection.due + 1 and session.capture is not None
                         and selection.matches_frame(session.capture, frame))):
                    return BoardAnalysisState(Observation(True, reason=session.turn_text()), capture_time)
                session.autoplay_selection = None
            coords = self.context.board_coords
            board, _, _, details = self.recognizer.recognize_piece_from_grid(img, coords['x'], coords['y'])
            # Whole-grid detection is for location, not an occlusion classifier.
            unsure = [d for d in details if d.type != RecognitionErrorType.MARKER_MISSING]
            if unsure:
                local_errors = all(d.position[0] >= 0 and d.position[1] >= 0 for d in unsure)
                reason = (f"{len(unsure)}处棋子待确认，正在重新识别" if local_errors else
                          "截图局部信息不足，正在重试")
                report = self.recognizer.grid_classifier.last_report
                if local_errors and report.get('source_cell_pixels', 100) < 28:
                    reason += "（棋盘较小，建议放大游戏窗口）"
                observation = session.invalidate(reason)
                if (local_errors and session.board is None and len(unsure) <= 8 and
                        self.recognizer.grid_classifier.grid_supported):
                    # Preview is visibly provisional and never sent to the engine.
                    preview = [row[:] for row in board]
                    uncertain_positions = [d.position for d in unsure]
                    for row, col in uncertain_positions:
                        preview[row][col] = '-'
            else:
                observation = session.observe(board, self.checker)
                if observation.accepted and hasattr(img, 'left'):
                    session.capture = img
        return BoardAnalysisState(observation, capture_time, preview, uncertain_positions)

    def _clear_advice(self):
        self.publish(MessageType.MOVE_TEXT, '')
        self.publish(MessageType.MOVE_CODE, '', is_red=self.checker.is_red)

    def _invalidate_frame(self, session):
        # A candidate frame invalidates visible advice. Keep a silent UCI
        # ponder alive across the normal transition until both plies are known.
        if session.ponder and not session.ponder.hit.is_set() and not session.invalid_frames:
            self.context.analysis_token += 1
        else:
            self.context.invalidate_analysis()

    def _handle_status(self, state):
        observation, session = state.observation, self.context.session
        if not observation.accepted:
            if session.advice_suspended and session.invalid_frames and session.ponder:
                self.context.invalidate_analysis()
            if not getattr(session, 'advice_suspended', False):
                self._invalidate_frame(session)
                self._clear_advice()
                session.advice_suspended = True
            if state.preview is not None:
                self.publish(MessageType.PIECES, array=state.preview, uncertain=state.uncertain)
            reason = observation.reason
            if getattr(session, 'last_status', None) != reason:
                session.last_status = reason
                self.publish(MessageType.STATUS, reason)
                logger.bind(event="recognition-status").info(reason)
            return
        session.advice_suspended = False
        if session.pending_turn is not None:
            pending_board, ours = session.pending_turn
            session.pending_turn = None
            if pending_board == session.board:
                self.context.invalidate_analysis()
                session.our_turn = ours
                session.anchor_fen, _ = utils.convert_array_to_fen(session.board, self.checker.is_red)
                session.anchor_red = self.checker.is_red if ours else not self.checker.is_red
                session.moves = []
                session.analysis_requested = False
                # The fresh anchor is already the destination position.
                observation.steps = ()
                observation.reason = session.turn_text()
        if observation.changed or observation.recovered:
            self._invalidate_frame(session)
            self._clear_advice()
            self.publish(MessageType.CHANGE, observation.reason,
                         array=session.board, board_session=session, position=session.position_number,
                         step_info=observation.steps[-1] if observation.steps else {})
            session.last_status = observation.reason
            session.analysis_requested = False
        if observation.changed:
            fen, _ = utils.convert_array_to_fen(session.board, self.checker.is_red)
            if session.anchor_fen and observation.steps:
                session.moves.extend(utils.convert_coords_to_move(
                    step['from_pos'], step['to_pos'], self.checker.is_red)
                    for step in observation.steps)
            else:
                session.anchor_fen = fen
                session.anchor_red = (self.checker.is_red if session.our_turn else not self.checker.is_red)
                session.moves = []
        ponder = session.ponder
        if ponder and not ponder.hit.is_set():
            moves = tuple(session.moves)
            anchored = (session.anchor_fen == ponder.anchor and session.anchor_red == ponder.red)
            if anchored and moves == ponder.moves and session.our_turn is True:
                session.analysis_requested = True
                ponder.hit.set()
            elif observation.changed or observation.recovered:
                waiting_for_reply = anchored and moves == ponder.moves[:-1] and session.our_turn is False
                if not waiting_for_reply:
                    self.context.invalidate_analysis()
        if session.our_turn is True and not session.analysis_requested:
            self._request_analysis()

    def confirm_turn(self, ours):
        with self.context.pipeline_lock:
            session = self.context.session
            if not session.ready or session.board is None:
                board = session.candidate if session.candidate is not None else session.board
                if board is None:
                    self.publish(MessageType.STATUS, "尚无可确认的棋盘，请等待棋子显示")
                    return
                session.pending_turn = ([row[:] for row in board], bool(ours))
                self.publish(MessageType.STATUS, "已记录轮次，待同一局面识别稳定后生效")
                return
            session.pending_turn = None
            self.context.invalidate_analysis()
            self._clear_advice()
            session.our_turn = bool(ours)
            session.anchor_fen, _ = utils.convert_array_to_fen(session.board, self.checker.is_red)
            session.anchor_red = self.checker.is_red if ours else not self.checker.is_red
            session.moves = []
            session.analysis_requested = False
            self.publish(MessageType.STATUS, session.turn_text())
            if ours:
                self._request_analysis()

    def _request_analysis(self, alternative=False):
        session = self.context.session
        if not session.ready or session.our_turn is not True or session.board is None:
            self.publish(MessageType.STATUS, "当前不是已确认的我方回合，暂不支招")
            return
        if not self.engine or not self.engine.is_initialized:
            self.publish(MessageType.STATUS, "棋盘已显示；引擎未启动，请停止后重试")
            session.analysis_requested = True
            return
        if alternative or session.ponder:
            self.context.invalidate_analysis()
            self._clear_advice()
        token = self.context.analysis_token
        session.analysis_requested = True
        board = [row[:] for row in session.board]
        is_red = self.checker.is_red
        current_fen, _ = utils.convert_array_to_fen(board, is_red)
        fen = session.anchor_fen or current_fen
        side = session.anchor_red if session.anchor_red is not None else is_red
        moves = ' '.join(session.moves)

        def current():
            return (token == self.context.analysis_token and self.context.session is session
                    and session.ready and session.our_turn is True)

        def callback(msg):
            with self.context.pipeline_lock:
                if current():
                    self.publish(msg.type, msg.content, **msg.kwargs)

        def analyze():
            try:
                prediction = []
                timing = []
                move, _, pvs = self.engine.get_bestmove(
                    fen, side, callback, use_startpos=False, moves=moves,
                    multipv=2 if alternative else 1, is_current=current, on_prediction=prediction.append,
                    on_thinking_time=timing.append)
                with self.context.pipeline_lock:
                    if not current():
                        return
                    if alternative:
                        move = pvs[1] if len(pvs) > 1 else None
                    if not move or len(move) != 4:
                        self.publish(MessageType.STATUS, "没有可用变招" if alternative else
                                     "本次计算未得到着法，可点击变招重试")
                        return
                    text = utils.convert_move_to_chinese(move, board, is_red)
                    if text is None:
                        self.publish(MessageType.STATUS, "引擎着法与当前棋盘不符，请刷新识别")
                        return
                    self.publish(MessageType.MOVE_TEXT, text)
                    self.publish(MessageType.MOVE_CODE, move, array=board, is_red=is_red, thinking=timing[0] if timing else 2.0)
                    self.publish(MessageType.STATUS, "推荐走法：")
                    if prediction and not alternative:
                        self._start_ponder(session, fen, side, move, prediction[0])
            except Exception as exc:
                logger.exception("引擎分析失败")
                with self.context.pipeline_lock:
                    if current():
                        self.publish(MessageType.ERROR, f"引擎计算失败：{exc}")

        self.analysis_thread = threading.Thread(target=analyze, name='chess-analysis', daemon=True)
        self.analysis_thread.start()

    def _start_ponder(self, session, fen, side, move, reply):
        expected = (*session.moves, move, reply)
        search = PonderSearch(fen, side, expected, threading.Event())
        session.ponder = search

        def current():
            return self.context.session is session and session.ponder is search

        def ponder():
            prediction = []
            timing = []
            try:
                following, _, _ = self.engine.get_bestmove(
                    fen, side, use_startpos=False, moves=' '.join(expected),
                    ponder_hit=search.hit, on_prediction=prediction.append, is_current=current,
                    on_thinking_time=timing.append)
            except Exception:
                logger.exception("后台预判中断")
                following = None
            with self.context.pipeline_lock:
                if not current():
                    return
                session.ponder = None
                if not (search.hit.is_set() and session.ready and session.our_turn is True
                        and session.anchor_fen == fen and session.anchor_red == side
                        and tuple(session.moves) == expected):
                    return
                text = (utils.convert_move_to_chinese(following, session.board, self.checker.is_red)
                        if following else None)
                if not text:
                    self._request_analysis()
                    return
                self.publish(MessageType.MOVE_TEXT, text)
                self.publish(MessageType.MOVE_CODE, following, array=session.board, is_red=self.checker.is_red, thinking=timing[0] if timing else 2.0)
                self.publish(MessageType.STATUS, "预判命中，推荐走法：")
                if prediction:
                    self._start_ponder(session, fen, side, following, prediction[0])

        threading.Thread(target=ponder, name='pikafish-ponder', daemon=True).start()

    def request_alternative_move(self):
        with self.context.pipeline_lock:
            self._request_analysis(alternative=True)


def start_process_worker(process_queue, result_queue=None, stop_event=None):
    """One ordered state owner; capture supplies a bounded latest-frame queue."""
    def worker():
        while not (stop_event and stop_event.is_set()):
            try:
                item = process_queue.get(timeout=.2)
            except queue.Empty:
                continue
            try:
                if item == 'STOP':
                    return
                capture_time, screenshot = item
                with context.pipeline_lock:
                    if (stop_event and stop_event.is_set()) or capture_time < context.discard_before_timestamp:
                        continue
                    if context.get_checker() is None:
                        continue
                    proc = ChessProcess.from_context(context)
                    state = proc._process_image(screenshot, capture_time)
                    if not (stop_event and stop_event.is_set()):
                        proc._handle_status(state)
            except Exception:
                logger.exception("当前帧处理失败，将继续识别后续帧")
                with context.pipeline_lock:
                    context.session.invalidate("识别暂时失败，正在重试")
                    context.invalidate_analysis()
                    token = context.analysis_token
                    message_bus.publish(Message(MessageType.MOVE_TEXT, '', analysis_token=token))
                    message_bus.publish(Message(MessageType.MOVE_CODE, '', is_red=True, analysis_token=token))
                    message_bus.publish(Message(MessageType.STATUS, "识别暂时失败，正在重试", analysis_token=token))
            finally:
                process_queue.task_done()

    thread = threading.Thread(target=worker, name='chess-recognition', daemon=True)
    thread.start()
    return [thread]
