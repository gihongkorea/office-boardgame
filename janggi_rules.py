"""
장기 규칙 엔진
================
체스 엔진(chess_rules.py)과 "똑같은 모양의 함수"를 갖도록 만들었습니다.
  move(), legal_map(), to_client(), clone(), end()
그래서 서버는 지금 체스인지 장기인지 신경 쓰지 않고 똑같이 부를 수 있어요.
(이렇게 겉모양을 맞추는 걸 '인터페이스를 통일한다'고 합니다)

판 표현
-------
board[r][c] : 10줄 x 9칸 (장기는 칸이 아니라 '선이 만나는 점'에 둡니다)
  - r = 0~3  : 한(漢, 빨강) 진영 (위쪽)
  - r = 6~9  : 초(楚, 파랑) 진영 (아래쪽)
  - 값 예) "cR" = 초 차, "hC" = 한 포
    기물 글자: K 궁(장), A 사, R 차, C 포, N 마, E 상, P 졸/병

궁성(宮城) 대각선
-----------------
궁성 안에는 X자 선이 있어서 궁·사·차·포·졸이 대각선으로도 움직일 수 있어요.
diag_rays() 함수가 "지금 위치에서 대각선으로 뻗은 선"을 돌려줍니다.
"""

ORTHO = [(-1, 0), (1, 0), (0, -1), (0, 1)]
DIAG = [(-1, -1), (-1, 1), (1, -1), (1, 1)]
ROWS, COLS = 10, 9

KOR_NAME = {"K": "장", "A": "사", "R": "차", "C": "포", "N": "마", "E": "상", "P": "졸"}
SCORE = {"R": 13, "C": 7, "N": 5, "E": 3, "A": 3, "P": 2, "K": 0}
START_COUNT = {"R": 2, "C": 2, "N": 2, "E": 2, "A": 2, "P": 5}
HAN_BONUS = 1.5            # 덤: 나중에 두는 한에게 1.5점

# 차림: 각자 자기 쪽에서 봤을 때 왼쪽부터 마/상 배치
SETUPS = {
    "마상상마": "NEEN",   # 안상
    "상마마상": "ENNE",   # 바깥상
    "마상마상": "NENE",
    "상마상마": "ENEN",
}


def opp(color):
    return "h" if color == "c" else "c"


def inside(r, c):
    return 0 <= r < ROWS and 0 <= c < COLS


def in_palace(r, c):
    return 3 <= c <= 5 and (0 <= r <= 2 or 7 <= r <= 9)


def diag_rays(r, c):
    """궁성 안에서 (r,c)로부터 대각선으로 이어진 점들의 목록들.
    - 모서리에 있으면: [중앙, 반대쪽 모서리] 한 줄
    - 중앙에 있으면: 네 모서리로 가는 짧은 줄 네 개
    - 변의 가운데(대각선 없음)나 궁성 밖이면: 빈 리스트"""
    if not in_palace(r, c):
        return []
    cr, cc = (1, 4) if r <= 2 else (8, 4)
    dr, dc = r - cr, c - cc
    if (dr, dc) == (0, 0):
        return [[(cr + a, cc + b)] for a, b in DIAG]
    if abs(dr) == 1 and abs(dc) == 1:
        return [[(cr, cc), (cr - dr, cc - dc)]]
    return []


def piece_moves(board, r, c):
    """(r,c)에 있는 기물이 '모양상' 갈 수 있는 점들. (자기 궁이 위험해지는지는 아직 안 봄)"""
    p = board[r][c]
    color, kind = p[0], p[1]
    out = []

    def can_land(tr, tc):
        return inside(tr, tc) and (board[tr][tc] is None or board[tr][tc][0] != color)

    if kind in "KA":                        # 궁·사: 궁성 안에서 한 칸
        for dr, dc in ORTHO:
            tr, tc = r + dr, c + dc
            if in_palace(tr, tc) and can_land(tr, tc):
                out.append((tr, tc))
        for ray in diag_rays(r, c):
            tr, tc = ray[0]
            if can_land(tr, tc):
                out.append((tr, tc))

    elif kind == "R":                       # 차: 직선으로 쭉 + 궁성 대각선
        lines = []
        for dr, dc in ORTHO:
            line, tr, tc = [], r + dr, c + dc
            while inside(tr, tc):
                line.append((tr, tc))
                tr, tc = tr + dr, tc + dc
            lines.append(line)
        lines += diag_rays(r, c)
        for line in lines:
            for tr, tc in line:
                if board[tr][tc] is None:
                    out.append((tr, tc))
                else:
                    if board[tr][tc][0] != color:
                        out.append((tr, tc))
                    break

    elif kind == "C":                       # 포: 반드시 하나를 넘어야 함, 포끼리는 못 넘고 못 잡음
        lines = []
        for dr, dc in ORTHO:
            line, tr, tc = [], r + dr, c + dc
            while inside(tr, tc):
                line.append((tr, tc))
                tr, tc = tr + dr, tc + dc
            lines.append(line)
        lines += diag_rays(r, c)
        for line in lines:
            jumped = False
            for tr, tc in line:
                q = board[tr][tc]
                if not jumped:
                    if q is not None:
                        if q[1] == "C":         # 포는 포를 넘을 수 없다
                            break
                        jumped = True           # 다리(넘을 기물) 발견
                else:
                    if q is None:
                        out.append((tr, tc))
                    else:
                        if q[0] != color and q[1] != "C":
                            out.append((tr, tc))
                        break

    elif kind == "N":                       # 마: 직선 1칸 + 대각선 1칸 (첫 칸이 막히면 못 감 = 멱)
        for dr, dc in ORTHO:
            mr, mc = r + dr, c + dc
            if not inside(mr, mc) or board[mr][mc] is not None:
                continue
            for side in (-1, 1):
                tr, tc = (mr + dr, mc + side) if dr else (mr + side, mc + dc)
                if can_land(tr, tc):
                    out.append((tr, tc))

    elif kind == "E":                       # 상: 직선 1칸 + 대각선 2칸 (중간 두 점이 비어야 함)
        for dr, dc in ORTHO:
            m1 = (r + dr, c + dc)
            if not inside(*m1) or board[m1[0]][m1[1]] is not None:
                continue
            for side in (-1, 1):
                ddr, ddc = (dr, side) if dr else (side, dc)
                m2 = (m1[0] + ddr, m1[1] + ddc)
                if not inside(*m2) or board[m2[0]][m2[1]] is not None:
                    continue
                tr, tc = m2[0] + ddr, m2[1] + ddc
                if can_land(tr, tc):
                    out.append((tr, tc))

    elif kind == "P":                       # 졸/병: 앞·옆 한 칸, 적 궁성에선 앞쪽 대각선도
        fwd = -1 if color == "c" else 1
        for dr, dc in ((fwd, 0), (0, -1), (0, 1)):
            if can_land(r + dr, c + dc):
                out.append((r + dr, c + dc))
        for ray in diag_rays(r, c):
            tr, tc = ray[0]
            if tr == r + fwd and can_land(tr, tc):
                out.append((tr, tc))
    return out


def find_general(board, color):
    for r in range(ROWS):
        for c in range(COLS):
            if board[r][c] == color + "K":
                return r, c
    return None


def is_attacked(board, r, c, by):
    """by 색의 어떤 기물이든 (r,c)로 갈 수 있으면 공격받는 중."""
    for rr in range(ROWS):
        for cc in range(COLS):
            p = board[rr][cc]
            if p and p[0] == by and (r, c) in piece_moves(board, rr, cc):
                return True
    return False


class JanggiGame:
    game_type = "janggi"
    colors = ("c", "h")                      # 초가 먼저 둔다
    color_names = {"c": "초", "h": "한"}

    def __init__(self, setup_cho="마상상마", setup_han="마상상마"):
        self.setups = {"c": setup_cho, "h": setup_han}
        b = [[None] * COLS for _ in range(ROWS)]
        for color, back, gen, cannon, pawn in (("h", 0, 1, 2, 3), ("c", 9, 8, 7, 6)):
            for col in (0, 8):
                b[back][col] = color + "R"
            for col in (3, 5):
                b[back][col] = color + "A"
            b[gen][4] = color + "K"
            for col in (1, 7):
                b[cannon][col] = color + "C"
            for col in (0, 2, 4, 6, 8):
                b[pawn][col] = color + "P"
            # 차림: 자기 기준 왼쪽부터. 한은 판 위에서 아래를 보고 있으니 열 순서가 반대
            cols = [1, 2, 6, 7] if color == "c" else [7, 6, 2, 1]
            for col, kind in zip(cols, SETUPS[self.setups[color]]):
                b[back][col] = color + kind
        self.board = b
        self.turn = "c"
        self.history = []
        self.last_move = None
        self.result = None
        self.passes_in_row = 0
        self._cache = None

    def clone(self):
        g = JanggiGame.__new__(JanggiGame)
        g.setups = dict(self.setups)
        g.board = [row[:] for row in self.board]
        g.turn = self.turn
        g.history = list(self.history)
        g.last_move = self.last_move
        g.result = dict(self.result) if self.result else None
        g.passes_in_row = self.passes_in_row
        g._cache = self._cache          # 같은 국면이니 합법수 목록을 그대로 물려받음
        return g

    # ----------------------------------------------------------- 합법수
    def legal_moves(self):
        if self._cache is not None:
            return self._cache
        moves = []
        for r in range(ROWS):
            for c in range(COLS):
                p = self.board[r][c]
                if not (p and p[0] == self.turn):
                    continue
                for to in piece_moves(self.board, r, c):
                    after = [row[:] for row in self.board]
                    after[to[0]][to[1]], after[r][c] = p, None
                    gr, gc = find_general(after, self.turn)
                    if not is_attacked(after, gr, gc, opp(self.turn)):
                        moves.append(((r, c), to))
        self._cache = moves
        return moves

    def legal_map(self):
        out = {}
        if self.result:
            return out
        for (fr, fc), (tr, tc) in self.legal_moves():
            out.setdefault("%d,%d" % (fr, fc), []).append([tr, tc, 0])
        return out

    def in_check(self, color=None):
        color = color or self.turn
        gr, gc = find_general(self.board, color)
        return is_attacked(self.board, gr, gc, opp(color))

    # ----------------------------------------------------------- 수 두기
    def move(self, frm, to, promo=None):
        if self.result:
            return False, "이미 끝난 대국이에요."
        frm, to = tuple(frm), tuple(to)
        if (frm, to) not in self.legal_moves():
            return False, "그 수는 둘 수 없어요."
        self._do(frm, to)
        return True, None

    def _do(self, frm, to):
        """검증 없이 바로 두기 (AI 탐색용 · move()가 검증한 뒤 부름)."""
        (fr, fc), (tr, tc) = frm, to
        piece = self.board[fr][fc]
        self.board[tr][tc], self.board[fr][fc] = piece, None
        note = self._notation(piece, frm, to)
        self.passes_in_row = 0
        self._after_turn([[fr, fc], [tr, tc]], note)

    def pass_turn(self):
        """한수 쉼: 장군을 받고 있을 때는 쉴 수 없어요."""
        if self.result:
            return False, "이미 끝난 대국이에요."
        if self.in_check():
            return False, "장군을 받은 상태에서는 쉴 수 없어요."
        self.passes_in_row += 1
        self._after_turn(None, self.color_names[self.turn] + " 한수 쉼")
        if self.passes_in_row >= 2 and not self.result:   # 둘 다 쉬면 점수로 판정
            self.end_by_score("양쪽 모두 한수 쉼")
        return True, None

    def _after_turn(self, last_move, note):
        self.turn = opp(self.turn)
        self.last_move = last_move
        self._cache = None
        if self.in_check():
            if not self.legal_moves():
                note += " 외통"
                self.result = {"winner": opp(self.turn), "reason": "외통 (장군을 피할 수 없음)"}
            else:
                note += " 장군"
        self.history.append(note)

    def end(self, winner, reason):
        self.result = {"winner": winner, "reason": reason}

    def end_by_score(self, why):
        s = self.score()
        winner = "c" if s["c"] > s["h"] else "h"     # 덤 1.5 때문에 비길 수 없음
        self.result = {"winner": winner,
                       "reason": f"{why} → 점수 판정 (초 {s['c']} : 한 {s['h']})"}

    # ------------------------------------------------------------ 보조
    def _notation(self, piece, frm, to):
        """한국식 기보: 행(위에서부터 1~9,0) + 열(왼쪽부터 1~9) + 기물 + 도착점
        예) 79졸78  → 7행 9열의 졸이 7행 8열로"""
        name = KOR_NAME[piece[1]]
        if piece == "hP":
            name = "병"
        f = f"{(frm[0] + 1) % 10}{frm[1] + 1}"
        t = f"{(to[0] + 1) % 10}{to[1] + 1}"
        return f"{f}{name}{t}"

    def score(self):
        s = {"c": 0.0, "h": HAN_BONUS}
        for row in self.board:
            for p in row:
                if p:
                    s[p[0]] += SCORE[p[1]]
        return s

    def captured(self):
        """{"c": 초가 잡은 한 기물들, "h": 한이 잡은 초 기물들}"""
        out = {"c": [], "h": []}
        for color in "ch":
            alive = {}
            for row in self.board:
                for p in row:
                    if p and p[0] == color:
                        alive[p[1]] = alive.get(p[1], 0) + 1
            for kind in "RCNEAP":
                out[opp(color)] += [color + kind] * max(0, START_COUNT[kind] - alive.get(kind, 0))
        return out

    def to_client(self):
        return {
            "type": self.game_type,
            "board": self.board,
            "turn": self.turn,
            "check": (not self.result or "외통" in self.result["reason"]) and self.in_check(),
            "last_move": self.last_move,
            "history": self.history,
            "result": self.result,
            "legal": self.legal_map(),
            "captured": self.captured(),
            "can_pass": not self.result and not self.in_check(),
            "score": self.score(),
            "setups": self.setups,
        }
