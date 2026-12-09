"""
오목 규칙 엔진
==============
예전에 만든 Gomoku_server.py 의 금수 판정을 그대로 옮겨 오고,
체스·장기와 같은 모양의 함수(move, legal_map, to_client, clone, end)로 감쌌습니다.

판 표현
-------
board[r][c] : 15x15, 값은 EMPTY(0) / BLACK(1) / WHITE(2)
  (금수 판정 코드를 그대로 쓰려고 숫자로 저장하고, 브라우저에 보낼 때만 "b"/"w"로 바꿉니다)

금수 (한국 일반 오목: 삼삼 + 장목, 흑에게만)
--------------------------------------------
'열린 삼'의 정의가 재귀적이라는 점이 핵심입니다.
    열린 삼 = 한 수 더 두면 '열린 사'가 될 수 있는 삼
그런데 그 '한 수 둘 자리'가 흑의 또 다른 금수라면 거기엔 둘 수 없으므로
실제로는 열린 사가 될 수 없습니다 → 삼삼처럼 보여도 금수가 아님 (거짓금수).
    is_forbidden → 열린 삼인가 → 열린 사 될 자리가 금수인가 → (다시 재귀)
무한 재귀를 막기 위해 깊이 제한을 둡니다.
"""

SIZE = 15
EMPTY, BLACK, WHITE = 0, 1, 2
COLOR_OF = {"b": BLACK, "w": WHITE}
NAME_OF = {BLACK: "b", WHITE: "w"}
LETTERS = "ABCDEFGHIJKLMNO"

# 4방향만 검사한다 (→, ↓, ↘, ↗). 반대쪽은 sign=-1 로 함께 처리.
DIRS = [(0, 1), (1, 0), (1, 1), (1, -1)]
MAX_FORBID_DEPTH = 4

RULES = {
    "renju": {"label": "금수 있음 (흑 삼삼·장목 금지)", "short": "금수"},
    "free":  {"label": "자유 오목 (금수 없음)",          "short": "자유"},
}


# ================================================================== 금수 판정
def _in(r, c):
    return 0 <= r < SIZE and 0 <= c < SIZE


def _count_dir(board, r, c, dr, dc):
    """(r,c)의 흑을 포함해 이 축으로 연이은 흑의 개수."""
    n = 1
    for sign in (1, -1):
        rr, cc = r + dr * sign, c + dc * sign
        while _in(rr, cc) and board[rr][cc] == BLACK:
            n += 1
            rr += dr * sign
            cc += dc * sign
    return n


def _run_ends(board, r, c, dr, dc):
    """연이은 흑 구간의 양쪽 '바로 바깥' 좌표 두 개."""
    rr, cc = r, c
    while _in(rr + dr, cc + dc) and board[rr + dr][cc + dc] == BLACK:
        rr += dr
        cc += dc
    front = (rr + dr, cc + dc)
    rr, cc = r, c
    while _in(rr - dr, cc - dc) and board[rr - dr][cc - dc] == BLACK:
        rr -= dr
        cc -= dc
    back = (rr - dr, cc - dc)
    return front, back


def _is_open_four(board, r, c, dr, dc):
    """열린 사 = 양쪽 어디에 두어도 '정확히 5'가 되는 사.
    끝 너머에 흑이 또 있으면 6목(장목)이 되어 흑에게는 승리가 아니다."""
    if _count_dir(board, r, c, dr, dc) != 4:
        return False
    for er, ec in _run_ends(board, r, c, dr, dc):
        if not _in(er, ec) or board[er][ec] != EMPTY:
            return False
        board[er][ec] = BLACK
        exact_five = _count_dir(board, er, ec, dr, dc) == 5
        board[er][ec] = EMPTY
        if not exact_five:
            return False
    return True


def _is_open_three(board, r, c, dr, dc, depth):
    """같은 축의 빈 자리에 한 수 더 두어 열린 사가 되고,
    그 자리가 흑의 금수가 아니어야 진짜 열린 삼이다."""
    for k in range(-4, 5):
        if k == 0:
            continue
        rr, cc = r + dr * k, c + dc * k
        if not _in(rr, cc) or board[rr][cc] != EMPTY:
            continue
        board[rr][cc] = BLACK
        makes_open_four = _is_open_four(board, rr, cc, dr, dc)
        board[rr][cc] = EMPTY
        if not makes_open_four:
            continue
        if depth < MAX_FORBID_DEPTH and is_forbidden(board, rr, cc, depth + 1):
            continue                        # 그 자리가 금수 → 거짓금수
        return True
    return False


def is_forbidden(board, r, c, depth=0):
    """흑에게 금수인가 (삼삼 또는 장목). 판을 잠시 바꿨다가 반드시 되돌린다."""
    if not _in(r, c) or board[r][c] != EMPTY:
        return False
    board[r][c] = BLACK
    try:
        counts = [_count_dir(board, r, c, dr, dc) for dr, dc in DIRS]
        if 5 in counts:                     # 5목은 무엇보다 우선 (승리)
            return False
        if any(n >= 6 for n in counts):     # 장목
            return True
        if depth >= MAX_FORBID_DEPTH:
            return False
        threes = 0
        for dr, dc in DIRS:
            if _is_open_three(board, r, c, dr, dc, depth):
                threes += 1
                if threes >= 2:
                    return True
        return False
    finally:
        board[r][c] = EMPTY


def near_black(board, r, c):
    """거리 4 안의 흑돌 개수 (금수 후보를 빠르게 걸러 내는 용도)."""
    n = 0
    for rr in range(max(0, r - 4), min(SIZE, r + 5)):
        for cc in range(max(0, c - 4), min(SIZE, c + 5)):
            if board[rr][cc] == BLACK:
                n += 1
    return n


def find_forbidden_points(board):
    """판 전체의 흑 금수 자리. 삼삼·장목이 되려면 주변에 흑이 최소 4개는 있어야 하므로 먼저 거른다."""
    out = []
    for r in range(SIZE):
        for c in range(SIZE):
            if board[r][c] == EMPTY and near_black(board, r, c) >= 4 and is_forbidden(board, r, c):
                out.append([r, c])
    return out


# ================================================================== 게임 클래스
class OmokGame:
    game_type = "omok"
    colors = ("b", "w")                     # 흑이 먼저
    color_names = {"b": "흑", "w": "백"}

    def __init__(self, rule="renju"):
        self.rule = rule
        self.board = [[EMPTY] * SIZE for _ in range(SIZE)]
        self.turn = "b"
        self.history = []
        self.last_move = None
        self.result = None
        self.win_line = None
        self._forbidden = None              # 흑 차례일 때만 계산해서 보관

    @property
    def forbid(self):
        return self.rule == "renju"

    def clone(self):
        g = OmokGame.__new__(OmokGame)
        g.rule = self.rule
        g.board = [row[:] for row in self.board]
        g.turn = self.turn
        g.history = list(self.history)
        g.last_move = self.last_move
        g.result = dict(self.result) if self.result else None
        g.win_line = self.win_line
        g._forbidden = self._forbidden
        return g

    # -------------------------------------------------------------- 조회
    def forbidden_points(self):
        if self.result or self.turn != "b" or not self.forbid:
            return []
        if self._forbidden is None:
            self._forbidden = find_forbidden_points(self.board)
        return self._forbidden

    def is_legal(self, r, c):
        if not _in(r, c) or self.board[r][c] != EMPTY:
            return False
        if self.turn == "b" and self.forbid and is_forbidden(self.board, r, c):
            return False
        return True

    def legal_map(self):
        return {}                           # 오목은 '놓을 자리'라서 화면이 빈칸을 직접 판단

    def in_check(self, color=None):
        return False

    # -------------------------------------------------------------- 두기
    def move(self, frm, to, promo=None):
        """frm은 쓰지 않는다 (놓는 게임). to = [r, c]"""
        if self.result:
            return False, "이미 끝난 판이에요."
        r, c = int(to[0]), int(to[1])
        if not _in(r, c):
            return False, "판 밖이에요."
        if self.board[r][c] != EMPTY:
            return False, "이미 돌이 있어요."
        if self.turn == "b" and self.forbid and is_forbidden(self.board, r, c):
            return False, "금수 자리예요 (삼삼 또는 장목)."
        self._do(r, c)
        return True, None

    def _do(self, r, c):
        """검증 없이 바로 두기 (AI 탐색용)."""
        color = COLOR_OF[self.turn]
        self.board[r][c] = color
        self.last_move = [[r, c]]
        self.history.append(f"{self.color_names[self.turn]} {LETTERS[c]}{SIZE - r}")
        line = self.find_win_line(r, c, color)
        if line:
            self.win_line = line
            self.result = {"winner": self.turn, "reason": "다섯 개 완성"}
        elif len(self.history) == SIZE * SIZE:
            self.result = {"winner": None, "reason": "판이 가득 참 (무승부)"}
        self.turn = "w" if self.turn == "b" else "b"
        self._forbidden = None

    def find_win_line(self, r, c, color):
        """방금 둔 돌 주변만 본다. 흑은 정확히 5, 백은 5 이상."""
        for dr, dc in DIRS:
            cells = [[r, c]]
            for sign in (1, -1):
                rr, cc = r + dr * sign, c + dc * sign
                while _in(rr, cc) and self.board[rr][cc] == color:
                    cells.append([rr, cc])
                    rr += dr * sign
                    cc += dc * sign
            exact_needed = color == BLACK and self.forbid
            if len(cells) == 5 or (not exact_needed and len(cells) >= 5):
                cells.sort()
                return cells
        return None

    def end(self, winner, reason):
        self.result = {"winner": winner, "reason": reason}

    # -------------------------------------------------------------- 전송
    def to_client(self):
        return {
            "type": self.game_type,
            "board": [[NAME_OF.get(v) for v in row] for row in self.board],
            "turn": self.turn,
            "check": False,
            "last_move": self.last_move,
            "history": self.history,
            "result": self.result,
            "legal": {},
            "captured": {"b": [], "w": []},
            "can_pass": False,
            "forbidden": self.forbidden_points(),
            "win_line": self.win_line,
            "rule": self.rule,
        }
