"""Convert a UCI move to display squares and validate it against a known board."""
import re

from app.chess.checker import PositionChecker


def move_squares(move, red_bottom):
    if not isinstance(move, str) or not re.fullmatch('[a-i][0-9][a-i][0-9]', move):
        return None
    squares = []
    for offset in (0, 2):
        col = ord(move[offset]) - ord('a')
        row = 9 - int(move[offset + 1])
        squares.append((row, col) if red_bottom else (9 - row, 8 - col))
    return tuple(squares)


def legal_result(board, src, dst, red_turn, red_bottom=True):
    r, c = src
    y, x = dst
    piece = board[r][c]
    if piece == '-' or piece.isupper() != red_turn or board[y][x].upper() == 'K':
        return None
    checker = PositionChecker()
    after = [row[:] for row in board]
    after[r][c], after[y][x] = '-', piece
    info = {'from_pos': src, 'to_pos': dst, 'piece': piece}
    if (src != dst and checker.is_step_legal(board, after, red_bottom, info)
            and not checker._king_under_attack(after, red_turn, red_bottom)):
        return after
    return None


def setup_error(board):
    checker = PositionChecker()
    for valid, reason in (checker.check_pieces_count(board)[:2],
                          checker.check_pieces_position(board, True)):
        if not valid:
            return reason
    kings = [(r, row.index(p)) for p in ('K', 'k') for r, row in enumerate(board) if p in row]
    (r, c), (y, x) = kings
    if c == x and all(board[i][c] == '-' for i in range(min(r, y) + 1, max(r, y))):
        return '请在将帅之间放入棋子，或调整将帅位置'
    if checker._king_under_attack(board, False, True):
        return '红方先走，起始局面中的黑将不能已被将军'
    return ''
