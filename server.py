"""
사무실 보드게임 서버 (체스 · 장기)
====================================
실행:  python server.py            → http://내PC의IP:5000 로 동료들이 접속
옵션:  python server.py --port 8000
       GAME_PASSWORD=비밀번호  (환경변수) → 접속할 때 비밀번호를 물어봄 (외부 공개용)

전체 구조 (오목 · 카멜업과 같은 원리)
-------------------------------------
  [브라우저 A] ─┐                       ┌─ chess_rules.py  (체스 규칙)
  [브라우저 B] ─┼─ WebSocket ─ server.py ┤
  [브라우저 C] ─┘    (Socket.IO)         └─ janggi_rules.py (장기 규칙)

1) 브라우저는 "이 말을 여기로 옮길래요" 같은 '요청'만 보낸다 (socket.emit)
2) 서버가 규칙 엔진에 물어보고, 맞으면 판을 바꾼다
3) 바뀐 상태 전체를 그 방 사람 모두에게 다시 보낸다 (브로드캐스트)
→ 진짜 판은 서버에만 있으므로, 브라우저를 조작해도 반칙을 할 수 없습니다.
"""
import os
import sys
import time
import uuid
import random
import socket
import argparse
import threading
import webbrowser
from collections import deque
from functools import wraps

from flask import Flask, send_from_directory, request
from flask_socketio import SocketIO, emit, join_room, leave_room

from chess_rules import ChessGame
from janggi_rules import JanggiGame, SETUPS
from clock import GameClock, TIME_CONTROLS
import ai
import omok_ai
from omok_rules import OmokGame, RULES as OMOK_RULES


def resource_path(rel):
    """PyInstaller로 만든 EXE 안에서도 static 폴더를 찾게 해 주는 함수."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


app = Flask(__name__, static_folder=resource_path("static"), static_url_path="/static")
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", uuid.uuid4().hex)
# async_mode="threading": 추가 설치 없이 돌아가고 EXE로 묶기도 쉬운 방식
socketio = SocketIO(app, async_mode="threading", cors_allowed_origins="*",
                    ping_interval=20, ping_timeout=40)

PASSWORD = os.environ.get("GAME_PASSWORD", "")
GAMES = {"chess": ChessGame, "janggi": JanggiGame, "omok": OmokGame}
GAME_NAMES = {"chess": "체스", "janggi": "장기", "omok": "오목"}
MAX_ROOMS = 40
OFFLINE_GRACE = 90          # 새로고침·잠깐 끊김은 90초까지 자리 유지
CLAIM_AFTER = 60            # 대국 중 상대가 60초 넘게 끊기면 승리 선언 가능
AI = "AI"                   # 컴퓨터가 앉은 자리에는 사람 token 대신 이 표시를 넣는다
ai_gate = threading.Semaphore(1)   # AI 계산은 한 번에 하나만 (다른 대국이 느려지지 않게)
CHAT_BURST, CHAT_REFILL = 4, 1.0   # 채팅: 4마디까지 연달아, 이후 1초에 1마디씩 (토큰 버킷)

lock = threading.RLock()    # 여러 요청이 동시에 와도 상태가 꼬이지 않게
users = {}                  # token -> {"uid","nick","sid","room","online","offline_since","last_chat"}
sid_token = {}              # 소켓 연결 id -> token
rooms = {}                  # room_id -> Room
lobby_chat = deque(maxlen=60)
match_queue = {g: [] for g in GAMES}   # 빠른 대전 대기열: 게임 종류 -> [token, ...] (먼저 온 순서)


# ====================================================================== 방
class Room:
    def __init__(self, rid, name, game_type):
        self.id = rid
        self.name = name
        self.game_type = game_type
        self.colors = GAMES[game_type].colors
        self.seats = {c: None for c in self.colors}     # 색 -> token
        self.setups = {"c": "마상상마", "h": "마상상마"}   # 장기 차림
        self.status = "waiting"                          # waiting / playing / finished
        self.undo_stack = []                             # 무르기용 이전 판 스냅샷
        self.offer = None                                # {"kind": "draw"/"undo", "from": 색}
        self.chat = deque(maxlen=100)
        self.members = set()                             # 방에 있는 token (선수+관전)
        self.empty_since = None
        self.time_control = "none"                       # 시간 제한 종류 (clock.py)
        self.clock = None                                # 대국 중일 때만 GameClock
        self.ai_level = None                             # 혼자 하기 방이면 "easy"/"normal"/"hard"
        self.omok_rule = "renju"                         # 오목: renju(금수 있음) / free(자유)
        self.ai_thinking = False
        self.game = self.new_game()

    def new_game(self):
        if self.game_type == "janggi":
            return JanggiGame(self.setups["c"], self.setups["h"])
        if self.game_type == "omok":
            return OmokGame(self.omok_rule)
        return ChessGame()

    def color_of(self, token):
        for c, t in self.seats.items():
            if t == token:
                return c
        return None

    def online_members(self):
        return [t for t in self.members if users.get(t, {}).get("online")]

    def public(self):
        """이 방 사람들에게 보낼 상태. token(비밀 열쇠)은 절대 보내지 않고 uid만 보낸다."""
        seats = {}
        for c, t in self.seats.items():
            u = users.get(t)
            if t == AI:
                seats[c] = {"uid": "ai", "nick": seat_nick(self, t), "online": True, "ai": True}
            else:
                seats[c] = {"uid": u["uid"], "nick": u["nick"], "online": u["online"]} if u else None
        seated = set(self.seats.values())
        spectators = [users[t]["nick"] for t in self.members
                      if t not in seated and users.get(t, {}).get("online")]
        return {
            "id": self.id, "name": self.name, "game_type": self.game_type,
            "game_name": GAME_NAMES[self.game_type], "status": self.status,
            "colors": list(self.colors), "color_names": GAMES[self.game_type].color_names,
            "seats": seats, "spectators": spectators, "offer": self.offer,
            "undo_count": len(self.undo_stack),
            "setup_options": list(SETUPS) if self.game_type == "janggi" else [],
            "time_control": self.time_control,
            "time_options": [[k, v["label"]] for k, v in TIME_CONTROLS.items()],
            "clock": self.clock.to_client() if self.clock else None,
            "ai_level": self.ai_level,
            "ai_levels": [[k, v["label"]] for k, v in ai.LEVELS.items()],
            "ai_thinking": self.ai_thinking,
            "omok_rule": self.omok_rule,
            "omok_rules": [[k, v["label"]] for k, v in OMOK_RULES.items()],
            "game": self.game.to_client(),
        }

    def lobby_info(self):
        return {
            "id": self.id, "name": self.name, "game_type": self.game_type,
            "game_name": GAME_NAMES[self.game_type], "status": self.status,
            "players": [seat_nick(self, t) for t in self.seats.values()],
            "solo": bool(self.ai_level),
            "watchers": len(self.online_members()),
            "time_short": TIME_CONTROLS[self.time_control]["short"],
            "rule_short": OMOK_RULES[self.omok_rule]["short"] if self.game_type == "omok" else "",
        }


# ====================================================================== 보조 함수
def seat_nick(room, t):
    if t == AI:
        return f"🤖 컴퓨터 ({ai.LEVELS[room.ai_level]['label']})"
    return users[t]["nick"] if t in users else None


def now_hm():
    return time.strftime("%H:%M")


def lobby_state():
    online = [u["nick"] for u in users.values() if u["online"]]
    return {"rooms": [r.lobby_info() for r in rooms.values()], "online": online,
            "queue": {g: len(q) for g, q in match_queue.items()}}


def push_lobby():
    socketio.emit("lobby", lobby_state())


def push_room(room):
    socketio.emit("room_state", room.public(), to=room.id)


def system_msg(room, text):
    msg = {"nick": "", "text": text, "time": now_hm(), "system": True}
    if room is None:
        lobby_chat.append(msg)
        socketio.emit("chat", {"scope": "lobby", **msg}, to="lobby")
    else:
        room.chat.append(msg)
        socketio.emit("chat", {"scope": "room", **msg}, to=room.id)


def notify(text):
    """요청한 사람에게만 짧은 알림."""
    emit("notice", {"text": text})


def current_user():
    token = sid_token.get(request.sid)
    return (token, users[token]) if token in users else (None, None)


def need_user(fn):
    """로그인(hello)한 사람의 요청만 처리하는 데코레이터. 잠금(lock)도 여기서 건다."""
    @wraps(fn)
    def wrapper(data=None):
        with lock:
            token, user = current_user()
            if not user:
                emit("need_hello")
                return
            try:
                return fn(token, user, data or {})
            except (KeyError, TypeError, ValueError, IndexError) as e:
                notify("요청을 처리하지 못했어요: %s" % e)
    return wrapper


def clean_text(s, limit):
    return str(s or "").replace("\n", " ").strip()[:limit]


def enter_room(token, user, room):
    """요청한 사람이 아니어도(빠른 대전 상대) 쓸 수 있게 sid로 직접 방에 넣는다."""
    remove_from_queue(token)
    leave_current_room(token, user, announce=True)
    user["room"] = room.id
    room.members.add(token)
    room.empty_since = None
    sid = user.get("sid")
    if sid:
        socketio.server.leave_room(sid, "lobby", namespace="/")
        socketio.server.enter_room(sid, room.id, namespace="/")
        socketio.emit("joined", {"room_id": room.id}, to=sid)
        socketio.emit("chat_history", {"scope": "room", "messages": list(room.chat)}, to=sid)
    system_msg(room, f"{user['nick']}님이 들어왔어요.")
    push_room(room)
    push_lobby()


def leave_current_room(token, user, announce=True):
    room = rooms.get(user.get("room"))
    user["room"] = None
    if not room:
        return
    color = room.color_of(token)
    if color and room.status == "playing":          # 대국 중에 나가면 기권
        loser = GAMES[room.game_type].color_names[color]
        winner = [c for c in room.colors if c != color][0]
        room.game.end(winner, f"{loser} 기권 (방을 나감)")
        finish_if_over(room)
    if color:
        room.seats[color] = None
    room.members.discard(token)
    if user.get("sid"):
        socketio.server.leave_room(user["sid"], room.id, namespace="/")
    if not room.members:                            # 마지막 사람이 나갔으면 방을 바로 지운다
        rooms.pop(room.id, None)
        return
    if announce:
        system_msg(room, f"{user['nick']}님이 나갔어요.")
    if not room.online_members():                   # 남은 사람이 모두 끊김(새로고침 등) → 90초 유예
        room.empty_since = time.time()
    push_room(room)


def finish_if_over(room):
    r = room.game.result
    if r and room.status == "playing":
        room.status = "finished"
        if room.clock:
            room.clock.stop()
        names = GAMES[room.game_type].color_names
        who = f"{names[r['winner']]} 승리" if r["winner"] else "무승부"
        system_msg(room, f"대국 종료 — {who} ({r['reason']})")
        push_lobby()


# ====================================================================== 페이지
@app.route("/")
def index():
    return send_from_directory(resource_path("static"), "index.html")


@app.route("/health")
def health():
    return {"ok": True, "rooms": len(rooms), "users": sum(u["online"] for u in users.values())}


# ====================================================================== 접속 / 로그인
@socketio.on("hello")
def on_hello(data):
    data = data or {}
    with lock:
        if PASSWORD and data.get("password") != PASSWORD:
            emit("auth_required", {"wrong": bool(data.get("password"))})
            return
        nick = clean_text(data.get("nick"), 12) or "손님%03d" % (len(users) + 1)
        token = data.get("token")
        if token not in users:                                  # 처음 온 사람
            token = uuid.uuid4().hex
            users[token] = {"uid": uuid.uuid4().hex[:8], "room": None, "last_chat": 0}
        user = users[token]
        old_sid = user.get("sid")
        if old_sid and old_sid != request.sid:                  # 다른 탭에서 접속 중이면 이전 연결 정리
            sid_token.pop(old_sid, None)
        user.update(nick=nick, sid=request.sid, online=True, offline_since=None)
        sid_token[request.sid] = token
        emit("welcome", {"token": token, "uid": user["uid"], "nick": nick})

        room = rooms.get(user.get("room"))
        if room and token in room.members:                      # 새로고침 → 원래 방으로 복귀
            join_room(room.id)
            room.empty_since = None
            emit("joined", {"room_id": room.id})
            emit("chat_history", {"scope": "room", "messages": list(room.chat)})
            push_room(room)
        else:
            user["room"] = None
            join_room("lobby")
            emit("chat_history", {"scope": "lobby", "messages": list(lobby_chat)})
        push_lobby()


@socketio.on("disconnect")
def on_disconnect(*_):
    with lock:
        token = sid_token.pop(request.sid, None)
        user = users.get(token)
        if not user or user.get("sid") != request.sid:
            return
        user.update(online=False, offline_since=time.time(), sid=None)
        remove_from_queue(token)
        room = rooms.get(user.get("room"))
        if room:
            if not room.online_members():
                room.empty_since = time.time()
            push_room(room)
        push_lobby()


# ====================================================================== 대기실
@socketio.on("create_room")
@need_user
def on_create_room(token, user, data):
    game_type = data.get("game_type")
    if game_type not in GAMES:
        return notify("게임 종류를 골라 주세요.")
    if len(rooms) >= MAX_ROOMS:
        return notify("방이 너무 많아요. 빈 방을 이용해 주세요.")
    name = clean_text(data.get("name"), 20) or f"{user['nick']}의 {GAME_NAMES[game_type]}"
    solo = data.get("level") in ai.LEVELS
    if solo and not clean_text(data.get("name"), 20):
        name = f"{user['nick']}의 {GAME_NAMES[game_type]} 연습"
    room = Room(uuid.uuid4().hex[:6], name, game_type)
    rooms[room.id] = room
    room.seats[room.colors[0]] = token          # 만든 사람은 먼저 두는 쪽 자리에 앉힘
    if solo:                                     # 혼자 하기: 상대 자리에 컴퓨터
        room.ai_level = data["level"]
        room.seats[room.colors[1]] = AI
    enter_room(token, user, room)


@socketio.on("join_room")
@need_user
def on_join_room(token, user, data):
    room = rooms.get(data.get("room_id"))
    if not room:
        return notify("없어진 방이에요.")
    if user.get("room") == room.id:
        return push_room(room)
    enter_room(token, user, room)


@socketio.on("leave_room")
@need_user
def on_leave_room(token, user, data):
    leave_current_room(token, user)
    join_room("lobby")
    emit("left")
    emit("chat_history", {"scope": "lobby", "messages": list(lobby_chat)})
    push_lobby()


# ====================================================================== 자리 / 시작
def my_room(user):
    room = rooms.get(user.get("room"))
    if not room:
        raise ValueError("방에 들어가 있지 않아요")
    return room


@socketio.on("sit")
@need_user
def on_sit(token, user, data):
    room = my_room(user)
    color = data.get("color")
    if room.status == "playing":
        return notify("대국 중에는 자리를 바꿀 수 없어요.")
    if color not in room.seats:
        return
    old = room.color_of(token)
    if room.seats[color] == AI and old:          # 혼자 하기: 컴퓨터와 색 바꾸기
        room.seats[old], room.seats[color] = AI, token
        if room.game_type == "janggi":
            room.setups = {"c": room.setups["h"], "h": room.setups["c"]}
            room.game = room.new_game()
        push_room(room)
        return push_lobby()
    if room.seats[color] not in (None, token):
        return notify("이미 다른 사람이 앉아 있어요.")
    if old:
        room.seats[old] = None
    room.seats[color] = token
    push_room(room)
    push_lobby()


@socketio.on("stand")
@need_user
def on_stand(token, user, data):
    room = my_room(user)
    if room.status == "playing":
        return notify("대국 중에는 일어날 수 없어요. 기권을 이용해 주세요.")
    color = room.color_of(token)
    if color:
        room.seats[color] = None
    push_room(room)
    push_lobby()


@socketio.on("set_setup")
@need_user
def on_set_setup(token, user, data):
    room = my_room(user)
    color = room.color_of(token)
    setup = data.get("setup")
    if room.game_type != "janggi" or not color or setup not in SETUPS or room.status == "playing":
        return
    room.setups[color] = setup
    room.game = room.new_game()                 # 시작 전 미리보기 판도 새 차림으로
    push_room(room)


@socketio.on("set_time")
@need_user
def on_set_time(token, user, data):
    room = my_room(user)
    mode = data.get("mode")
    if mode not in TIME_CONTROLS or room.status == "playing" or not room.color_of(token):
        return
    if mode != room.time_control:
        room.time_control = mode
        system_msg(room, f"{user['nick']}님이 시간 제한을 '{TIME_CONTROLS[mode]['label']}'(으)로 바꿨어요.")
        push_room(room)
        push_lobby()


@socketio.on("set_ai_level")
@need_user
def on_set_ai_level(token, user, data):
    room = my_room(user)
    level = data.get("level")
    if not room.ai_level or level not in ai.LEVELS or room.status == "playing" or not room.color_of(token):
        return
    room.ai_level = level
    push_room(room)
    push_lobby()


@socketio.on("set_rule")
@need_user
def on_set_rule(token, user, data):
    room = my_room(user)
    rule = data.get("rule")
    if room.game_type != "omok" or rule not in OMOK_RULES or room.status == "playing" or not room.color_of(token):
        return
    if rule != room.omok_rule:
        room.omok_rule = rule
        room.game = room.new_game()
        system_msg(room, f"{user['nick']}님이 규칙을 '{OMOK_RULES[rule]['label']}'(으)로 바꿨어요.")
        push_room(room)
        push_lobby()


@socketio.on("start")
@need_user
def on_start(token, user, data):
    room = my_room(user)
    if room.status == "playing" or not room.color_of(token):
        return
    if None in room.seats.values():
        return notify("상대가 앉아야 시작할 수 있어요.")
    start_game(room)


def start_game(room):
    room.game = room.new_game()
    room.status, room.undo_stack, room.offer = "playing", [], None
    room.clock = (GameClock(room.time_control, room.colors, room.game.turn)
                  if room.time_control != "none" else None)
    names = room.game.color_names
    first, second = room.colors
    system_msg(room, f"대국 시작! {names[first]} {seat_nick(room, room.seats[first])} vs "
                     f"{names[second]} {seat_nick(room, room.seats[second])}")
    maybe_ai_turn(room)
    push_room(room)
    push_lobby()


@socketio.on("rematch")
@need_user
def on_rematch(token, user, data):
    """한 판 더: 색을 바꿔서 다시 대기 상태로."""
    room = my_room(user)
    if room.status != "finished" or not room.color_of(token):
        return
    a, b = room.colors
    room.seats[a], room.seats[b] = room.seats[b], room.seats[a]
    if room.game_type == "janggi":
        room.setups = {"c": room.setups["h"], "h": room.setups["c"]}
    room.status, room.undo_stack, room.offer = "waiting", [], None
    room.clock = None
    room.game = room.new_game()
    system_msg(room, "색을 바꿔서 새 판을 준비했어요. '대국 시작'을 눌러 주세요.")
    push_room(room)
    push_lobby()


# ====================================================================== 대국
def playing_color(token, user):
    room = my_room(user)
    color = room.color_of(token)
    if room.status != "playing" or not color:
        raise ValueError("대국 중인 선수만 할 수 있어요")
    return room, color


@socketio.on("move")
@need_user
def on_move(token, user, data):
    room, color = playing_color(token, user)
    if room.game.turn != color:
        return notify("상대 차례예요.")
    if check_timeout(room):
        return
    frm = None if room.game_type == "omok" else [int(x) for x in data["from"]][:2]
    to = [int(x) for x in data["to"]][:2]
    snapshot = room.game.clone()                 # 무르기를 위해 두기 전 판을 저장
    ok, err = room.game.move(frm, to, data.get("promo"))
    if not ok:
        return notify(err)
    after_turn(room, snapshot)


@socketio.on("pass")
@need_user
def on_pass(token, user, data):
    room, color = playing_color(token, user)
    if room.game_type != "janggi" or room.game.turn != color or check_timeout(room):
        return
    snapshot = room.game.clone()
    ok, err = room.game.pass_turn()
    if not ok:
        return notify(err)
    after_turn(room, snapshot)


def after_turn(room, snapshot):
    """수를 두거나 한수 쉼을 한 뒤 공통 처리: 무르기 저장, 시계 넘기기, 종료 확인."""
    room.undo_stack.append(snapshot)
    room.offer = None
    if room.clock and not room.game.result:
        room.clock.switch(room.game.turn)
    finish_if_over(room)
    maybe_ai_turn(room)
    push_room(room)


# ====================================================================== 컴퓨터 차례
def maybe_ai_turn(room):
    """지금 차례가 컴퓨터면 백그라운드에서 생각을 시작시킨다."""
    if room.status == "playing" and room.seats.get(room.game.turn) == AI and not room.ai_thinking:
        room.ai_thinking = True
        socketio.start_background_task(ai_worker, room.id, room.game, len(room.game.history))


def ai_worker(room_id, game_ref, ply):
    """① 판을 복사해 들고 ② 전체 잠금(lock) 밖에서 생각하고 ③ 그 사이 판이 바뀌지 않았으면 둔다.
    생각하는 동안에도 다른 사람들의 요청은 계속 처리된다."""
    started = time.monotonic()
    try:
        with ai_gate:                                   # AI 계산은 줄을 서서 하나씩
            with lock:
                room = rooms.get(room_id)
                if not still_valid(room, game_ref, ply):
                    return
                snapshot, level = game_ref.clone(), room.ai_level
            brain = omok_ai if snapshot.game_type == "omok" else ai
            answer = brain.choose_move(snapshot, level)  # ← 오래 걸리는 부분 (잠금 밖)
        socketio.sleep(max(0.0, 0.6 - (time.monotonic() - started)))   # 너무 빨리 두면 어색해서
        with lock:
            room = rooms.get(room_id)
            if not still_valid(room, game_ref, ply):    # 그새 무르기·기권 등으로 판이 바뀌었으면 버림
                return
            room.ai_thinking = False
            if check_timeout(room):
                return
            before = room.game.clone()
            if answer == "pass":
                ok, _ = room.game.pass_turn()
            else:
                ok, _ = room.game.move(*answer)
            if ok:
                after_turn(room, before)
            else:
                push_room(room)
    finally:
        with lock:
            room = rooms.get(room_id)
            if room and room.game is game_ref and len(game_ref.history) == ply:
                room.ai_thinking = False                # 실패했을 때 '생각 중'이 남지 않게


def still_valid(room, game_ref, ply):
    return (room is not None and room.status == "playing" and room.game is game_ref
            and len(game_ref.history) == ply and room.seats.get(game_ref.turn) == AI)


def check_timeout(room):
    """시간이 다 됐으면 대국을 끝내고 True. 두는 순간과 백그라운드 감시 양쪽에서 부른다."""
    if room.status != "playing" or not room.clock:
        return False
    loser = room.clock.flagged()
    if not loser:
        return False
    names = room.game.color_names
    winner = [c for c in room.colors if c != loser][0]
    if room.game_type == "chess" and not has_mating_material(room.game, winner):
        room.game.end(None, f"{names[loser]} 시간 초과 — 상대가 체크메이트할 기물이 없어 무승부")
    else:
        room.game.end(winner, f"{names[loser]} 시간 초과")
    finish_if_over(room)
    push_room(room)
    return True


def has_mating_material(game, color):
    """체스 규칙: 시간 초과라도 이긴 쪽에 킹만 남았으면 무승부."""
    return any(p and p[0] == color and p[1] != "K" for row in game.board for p in row)


@socketio.on("resign")
@need_user
def on_resign(token, user, data):
    room, color = playing_color(token, user)
    names = room.game.color_names
    winner = [c for c in room.colors if c != color][0]
    room.game.end(winner, f"{names[color]} 기권")
    finish_if_over(room)
    push_room(room)


@socketio.on("claim")
@need_user
def on_claim(token, user, data):
    """상대가 1분 넘게 접속이 끊겨 있으면 승리를 선언할 수 있다."""
    room, color = playing_color(token, user)
    other = [c for c in room.colors if c != color][0]
    if room.seats[other] == AI:
        return notify("컴퓨터는 언제나 접속해 있어요.")
    ou = users.get(room.seats[other])
    if ou and ou["online"]:
        return notify("상대가 접속해 있어요.")
    since = ou.get("offline_since") if ou else None
    waited = time.time() - since if since else 999
    if waited < CLAIM_AFTER:
        return notify(f"{int(CLAIM_AFTER - waited)}초만 더 기다려 주세요. 새로고침 중일 수 있어요.")
    room.game.end(color, f"{room.game.color_names[other]} 접속 끊김")
    finish_if_over(room)
    push_room(room)


@socketio.on("offer")
@need_user
def on_offer(token, user, data):
    room, color = playing_color(token, user)
    kind = data.get("kind")
    if kind not in ("draw", "undo"):
        return
    if kind == "undo" and not undo_plies(room, color):
        return notify("무를 수가 없어요.")
    other = [c for c in room.colors if c != color][0]
    if room.seats[other] == AI:                  # 컴퓨터 상대: 바로 대답
        return ai_answer_offer(room, kind, color)
    room.offer = {"kind": kind, "from": color}
    label = "무승부" if kind == "draw" else "무르기"
    system_msg(room, f"{user['nick']}님이 {label}를 요청했어요.")
    push_room(room)


def ai_answer_offer(room, kind, requester):
    """연습용이니 무르기는 언제나 받아 주고, 무승부는 컴퓨터가 불리할 때만 받는다."""
    ai_color = [c for c in room.colors if c != requester][0]
    if kind == "draw":
        brain = omok_ai if room.game_type == "omok" else ai
        if brain.wants_draw(room.game, ai_color):
            room.game.end(None, "합의 무승부")
            finish_if_over(room)
        else:
            system_msg(room, "🤖 컴퓨터가 무승부를 거절했어요. 아직 해볼 만하대요!")
        return push_room(room)
    do_undo(room, requester)
    push_room(room)


def do_undo(room, requester):
    plies = undo_plies(room, requester)
    if not plies:
        return
    for _ in range(plies - 1):
        room.undo_stack.pop()
    room.game = room.undo_stack.pop()
    room.ai_thinking = False                     # 생각 중이던 컴퓨터의 답은 버려진다
    if room.clock:
        room.clock.restart_turn(room.game.turn)
    system_msg(room, f"무르기 — {plies}수 되돌렸어요.")
    maybe_ai_turn(room)


def undo_plies(room, requester):
    """무르기 요청자의 '마지막 내 수'까지 되돌리려면 몇 수를 빼야 하나?
    방금 내가 뒀으면 1수, 상대가 이미 응수했으면 2수."""
    plies = 1 if room.game.turn != requester else 2
    return plies if len(room.undo_stack) >= plies else 0


@socketio.on("respond")
@need_user
def on_respond(token, user, data):
    room, color = playing_color(token, user)
    offer = room.offer
    if not offer or offer["from"] == color:
        return
    room.offer = None
    if not data.get("accept"):
        system_msg(room, f"{user['nick']}님이 요청을 거절했어요.")
    elif offer["kind"] == "draw":
        room.game.end(None, "합의 무승부")
        finish_if_over(room)
    else:
        do_undo(room, offer["from"])
    push_room(room)


@socketio.on("cancel_offer")
@need_user
def on_cancel_offer(token, user, data):
    room = my_room(user)
    if room.offer and room.offer["from"] == room.color_of(token):
        room.offer = None
        push_room(room)


# ====================================================================== 채팅
@socketio.on("chat")
@need_user
def on_chat(token, user, data):
    text = clean_text(data.get("text"), 200)
    if not text:
        return
    if not chat_allowed(user):
        return notify("너무 빨라요. 잠시 후 다시 보내 주세요.")
    msg = {"nick": user["nick"], "uid": user["uid"], "text": text, "time": now_hm(), "system": False}
    room = rooms.get(user.get("room"))
    if room:
        room.chat.append(msg)
        socketio.emit("chat", {"scope": "room", **msg}, to=room.id)
    else:
        lobby_chat.append(msg)
        socketio.emit("chat", {"scope": "lobby", **msg}, to="lobby")


def chat_allowed(user):
    """토큰 버킷: 토큰을 4개까지 모아 두고 1초마다 1개씩 채운다.
    평소엔 몇 마디 연달아 말할 수 있고, 계속 도배하면 막힌다."""
    now = time.monotonic()
    tokens, last = user.get("chat_bucket", (CHAT_BURST, now))
    tokens = min(CHAT_BURST, tokens + (now - last) / CHAT_REFILL)
    if tokens < 1:
        user["chat_bucket"] = (tokens, now)
        return False
    user["chat_bucket"] = (tokens - 1, now)
    return True


# ====================================================================== 빠른 대전
@socketio.on("quick_match")
@need_user
def on_quick_match(token, user, data):
    game_type = data.get("game_type")
    if game_type not in GAMES:
        return
    if user.get("room"):
        return notify("방에서 나온 뒤에 빠른 대전을 눌러 주세요.")
    remove_from_queue(token, quiet=True)
    match_queue[game_type].append(token)
    user["queue"] = game_type
    run_matchmaking(game_type)


@socketio.on("cancel_match")
@need_user
def on_cancel_match(token, user, data):
    remove_from_queue(token)


def remove_from_queue(token, quiet=False):
    user = users.get(token)
    gt = user.get("queue") if user else None
    if not gt:
        return
    if token in match_queue[gt]:
        match_queue[gt].remove(token)
    user["queue"] = None
    if not quiet:
        if user.get("sid"):
            socketio.emit("queue_status", None, to=user["sid"])
        push_lobby()


def run_matchmaking(game_type):
    """같은 게임을 기다리는 사람이 둘 이상이면 먼저 온 두 명을 짝지어 바로 대국을 시작한다.
    (전체 잠금 안에서 '꺼내기 + 방 만들기'를 한 번에 해서 한 사람이 두 방에 들어가는 일이 없다)"""
    q = match_queue[game_type]
    q[:] = [t for t in q if users.get(t, {}).get("online")]      # 그새 나간 사람 정리
    while len(q) >= 2:
        a, b = q.pop(0), q.pop(0)
        for t in (a, b):
            users[t]["queue"] = None
        names = [users[a]["nick"], users[b]["nick"]]
        room = Room(uuid.uuid4().hex[:6], f"빠른 대전 · {names[0]} vs {names[1]}", game_type)
        rooms[room.id] = room
        pair = [a, b]
        random.shuffle(pair)                                     # 선(先)은 무작위
        room.seats[room.colors[0]], room.seats[room.colors[1]] = pair
        for t in (a, b):
            if users[t].get("sid"):
                socketio.emit("queue_status", None, to=users[t]["sid"])
            enter_room(t, users[t], room)
        system_msg(room, "⚡ 빠른 대전으로 매칭됐어요! 바로 시작합니다.")
        start_game(room)
    for t in q:                                                  # 남은 사람에게 대기 상태 알림
        if users[t].get("sid"):
            socketio.emit("queue_status", {"game_type": game_type, "count": len(q)}, to=users[t]["sid"])
    push_lobby()


# ====================================================================== 청소 (백그라운드)
def cleanup_loop():
    """오래 끊긴 사람은 방에서 빼고, 아무도 없는 방은 지운다."""
    while True:
        socketio.sleep(15)
        with lock:
            t = time.time()
            changed = False
            for token, u in list(users.items()):
                if u["online"] or not u.get("offline_since"):
                    continue
                gone = t - u["offline_since"]
                room = rooms.get(u.get("room"))
                if room and gone > OFFLINE_GRACE and room.status != "playing":
                    leave_current_room(token, u, announce=True)
                    changed = True
                if gone > 3600 and not u.get("room"):
                    users.pop(token, None)
            for rid, room in list(rooms.items()):
                if room.empty_since and not room.online_members() and t - room.empty_since > OFFLINE_GRACE:
                    for tok in room.members:
                        if tok in users:
                            users[tok]["room"] = None
                    rooms.pop(rid)
                    changed = True
            if changed:
                push_lobby()


def clock_loop():
    """0.5초마다 시간 초과된 대국이 있는지 확인 (아무도 수를 안 둬도 끝나도록)."""
    while True:
        socketio.sleep(0.5)
        with lock:
            for room in list(rooms.values()):
                if room.clock and room.status == "playing":
                    check_timeout(room)


socketio.start_background_task(cleanup_loop)
socketio.start_background_task(clock_loop)


# ====================================================================== 실행
def local_ips():
    """같은 사무실 사람들이 접속할 주소를 찾아 준다."""
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))           # 실제로 보내지는 않음, 경로만 확인
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            ips.add(ip)
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="사무실 체스·장기 서버")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 5000)))
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    print("=" * 56)
    print("  체스 · 장기 서버가 켜졌어요")
    print(f"  이 PC에서:      http://localhost:{args.port}")
    for ip in local_ips():
        print(f"  동료들은:       http://{ip}:{args.port}")
    if PASSWORD:
        print("  접속 비밀번호:  설정됨 (GAME_PASSWORD)")
    print("  끄려면 이 창을 닫거나 Ctrl+C")
    print("=" * 56)

    if not args.no_browser and "PORT" not in os.environ:
        threading.Timer(1.2, lambda: webbrowser.open(f"http://localhost:{args.port}")).start()
    socketio.run(app, host="0.0.0.0", port=args.port, allow_unsafe_werkzeug=True)
