"""QQ/JJ skin regressions from user screenshots; board-only fixtures."""
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2

from app.chess.checker import PositionChecker
from app.chess.grid_recognition import GridClassifier, opening_from_piece_rims, opening_layouts
import numpy as np
from app.chess.piece_recognizer import ChessPieceRecognizer

XS = [45 + i * 89 for i in range(9)]
YS = [47, 138, 227, 316, 405, 494, 583, 672, 761, 850]
SELECTED = '--BAKAB-R/---------/------RC-/P---P-P-P/--P------/------p--/p-p-n---p/----c----/--------r/r-bakab--'


class JJReplayTests(unittest.TestCase):
    def test_opening_layout_can_include_red_move_and_black_reply(self):
        for initial, src, dst, reply_src, reply_dst in (
                (PositionChecker.START_RED, (7,7), (7,4), (0,7), (2,6)),
                (PositionChecker.START_BLACK, (2,7), (2,4), (9,7), (7,6))):
            board = [row[:] for row in initial]
            for (r,c), (y,x) in ((src, dst), (reply_src, reply_dst)):
                board[y][x], board[r][c] = board[r][c], '-'
            probs = {(r,c): {piece: 1.} for r,row in enumerate(board) for c,piece in enumerate(row)}
            self.assertIn(board, list(opening_layouts(probs)))
            probs[reply_dst] = {'-': 1.}
            self.assertNotIn(board, list(opening_layouts(probs)))

    @classmethod
    def setUpClass(cls):
        cls.model = ChessPieceRecognizer('JJ')

    def test_jj_skin_start_and_selected_board(self):
        for name, expected in [('jj_start.png', PositionChecker.START_BLACK),
                               ('jj_selected.png', [list(r) for r in SELECTED.split('/')])]:
            original = cv2.imread(str(Path(__file__).parent / 'fixtures' / name))
            for scale in (1., .8, 1.2):
                with self.subTest(name=name, scale=scale):
                    frame = cv2.resize(original, None, fx=scale, fy=scale)
                    classifier = GridClassifier()
                    for _ in range(2):  # cached and fresh results must agree
                        board, _, uncertain = classifier.recognize(frame, XS, YS, self.model, 'JJ')
                        self.assertFalse(uncertain)
                        self.assertEqual(board, expected)

    def test_blue_endgame_with_rings_and_different_frame_margins(self):
        original = cv2.imread(str(Path(__file__).parent / 'fixtures/jj_blue_endgame.png'))
        expected = 'r-bak-b--/n--Ra----/----c----/p-C-C----/--pN-----/-----R---/P-P-P-p--/N--------/----A----/--B--KB--'
        for image in (original, original[8:-14, 17:-16]):
            for scale in (.8, 1., 1.25, 1.5):
                with self.subTest(shape=image.shape, scale=scale):
                    frame = cv2.resize(image, None, fx=scale, fy=scale)
                    classifier = GridClassifier()
                    board, _, uncertain = classifier.recognize(frame, XS, YS, self.model, 'JJ')
                    self.assertEqual('/'.join(map(''.join, board)), expected)
                    self.assertFalse(uncertain)
                    self.assertTrue(classifier.grid_supported)

    def test_dim_opening_skin(self):
        original = cv2.imread(str(Path(__file__).parent / 'fixtures/jj_start.png'))
        for contrast, offset in ((.6, 40), (.4, 50), (.35, 25)):
            frame = cv2.convertScaleAbs(original, alpha=contrast, beta=offset)
            board, _, uncertain = GridClassifier().recognize(frame, XS, YS, self.model, 'JJ')
            self.assertFalse(uncertain)
            self.assertEqual(board, PositionChecker.START_BLACK)

    def test_cold_start_with_nine_unreadable_glyphs(self):
        frame = cv2.imread(str(Path(__file__).parent / 'fixtures/jj_start.png'))
        classifier = GridClassifier()
        classifier.recognize(frame, XS, YS, self.model, 'JJ')
        image = cv2.resize(frame, (800, round(frame.shape[0]*800/frame.shape[1])),
                           interpolation=cv2.INTER_LANCZOS4)
        xx, yy = classifier.coords
        radius = int(min(np.median(np.diff(xx)), np.median(np.diff(yy))) * .475)
        probs = {pos: cached[2] for pos, cached in classifier.cache.items()}
        for pos in [(0,0), (0,2), (0,3), (0,5), (2,1), (3,4), (6,0), (9,6), (9,7)]:
            probs[pos] = {'-': .45, 'n': .31, 'p': .24}
        def recognize():
            return opening_from_piece_rims(probs, image, classifier.points, radius)
        self.assertEqual(recognize(), PositionChecker.START_BLACK)
        class UnfamiliarSkinModel:
            def recognize_batch(self, tiles):
                if len(tiles) != 180:
                    return [None] * len(tiles)
                results = []
                for pos in np.ndindex(10, 9):
                    scores = probs[pos]
                    label = max(scores, key=scores.get)
                    results.extend([dict(class_name=label, confidence=scores[label], probabilities=scores)] * 2)
                return results

        cold = GridClassifier()
        board, _, uncertain = cold.recognize(frame, XS, YS, UnfamiliarSkinModel(), 'JJ')
        self.assertFalse(uncertain)
        self.assertEqual(board, PositionChecker.START_BLACK)
        self.assertEqual(len(cold.opening_samples), 14)
        # Move an unreadable piece out of its starting square.
        x, y = classifier.points[2, 1]
        cx, cy = classifier.points[1, 1]
        image[y-radius:y+radius, x-radius:x+radius] = image[cy-radius:cy+radius, cx-radius:cx+radius]
        self.assertIsNone(recognize())

    def test_tiny_fit_jitter_keeps_crop_geometry(self):
        frame = cv2.imread(str(Path(__file__).parent / 'fixtures/jj_selected.png'))
        classifier = GridClassifier()
        classifier.recognize(frame, XS, YS, self.model, 'JJ')
        old = classifier.coords
        shifted = ([x + 1 for x in old[0]], [y - 1 for y in old[1]], True)
        with patch('app.chess.grid_recognition.calibrate_grid', return_value=shifted):
            classifier.recognize(frame, XS, YS, self.model, 'JJ')
        self.assertEqual(classifier.coords, old)
        self.assertEqual(classifier.last_report['inferred_squares'], 0)

    def test_full_size_jj_retries_ambiguous_square_without_lowering_threshold(self):
        class Model:
            calls = []

            def recognize_batch(self, crops):
                self.calls.append(len(crops))
                if len(self.calls) == 1:
                    results = [{'class_name': '-', 'confidence': 1.,
                                'probabilities': {'-': 1.}} for _ in crops]
                    results[0] = results[1] = {
                        'class_name': 'R', 'confidence': .55,
                        'probabilities': {'R': .55, '-': .45}}
                    return results
                return [{'class_name': 'R', 'confidence': .99,
                         'probabilities': {'R': .99, '-': .01}} for _ in crops]

        frame = cv2.imread(str(Path(__file__).parent / 'fixtures/jj_start.png'))
        model = Model()
        classifier = GridClassifier()
        board, _, uncertain = classifier.recognize(frame, XS, YS, model, 'JJ')
        self.assertGreater(frame.shape[1], 360)
        self.assertEqual(model.calls, [180, 5])
        self.assertEqual(board[0][0], 'R')
        self.assertFalse(uncertain)
        self.assertEqual(classifier.last_report['refined_squares'], 1)


if __name__ == '__main__':
    unittest.main()
