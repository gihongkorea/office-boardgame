"""
대국 시계 (시간 제한)
=====================
체스·장기 규칙과는 상관없이 '시간'만 담당하는 작은 클래스입니다.

원리
----
시계를 1초마다 깎는 게 아니라, "차례가 시작된 시각"만 기억해 둡니다.
  남은 시간 = 저장된 남은 시간 - (지금 - 차례 시작 시각)
→ 서버가 바빠도 오차가 쌓이지 않고, 필요할 때만 계산하면 됩니다.

time.monotonic()을 쓰는 이유: 컴퓨터 시계를 바꾸거나 서머타임이 와도
거꾸로 가지 않는 '경과 시간 전용' 시계라서입니다.

시간이 실제로 흐르는 곳은 서버뿐이고, 브라우저는 받은 숫자를 화면에서 줄여 보여 줄 뿐입니다.
그래서 브라우저 시계를 조작해도 결과는 바뀌지 않습니다.
"""
import time

# 대기 중에 고를 수 있는 시간 제한 종류
TIME_CONTROLS = {
    "none":    {"label": "제한 없음",                  "short": ""},
    "relaxed": {"label": "여유 · 각자 15분",            "short": "15분",     "base": 900, "inc": 0},
    "normal":  {"label": "보통 · 각자 10분 + 한 수당 5초", "short": "10분+5초", "base": 600, "inc": 5},
    "fast":    {"label": "빠른 · 한 수 30초",           "short": "한 수 30초", "per_move": 30},
}


class GameClock:
    def __init__(self, mode, colors, first):
        tc = TIME_CONTROLS[mode]
        self.mode = mode
        self.per_move = tc.get("per_move")       # 초읽기 방식이면 한 수 제한 시간
        self.inc = tc.get("inc", 0)              # 한 수 둘 때마다 더해 주는 시간
        start = self.per_move or tc["base"]
        self.remaining = {c: float(start) for c in colors}
        self.turn = first
        self.turn_started = time.monotonic()
        self.running = True

    def left(self, color):
        """지금 이 순간 color에게 남은 시간(초)."""
        r = self.remaining[color]
        if self.running and color == self.turn:
            r -= time.monotonic() - self.turn_started
        return r

    def flagged(self):
        """시간이 다 된 쪽의 색 (없으면 None)."""
        if self.running and self.left(self.turn) <= 0:
            return self.turn
        return None

    def switch(self, new_turn):
        """수를 둔 직후: 둔 사람의 시간을 정산하고 상대 시계를 시작."""
        mover = self.turn
        if self.per_move:
            self.remaining[mover] = float(self.per_move)        # 초읽기: 매 수 새로 채움
        else:
            self.remaining[mover] = self.left(mover) + self.inc  # 쓴 만큼 빼고 보너스 더하기
        self.turn = new_turn
        self.turn_started = time.monotonic()

    def restart_turn(self, turn):
        """무르기 뒤: 이미 쓴 시간은 돌려주지 않고, 지금 차례인 사람부터 다시 잰다."""
        self.remaining[self.turn] = max(0.0, self.left(self.turn))
        if self.per_move:
            self.remaining[turn] = float(self.per_move)
        self.turn = turn
        self.turn_started = time.monotonic()

    def stop(self):
        """대국이 끝나면 멈춘다 (남은 시간은 그 순간 값으로 고정)."""
        if self.running:
            self.remaining[self.turn] = max(0.0, self.left(self.turn))
            self.running = False

    def to_client(self):
        return {
            "mode": self.mode,
            "remaining": {c: round(max(0.0, self.left(c)), 2) for c in self.remaining},
            "turn": self.turn,
            "running": self.running,
            "per_move": self.per_move,
        }
