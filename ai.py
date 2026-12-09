"""
컴퓨터 상대 (혼자 하기)
========================
규칙 엔진이 "둘 수 있는 수"를 다 알려 주므로, 여기서는 '그중 어느 수가 좋은가'만 고릅니다.

난이도
------
  쉬움   : 둘 수 있는 수 중 아무거나 (잡을 수 있으면 가끔 잡음)
  보통   : 알파베타 탐색, 시간 예산 0.5초, 최대 2수 앞
  어려움 : 알파베타 탐색, 시간 예산 1.5초, 최대 4수 앞 + 잡기 연쇄 확인

핵심 원리
---------
1) 평가 함수 evaluate(): 지금 판이 '두는 쪽'에게 몇 점만큼 유리한가 (기물 점수 + 위치 점수)
2) 네가맥스(negamax) 탐색: "내 점수 = -(상대 입장에서 본 최선의 점수)"
   → 미니맥스를 함수 하나로 짧게 쓴 형태입니다.
3) 알파베타 가지치기: 이미 더 나쁜 게 확실한 가지는 끝까지 보지 않는다
4) 반복 심화 + 시간 예산: 깊이 1, 2, 3 … 순서로 보다가 시간이 되면
   마지막으로 끝까지 본 깊이의 최선 수를 둔다 → 서버가 느려도 항상 제시간에 끝남
"""
import random
import time

from chess_rules import ChessGame

LEVELS = {
    "easy":   {"label": "쉬움"},
    "normal": {"label": "보통",   "budget": 0.5, "max_depth": 2, "quiesce": 0},
    "hard":   {"label": "어려움", "budget": 1.5, "max_depth": 4, "quiesce": 2},
}

MATE = 100000
CHESS_VALUE = {"P": 100, "N": 320, "B": 330, "R": 500, "Q": 900, "K": 0}
JANGGI_VALUE = {"R": 1300, "C": 700, "N": 500, "E": 300, "A": 300, "P": 200, "K": 0}


class OutOfTime(Exception):
    pass


# ------------------------------------------------------------------ 공통 도우미
def is_chess(g):
    return isinstance(g, ChessGame)


def move_to(m):
    return m["to"] if isinstance(m, dict) else m[1]


def move_from(m):
    return m["from"] if isinstance(m, dict) else m[0]


def captured_value(g, m):
    """이 수로 잡는 기물의 점수 (못 잡으면 0)."""
    values = CHESS_VALUE if is_chess(g) else JANGGI_VALUE
    tr, tc = move_to(m)
    target = g.board[tr][tc]
    if target:
        return values[target[1]]
    if isinstance(m, dict) and m.get("ep"):
        return values["P"]
    return 0


def play(g, m):
    """판을 복사해서 수를 둔 결과를 돌려준다 (원본은 그대로)."""
    h = g.clone()
    if is_chess(g):
        h._apply(m, "Q")            # 승진은 퀸으로만 생각 (거의 항상 최선)
    else:
        h._do(*m)
    return h


def ordered_moves(g):
    """좋아 보이는 수부터: 비싼 기물을 싼 기물로 잡는 수 → 나머지.
    순서가 좋을수록 알파베타가 가지를 많이 잘라 낸다."""
    values = CHESS_VALUE if is_chess(g) else JANGGI_VALUE
    moves = list(g.legal_moves())
    random.shuffle(moves)                     # 점수가 같으면 매번 다른 수 → 같은 판만 반복되지 않게

    def key(m):
        victim = captured_value(g, m)
        fr, fc = move_from(m)
        attacker = values[g.board[fr][fc][1]] if victim else 0
        promo = 800 if isinstance(m, dict) and m.get("promo") else 0
        return -(victim * 10 - attacker + promo)
    moves.sort(key=key)
    return moves


# ------------------------------------------------------------------ 평가 함수
def evaluate(g):
    """'지금 둘 차례인 쪽' 입장에서 판의 점수. 양수면 유리."""
    me = g.turn
    score = 0
    if is_chess(g):
        for r in range(8):
            for c in range(8):
                p = g.board[r][c]
                if not p:
                    continue
                kind = p[1]
                v = CHESS_VALUE[kind]
                center = 3.5 - max(abs(3.5 - r), abs(3.5 - c))      # 가운데일수록 큼 (0~3)
                if kind in "NB":
                    v += int(center * 8)
                elif kind == "P":
                    advance = (6 - r) if p[0] == "w" else (r - 1)  # 앞으로 나간 칸 수
                    v += advance * 6 + (10 if 2 <= c <= 5 and advance >= 2 else 0)
                elif kind == "Q":
                    v += int(center * 2)
                score += v if p[0] == me else -v
    else:
        for r in range(10):
            for c in range(9):
                p = g.board[r][c]
                if not p:
                    continue
                kind = p[1]
                v = JANGGI_VALUE[kind]
                if kind == "P":
                    advance = (6 - r) if p[0] == "c" else (r - 3)
                    v += advance * 15
                elif kind in "NRC":
                    v += int((4 - abs(4 - c)) * 4)               # 가운데 줄 쪽이 조금 더 좋음
                score += v if p[0] == me else -v
    return score


def terminal_score(g, ply):
    """끝난 판의 점수. 빨리 이기는 수 / 늦게 지는 수를 고르도록 수 차이를 반영."""
    w = g.result["winner"]
    if w is None:
        return 0
    return MATE - ply if w == g.turn else -(MATE - ply)


# ------------------------------------------------------------------ 탐색
class Searcher:
    def __init__(self, budget, quiesce):
        self.deadline = time.monotonic() + budget
        self.quiesce_depth = quiesce
        self.nodes = 0

    def check_time(self):
        self.nodes += 1
        if time.monotonic() > self.deadline:
            raise OutOfTime

    def negamax(self, g, depth, alpha, beta, ply):
        self.check_time()
        if g.result:
            return terminal_score(g, ply)
        if depth == 0:
            return self.quiesce(g, alpha, beta, self.quiesce_depth)
        moves = ordered_moves(g)
        if not moves:                      # 장기: 둘 곳이 없으면 한수 쉼
            h = g.clone()
            h.pass_turn()
            return -self.negamax(h, depth - 1, -beta, -alpha, ply + 1)
        best = -MATE * 2
        for m in moves:
            score = -self.negamax(play(g, m), depth - 1, -beta, -alpha, ply + 1)
            if score > best:
                best = score
            if best > alpha:
                alpha = best
            if alpha >= beta:              # 가지치기: 상대가 이 길을 허락하지 않음
                break
        return best

    def quiesce(self, g, alpha, beta, qdepth):
        """잡기 연쇄 확인: 깊이 끝에서 '잡았는데 바로 다시 잡히는' 착각을 줄인다."""
        stand = evaluate(g)
        if qdepth <= 0 or stand >= beta:
            return stand
        alpha = max(alpha, stand)
        for m in ordered_moves(g):
            if not captured_value(g, m):
                break                      # 정렬돼 있으니 잡는 수가 끝나면 그만
            self.check_time()
            h = play(g, m)
            score = terminal_score(h, 0) if h.result else -self.quiesce(h, -beta, -alpha, qdepth - 1)
            if score >= beta:
                return score
            alpha = max(alpha, score)
        return alpha


def choose_move(game, level):
    """서버가 부르는 함수. 체스: (from, to, promo) / 장기: (from, to) 또는 "pass" 를 돌려준다."""
    moves = game.legal_moves()
    if not moves:
        return "pass"
    cfg = LEVELS[level]

    if level == "easy":
        captures = [m for m in moves if captured_value(game, m)]
        m = random.choice(captures) if captures and random.random() < 0.5 else random.choice(moves)
        return to_answer(game, m)

    searcher = Searcher(cfg["budget"], cfg["quiesce"])
    root = ordered_moves(game)
    best_move = root[0]
    for depth in range(1, cfg["max_depth"] + 1):
        try:
            alpha, best_here = -MATE * 2, None
            for m in root:
                score = -searcher.negamax(play(game, m), depth - 1, -MATE * 2, -alpha, 1)
                if best_here is None or score > alpha:
                    alpha, best_here = score, m
            best_move = best_here
            root.remove(best_here)                 # 다음 깊이에서는 지난번 최선 수부터 본다
            root.insert(0, best_here)
            if alpha >= MATE - 10:                 # 외통/체크메이트를 찾았으면 더 볼 필요 없음
                break
        except OutOfTime:
            break                                  # 다 못 본 깊이는 버리고 이전 깊이 결과 사용
    return to_answer(game, best_move)


def to_answer(game, m):
    if is_chess(game):
        return m["from"], m["to"], "Q"
    return m[0], m[1]


def wants_draw(game, ai_color):
    """무승부 제안을 받았을 때: 컴퓨터가 확실히 불리(-2.5폰 이하)할 때만 받아들인다."""
    score = evaluate(game)                       # 지금 둘 차례인 쪽 입장 점수
    if game.turn != ai_color:
        score = -score                           # 컴퓨터 입장으로 뒤집기
    return score < -250
