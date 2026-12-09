"""
오목 컴퓨터 상대
================
체스·장기처럼 몇 수 앞까지 다 따지면 오목은 둘 곳(빈칸)이 너무 많아서 금방 느려집니다.
그래서 오목 AI는 보통 '모양 점수'로 판단합니다.

원리
----
빈칸 하나하나에 대해 "여기 두면 어떤 모양이 생기나?"를 네 방향(가로·세로·대각선 2개)으로 봅니다.
    다섯     ●●●●●     → 이김
    열린 사  _●●●●_    → 막을 수 없음 (사실상 이김)
    닫힌 사  ■●●●●_    → 상대가 반드시 막아야 함
    열린 삼  _●●●_     → 다음에 열린 사가 됨
    ...
그 칸의 점수 = 내가 두었을 때 생기는 모양(공격) + 상대가 두었을 때 생기는 모양(수비)
→ 상대의 좋은 자리는 내가 먼저 차지해서 막는 게 좋은 수라는 생각입니다.

난이도
------
  쉬움   : 점수 상위 몇 곳 중에서 대충 고름 (가끔 막아야 할 곳을 놓침)
  보통   : 점수가 가장 높은 칸
  어려움 : 상위 후보마다 '상대가 가장 아프게 받는 수'까지 한 수 더 내다보고 고름
흑일 때 금수 규칙이면 금수 자리는 후보에서 뺍니다.
"""
import random
import time

from omok_rules import SIZE, EMPTY, BLACK, WHITE, COLOR_OF, DIRS, is_forbidden, near_black

FIVE, OPEN4, FOUR, OPEN3, THREE, OPEN2, TWO, ONE = 1_000_000, 50_000, 6_000, 5_000, 400, 300, 30, 10
DOUBLE_THREAT = 40_000          # 사삼·사사·삼삼처럼 위협이 두 개 겹치면 거의 이긴 것
DEFENSE = 0.9                   # 막는 수의 가치 (공격보다 살짝 낮게)


def _in(r, c):
    return 0 <= r < SIZE and 0 <= c < SIZE


def line_score(board, r, c, dr, dc, color, exact5):
    """(r,c)에 color 돌을 둔다고 가정하고, 이 방향에 생기는 모양의 점수."""
    def walk(sign):
        """연이은 내 돌 수, 그 끝이 열렸는지, 한 칸 띄고 이어지는 내 돌 수"""
        n, rr, cc = 0, r + dr * sign, c + dc * sign
        while _in(rr, cc) and board[rr][cc] == color:
            n += 1
            rr, cc = rr + dr * sign, cc + dc * sign
        open_end = _in(rr, cc) and board[rr][cc] == EMPTY
        extra = 0
        if open_end:
            r2, c2 = rr + dr * sign, cc + dc * sign
            while _in(r2, c2) and board[r2][c2] == color:
                extra += 1
                r2, c2 = r2 + dr * sign, c2 + dc * sign
        return n, open_end, extra

    nf, of, ef = walk(1)
    nb, ob, eb = walk(-1)
    cnt = 1 + nf + nb
    if cnt >= 5:
        return 0 if (exact5 and cnt > 5) else FIVE
    opens = of + ob
    best = 0
    if cnt == 4:
        best = OPEN4 if opens == 2 else FOUR if opens == 1 else 0
    elif cnt == 3:
        best = OPEN3 if opens == 2 else THREE if opens == 1 else 0
    elif cnt == 2:
        best = OPEN2 if opens == 2 else TWO if opens == 1 else 0
    elif opens == 2:
        best = ONE
    # 띈 모양: ●●_●● / ●●●_● 는 가운데를 채우면 다섯 → 사 / ●●_● 는 삼
    for extra, side_open in ((ef, of), (eb, ob)):
        if extra and side_open:
            total = cnt + extra
            if total >= 4 and not (exact5 and total > 4):
                best = max(best, FOUR)
            elif total == 3 and opens == 2:
                best = max(best, int(OPEN3 * 0.8))
    return best


def point_score(board, r, c, color, exact5):
    total, threats = 0, 0
    for dr, dc in DIRS:
        s = line_score(board, r, c, dr, dc, color, exact5)
        total += s
        if s >= OPEN3 * 0.8:
            threats += 1
    if threats >= 2 and total < FIVE:
        total += DOUBLE_THREAT
    return total


def candidates(board):
    """돌이 있는 곳 주변 2칸 안의 빈칸만 본다 (멀리 떨어진 곳은 의미가 없음)."""
    stones = [(r, c) for r in range(SIZE) for c in range(SIZE) if board[r][c] != EMPTY]
    if not stones:
        return [(SIZE // 2, SIZE // 2)]
    seen = set()
    for r, c in stones:
        for dr in range(-2, 3):
            for dc in range(-2, 3):
                rr, cc = r + dr, c + dc
                if _in(rr, cc) and board[rr][cc] == EMPTY:
                    seen.add((rr, cc))
    return list(seen)


def can_play(board, r, c, color, renju):
    """흑이고 금수 규칙이면 금수 자리는 못 둔다."""
    if color == BLACK and renju and near_black(board, r, c) >= 4:
        return not is_forbidden(board, r, c)
    return True


def scored_moves(board, me, renju):
    """(점수, 자리) 목록. 점수 = 공격 + 수비."""
    opp = WHITE if me == BLACK else BLACK
    out = []
    for r, c in candidates(board):
        if not can_play(board, r, c, me, renju):
            continue
        attack = point_score(board, r, c, me, renju and me == BLACK)
        # 상대가 거기 둘 수 없는 자리(흑의 금수)라면 막을 필요도 없다
        defend = 0
        if can_play(board, r, c, opp, renju):
            defend = point_score(board, r, c, opp, renju and opp == BLACK)
        out.append((attack + DEFENSE * defend, attack, (r, c)))
    random.shuffle(out)                      # 같은 점수면 매번 다른 곳
    out.sort(key=lambda x: -x[0])
    return out


def choose_move(game, level):
    """서버가 부르는 함수. (None, (r, c)) 를 돌려준다."""
    board = game.board
    me = COLOR_OF[game.turn]
    renju = game.forbid
    moves = scored_moves(board, me, renju)
    if not moves:
        return None, (SIZE // 2, SIZE // 2)

    # 바로 이기는 수가 있으면 (쉬움은 가끔 놓침)
    wins = [m for m in moves if m[1] >= FIVE]
    if wins and (level != "easy" or random.random() < 0.7):
        return None, wins[0][2]

    if level == "easy":
        top = moves[:6] if random.random() < 0.6 else moves[:15]
        return None, random.choice(top)[2]
    if level == "normal":
        return None, moves[0][2]
    return None, look_ahead(game, moves, me, renju)


def look_ahead(game, moves, me, renju, budget=1.5, width=10):
    """어려움: 상위 후보마다 '상대의 최선 응수 점수'를 빼서 비교한다."""
    deadline = time.monotonic() + budget
    opp = WHITE if me == BLACK else BLACK
    best_pos, best_val = moves[0][2], None
    for total, attack, (r, c) in moves[:width]:
        if time.monotonic() > deadline:
            break
        game.board[r][c] = me                         # 잠깐 두어 보고
        try:
            replies = scored_moves(game.board, opp, renju)
            opp_attack = max((m[1] for m in replies), default=0)   # 상대가 만들 수 있는 최고 모양
        finally:
            game.board[r][c] = EMPTY                  # 반드시 되돌린다
        if attack >= FOUR and opp_attack < FIVE:
            opp_attack = 0                            # 내가 사를 만들면 상대는 막기 바빠서 공격할 틈이 없다
        value = total - 0.8 * opp_attack
        if best_val is None or value > best_val:
            best_val, best_pos = value, (r, c)
    return best_pos


def wants_draw(game, ai_color):
    """판이 많이 찼거나, 상대가 위협을 쥐고 있을 때만 무승부를 받아들인다."""
    stones = len(game.history)
    if stones > SIZE * SIZE * 0.6:
        return True
    me = COLOR_OF[ai_color]
    opp = WHITE if me == BLACK else BLACK
    mine = scored_moves(game.board, me, game.forbid)
    theirs = scored_moves(game.board, opp, game.forbid)
    my_attack = max((m[1] for m in mine), default=0)
    their_attack = max((m[1] for m in theirs), default=0)
    return their_attack >= OPEN4 and my_attack < FOUR
