"""
체스 규칙 엔진
================
화면(브라우저)과 상관없이 "체스 규칙"만 담당하는 파이썬 모듈입니다.
서버는 이 클래스에게 "이 수 둬도 돼?"라고 묻고, 결과만 브라우저에 보냅니다.

판 표현
-------
board[r][c] : 8x8 2차원 리스트
  - r = 0 은 흑의 맨 뒷줄(8랭크), r = 7 은 백의 맨 뒷줄(1랭크)
  - c = 0 은 a열, c = 7 은 h열
  - 칸 값은 None(빈칸) 또는 "색+기물" 문자열. 예) "wK"=백 킹, "bP"=흑 폰
    기물 글자: K 킹, Q 퀸, R 룩, B 비숍, N 나이트, P 폰

합법수 구하는 원리 (체스 프로그램의 기본 공식)
-----------------------------------------------
1) 기물마다 "움직일 수 있는 모양대로" 후보 수를 만든다 (pseudo-legal move)
2) 그 수를 판 복사본에 실제로 둬 본다
3) 둔 뒤에 내 킹이 공격받고 있으면 그 수는 버린다 (자살수 금지)
→ 이렇게 하면 핀, 체크 피하기 같은 복잡한 규칙이 저절로 해결됩니다.
"""

FILES = "abcdefgh"
KNIGHT_JUMPS = [(-2, -1), (-2, 1), (-1, -2), (-1, 2), (1, -2), (1, 2), (2, -1), (2, 1)]
KING_STEPS = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
ROOK_DIRS = [(-1, 0), (1, 0), (0, -1), (0, 1)]
BISHOP_DIRS = [(-1, -1), (-1, 1), (1, -1), (1, 1)]
START_COUNT = {"P": 8, "N": 2, "B": 2, "R": 2, "Q": 1}


def opp(color):
    return "b" if color == "w" else "w"


def inside(r, c):
    return 0 <= r < 8 and 0 <= c < 8


def sq_name(r, c):
    """(6, 4) -> 'e2' 처럼 사람이 읽는 칸 이름으로 바꾼다."""
    return FILES[c] + str(8 - r)


def is_attacked(board, r, c, by):
    """(r, c) 칸을 by 색 기물이 공격하고 있는가?
    공격하는 쪽에서 찾지 않고, 그 칸에서 '거꾸로' 뻗어 나가며 찾는 게 요령입니다."""
    # 폰: 백 폰은 위(r-1)로 공격하므로, 공격자는 (r+1)줄에 있다
    dr = 1 if by == "w" else -1
    for dc in (-1, 1):
        rr, cc = r + dr, c + dc
        if inside(rr, cc) and board[rr][cc] == by + "P":
            return True
    for dr, dc in KNIGHT_JUMPS:
        rr, cc = r + dr, c + dc
        if inside(rr, cc) and board[rr][cc] == by + "N":
            return True
    for dr, dc in KING_STEPS:
        rr, cc = r + dr, c + dc
        if inside(rr, cc) and board[rr][cc] == by + "K":
            return True
    # 직선(룩/퀸)과 대각선(비숍/퀸): 처음 만나는 기물만 확인
    for dirs, kinds in ((ROOK_DIRS, "RQ"), (BISHOP_DIRS, "BQ")):
        for dr, dc in dirs:
            rr, cc = r + dr, c + dc
            while inside(rr, cc):
                p = board[rr][cc]
                if p:
                    if p[0] == by and p[1] in kinds:
                        return True
                    break
                rr, cc = rr + dr, cc + dc
    return False


def find_king(board, color):
    for r in range(8):
        for c in range(8):
            if board[r][c] == color + "K":
                return r, c
    return None


class ChessGame:
    game_type = "chess"
    colors = ("w", "b")                      # 먼저 두는 쪽이 앞
    color_names = {"w": "백", "b": "흑"}

    def __init__(self):
        back = ["R", "N", "B", "Q", "K", "B", "N", "R"]
        self.board = [[None] * 8 for _ in range(8)]
        for c in range(8):
            self.board[0][c] = "b" + back[c]
            self.board[1][c] = "bP"
            self.board[6][c] = "wP"
            self.board[7][c] = "w" + back[c]
        self.turn = "w"
        self.castling = {"wK": True, "wQ": True, "bK": True, "bQ": True}
        self.ep = None            # 앙파상으로 잡을 수 있는 칸 (r, c)
        self.halfmove = 0         # 50수 규칙용: 폰 이동/잡기 없이 지난 반수
        self.history = []         # 기보 (SAN 표기)
        self.last_move = None
        self.result = None        # {"winner": "w"/"b"/None, "reason": "..."}
        self.repetition = {}
        self._cache = None
        self._record_position()

    # ------------------------------------------------------------------ 복사
    def clone(self):
        """무르기용 스냅샷. deepcopy보다 빠르게 필요한 것만 복사."""
        g = ChessGame.__new__(ChessGame)
        g.board = [row[:] for row in self.board]
        g.turn = self.turn
        g.castling = dict(self.castling)
        g.ep = self.ep
        g.halfmove = self.halfmove
        g.history = list(self.history)
        g.last_move = self.last_move
        g.result = dict(self.result) if self.result else None
        g.repetition = dict(self.repetition)
        g._cache = self._cache          # 같은 국면이니 합법수 목록을 그대로 물려받음
        return g

    @classmethod
    def from_fen(cls, fen):
        """테스트용: FEN 문자열로 국면 만들기."""
        g = cls()
        parts = fen.split()
        g.board = [[None] * 8 for _ in range(8)]
        for r, row in enumerate(parts[0].split("/")):
            c = 0
            for ch in row:
                if ch.isdigit():
                    c += int(ch)
                else:
                    g.board[r][c] = ("w" if ch.isupper() else "b") + ch.upper()
                    c += 1
        g.turn = parts[1]
        g.castling = {"wK": "K" in parts[2], "wQ": "Q" in parts[2],
                      "bK": "k" in parts[2], "bQ": "q" in parts[2]}
        g.ep = None
        if parts[3] != "-":
            g.ep = (8 - int(parts[3][1]), FILES.index(parts[3][0]))
        g.halfmove = int(parts[4]) if len(parts) > 4 else 0
        g.history, g.repetition, g._cache = [], {}, None
        g._record_position()
        return g

    # ------------------------------------------------------- 후보 수 만들기
    def _pseudo_moves(self, r, c):
        b = self.board
        color, kind = b[r][c][0], b[r][c][1]
        moves = []

        def add(tr, tc, **flags):
            moves.append({"from": (r, c), "to": (tr, tc), **flags})

        if kind == "P":
            d = -1 if color == "w" else 1          # 백은 위로, 흑은 아래로
            start_row = 6 if color == "w" else 1
            last_row = 0 if color == "w" else 7
            tr = r + d
            if inside(tr, c) and b[tr][c] is None:
                add(tr, c, promo=(tr == last_row))
                if r == start_row and b[r + 2 * d][c] is None:
                    add(r + 2 * d, c, double=True)
            for dc in (-1, 1):
                tc = c + dc
                if not inside(tr, tc):
                    continue
                target = b[tr][tc]
                if target and target[0] != color:
                    add(tr, tc, promo=(tr == last_row))
                elif self.ep == (tr, tc):
                    add(tr, tc, ep=True)

        elif kind == "N" or kind == "K":
            steps = KNIGHT_JUMPS if kind == "N" else KING_STEPS
            for dr, dc in steps:
                tr, tc = r + dr, c + dc
                if inside(tr, tc) and (b[tr][tc] is None or b[tr][tc][0] != color):
                    add(tr, tc)
            if kind == "K":
                moves += self._castling_moves(r, c, color)

        else:  # B, R, Q : 막힐 때까지 미끄러지는 기물
            dirs = {"B": BISHOP_DIRS, "R": ROOK_DIRS, "Q": ROOK_DIRS + BISHOP_DIRS}[kind]
            for dr, dc in dirs:
                tr, tc = r + dr, c + dc
                while inside(tr, tc):
                    if b[tr][tc] is None:
                        add(tr, tc)
                    else:
                        if b[tr][tc][0] != color:
                            add(tr, tc)
                        break
                    tr, tc = tr + dr, tc + dc
        return moves

    def _castling_moves(self, r, c, color):
        home = 7 if color == "w" else 0
        if (r, c) != (home, 4):
            return []
        b, enemy, out = self.board, opp(color), []
        if is_attacked(b, home, 4, enemy):          # 체크 중에는 캐슬링 불가
            return out
        if (self.castling[color + "K"] and b[home][7] == color + "R"
                and b[home][5] is None and b[home][6] is None
                and not is_attacked(b, home, 5, enemy) and not is_attacked(b, home, 6, enemy)):
            out.append({"from": (r, c), "to": (home, 6), "castle": "K"})
        if (self.castling[color + "Q"] and b[home][0] == color + "R"
                and b[home][1] is None and b[home][2] is None and b[home][3] is None
                and not is_attacked(b, home, 3, enemy) and not is_attacked(b, home, 2, enemy)):
            out.append({"from": (r, c), "to": (home, 2), "castle": "Q"})
        return out

    @staticmethod
    def _board_after(board, m, promo_piece="Q"):
        """판 복사본에 수를 둬 본 결과를 돌려준다 (원본은 그대로)."""
        b = [row[:] for row in board]
        (fr, fc), (tr, tc) = m["from"], m["to"]
        piece = b[fr][fc]
        b[fr][fc] = None
        if m.get("ep"):                       # 앙파상: 옆의 폰을 없앤다
            b[fr][tc] = None
        if m.get("castle") == "K":
            b[fr][5], b[fr][7] = b[fr][7], None
        elif m.get("castle") == "Q":
            b[fr][3], b[fr][0] = b[fr][0], None
        if m.get("promo"):
            piece = piece[0] + promo_piece
        b[tr][tc] = piece
        return b

    # ----------------------------------------------------------- 합법수
    def legal_moves(self):
        if self._cache is not None:
            return self._cache
        moves = []
        for r in range(8):
            for c in range(8):
                p = self.board[r][c]
                if p and p[0] == self.turn:
                    for m in self._pseudo_moves(r, c):
                        after = self._board_after(self.board, m)
                        kr, kc = find_king(after, self.turn)
                        if not is_attacked(after, kr, kc, opp(self.turn)):
                            moves.append(m)
        self._cache = moves
        return moves

    def legal_map(self):
        """브라우저용: {"6,4": [[5,4,0],[4,4,0]], ...}  세 번째 값 1 = 승진 수"""
        out = {}
        if self.result:
            return out
        for m in self.legal_moves():
            key = "%d,%d" % m["from"]
            out.setdefault(key, []).append([m["to"][0], m["to"][1], 1 if m.get("promo") else 0])
        return out

    def in_check(self, color=None):
        color = color or self.turn
        kr, kc = find_king(self.board, color)
        return is_attacked(self.board, kr, kc, opp(color))

    # ----------------------------------------------------------- 수 두기
    def move(self, frm, to, promo=None):
        """서버가 부르는 함수. (성공여부, 오류메시지) 를 돌려준다."""
        if self.result:
            return False, "이미 끝난 대국이에요."
        frm, to = tuple(frm), tuple(to)
        found = [m for m in self.legal_moves() if m["from"] == frm and m["to"] == to]
        if not found:
            return False, "그 수는 둘 수 없어요."
        m = found[0]
        promo = (promo or "Q").upper()
        if m.get("promo") and promo not in "QRBN":
            return False, "승진할 기물을 다시 골라 주세요."
        self._apply(m, promo)
        return True, None

    def _apply(self, m, promo="Q"):
        san = self._san(m, promo)
        (fr, fc), (tr, tc) = m["from"], m["to"]
        piece = self.board[fr][fc]
        captured = self.board[tr][tc] is not None or m.get("ep")

        self.board = self._board_after(self.board, m, promo)

        # 캐슬링 권리: 킹이 움직이거나, 룩이 움직이거나 잡히면 사라진다
        if piece[1] == "K":
            self.castling[piece[0] + "K"] = self.castling[piece[0] + "Q"] = False
        for (rr, cc), key in (((7, 0), "wQ"), ((7, 7), "wK"), ((0, 0), "bQ"), ((0, 7), "bK")):
            if (fr, fc) == (rr, cc) or (tr, tc) == (rr, cc):
                self.castling[key] = False

        self.ep = ((fr + tr) // 2, fc) if m.get("double") else None
        self.halfmove = 0 if (piece[1] == "P" or captured) else self.halfmove + 1
        self.turn = opp(self.turn)
        self.last_move = [[fr, fc], [tr, tc]]
        self._cache = None
        self._record_position()

        # 끝났는지 판정
        no_moves = len(self.legal_moves()) == 0
        if no_moves and self.in_check():
            san += "#"
            self.result = {"winner": opp(self.turn), "reason": "체크메이트"}
        else:
            if self.in_check():
                san += "+"
            if no_moves:
                self.result = {"winner": None, "reason": "스테일메이트 (무승부)"}
            elif self.halfmove >= 100:
                self.result = {"winner": None, "reason": "50수 규칙 (무승부)"}
            elif self.repetition[self._position_key()] >= 3:
                self.result = {"winner": None, "reason": "같은 국면 3회 반복 (무승부)"}
            elif self._insufficient_material():
                self.result = {"winner": None, "reason": "체크메이트 불가능한 기물 (무승부)"}
        self.history.append(san)

    def end(self, winner, reason):
        """기권·합의 무승부 등 서버가 대국을 끝낼 때."""
        self.result = {"winner": winner, "reason": reason}

    # ------------------------------------------------------------ 보조
    def _san(self, m, promo):
        """국제 표준 기보 표기 (예: e4, Nxf3, O-O, e8=Q)"""
        (fr, fc), (tr, tc) = m["from"], m["to"]
        piece = self.board[fr][fc]
        if m.get("castle") == "K":
            return "O-O"
        if m.get("castle") == "Q":
            return "O-O-O"
        capture = self.board[tr][tc] is not None or m.get("ep")
        if piece[1] == "P":
            s = (FILES[fc] + "x" if capture else "") + sq_name(tr, tc)
            return s + ("=" + promo if m.get("promo") else "")
        rivals = [o["from"] for o in self.legal_moves()
                  if o["to"] == (tr, tc) and o["from"] != (fr, fc)
                  and self.board[o["from"][0]][o["from"][1]] == piece]
        dis = ""
        if rivals:
            if all(rc != fc for _, rc in rivals):
                dis = FILES[fc]
            elif all(rr != fr for rr, _ in rivals):
                dis = str(8 - fr)
            else:
                dis = sq_name(fr, fc)
        return piece[1] + dis + ("x" if capture else "") + sq_name(tr, tc)

    def _position_key(self):
        rows = "/".join("".join(p or "--" for p in row) for row in self.board)
        cast = "".join(k for k, v in self.castling.items() if v)
        return f"{rows} {self.turn} {cast} {self.ep}"

    def _record_position(self):
        key = self._position_key()
        self.repetition[key] = self.repetition.get(key, 0) + 1

    def _insufficient_material(self):
        others = [p for row in self.board for p in row if p and p[1] != "K"]
        if not others:
            return True
        return len(others) == 1 and others[0][1] in "BN"

    def captured(self):
        """잡힌 기물 목록: {"w": 백이 잡은 흑 기물들, "b": 흑이 잡은 백 기물들}"""
        out = {"w": [], "b": []}
        for color in "wb":
            alive = {}
            for row in self.board:
                for p in row:
                    if p and p[0] == color:
                        alive[p[1]] = alive.get(p[1], 0) + 1
            for kind in "QRBNP":
                lost = max(0, START_COUNT[kind] - alive.get(kind, 0))
                out[opp(color)] += [color + kind] * lost
        return out

    def to_client(self):
        """브라우저에 보낼 상태 (JSON으로 바꿀 수 있는 값만)."""
        return {
            "type": self.game_type,
            "board": self.board,
            "turn": self.turn,
            "check": (not self.result or self.result["reason"] == "체크메이트") and self.in_check(),
            "last_move": self.last_move,
            "history": self.history,
            "result": self.result,
            "legal": self.legal_map(),
            "captured": self.captured(),
            "can_pass": False,
        }
