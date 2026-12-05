import json
import random
import secrets
import string
import urllib.parse
import hmac
import hashlib

from asgiref.sync import async_to_sync
from channels.generic.websocket import WebsocketConsumer
from django.conf import settings
from django.core.cache import cache


def generate_random_code():
    # 6 random digits (0-9)
    return ''.join(secrets.choice(string.digits) for _ in range(6))


def verify_telegram_web_app(raw_init_data, bot_token):
    # If the input still has the 'initData=' prefix, strip it first
    if raw_init_data.startswith("initData="):
        raw_init_data = raw_init_data.split("initData=", 1)[1]

    # Decode the URL-encoded string once, then parse
    decoded_string = urllib.parse.unquote(raw_init_data)
    parsed_data = urllib.parse.parse_qs(decoded_string)

    if 'hash' not in parsed_data:
        return None

    received_hash = parsed_data.pop('hash')[0]
    data_check_string = "\n".join(
        f"{key}={parsed_data[key][0]}" for key in sorted(parsed_data.keys())
    )

    secret_key = hmac.new(
        "WebAppData".encode(),
        bot_token.encode(),
        hashlib.sha256
    ).digest()

    calculated_hash = hmac.new(
        secret_key,
        data_check_string.encode(),
        hashlib.sha256
    ).hexdigest()

    if hmac.compare_digest(calculated_hash, received_hash):
        return json.loads(parsed_data['user'][0])
    return None


def Assign_mafia_roles(users):
    """Assigns mafia roles to a list of users (needs at least 3)."""
    if len(users) < 3:
        raise ValueError("At least 3 users are required to assign roles")

    selected_users = random.sample(users, 3)
    roles = {user: "villager" for user in users}
    roles[selected_users[0]] = "mafia"
    roles[selected_users[1]] = "angel"
    roles[selected_users[2]] = "detective"
    return roles


code = generate_random_code()
campid = []
campstat = {}
MAX_USERS = 8
print(f"Your 6-digit code is: {code}")


class CampfireConsumer(WebsocketConsumer):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Defaults so receive()/disconnect() are safe even if connect() bailed early
        self.camp_id = None
        self.username = None
        self.tgID = None
        self.first_name = None

    # ------------------------------------------------------------------
    # Pi Network auth: session first (set by login() in the piauth view),
    # then the one-time ticket issued by /api/pi/verify/.
    # ------------------------------------------------------------------
    def authenticate_pi(self, query_data):
        user = self.scope.get("user")
        if user and getattr(user, "is_authenticated", False) and getattr(user, "piID", None):
            return {"id": user.pk, "username": user.username}

        ticket = query_data.get("ticket", [""])[0]
        if not ticket:
            return None
        key = f"pi_ws_ticket:{ticket}"
        data = cache.get(key)
        if not data:
            return None
        cache.delete(key)  # single use
        return {"id": data["uid"], "username": data["username"]}

    def connect(self):
        query_string = self.scope.get('query_string', b'').decode('utf-8')
        query_data = urllib.parse.parse_qs(query_string)
        init_data = query_data.get('initData', [None])[0]
        auth_mode = query_data.get('auth', [None])[0]

        user_data = None

        if auth_mode == 'pi':
            user_data = self.authenticate_pi(query_data)
            if not user_data:
                print("DEBUG: Pi auth failed (no valid session or ticket)")
                self.close(code=4401)
                return
        elif init_data:
            user_data = verify_telegram_web_app(init_data, settings.BOT_APIKEY)
        else:
            # Browser testing: keep one stable slot per browser session
            session = self.scope.get('session')
            browser_number = session.get('browser_user_number') if session else None
            active_usernames = next(iter(campstat.values()), {}).get('usernames', [])
            if browser_number not in range(1, 9) or f"user {browser_number}" in active_usernames:
                available_numbers = [
                    number for number in range(1, 9)
                    if f"user {number}" not in active_usernames
                ]
                browser_number = available_numbers[0] if available_numbers else 1
                if session is not None:
                    session['browser_user_number'] = browser_number
                    session.save()
            user_data = {'username': f"user {browser_number}"}

        if not (user_data and isinstance(user_data, dict)):
            print("DEBUG: Validation returned None or invalid data")
            self.close()
            return

        self.tgID = user_data.get('id')
        self.username = user_data.get('username') or f"User{self.tgID}"
        self.first_name = user_data.get('first_name')

        if len(campid) == 0:
            # No camp yet: create one
            self.camp_id = generate_random_code()
            campid.append(self.camp_id)
            campstat[self.camp_id] = {"users": 1, "usernames": [self.username]}

            async_to_sync(self.channel_layer.group_add)(self.camp_id, self.channel_name)
            self.accept()
            print(f"DEBUG: User {self.username} connected to camp {self.camp_id} usernames: {campstat[self.camp_id]['usernames']}")
            self._broadcast_joined()
            return

        self.camp_id = campid[0]
        if campstat[self.camp_id]["users"] < MAX_USERS:
            campstat[self.camp_id]["users"] += 1
            campstat[self.camp_id]["usernames"].append(self.username)
            if campstat[self.camp_id]["users"] == MAX_USERS:
                campstat[self.camp_id]["roles"] = Assign_mafia_roles(
                    campstat[self.camp_id]["usernames"]
                )
            async_to_sync(self.channel_layer.group_add)(self.camp_id, self.channel_name)
            self.accept()
            print(f"DEBUG: User {self.username} joined {self.camp_id}. Total: {campstat[self.camp_id]['users']} Usernames: {campstat[self.camp_id]['usernames']}")
            self._broadcast_joined()
            if campstat[self.camp_id]["users"] == MAX_USERS:
                async_to_sync(self.channel_layer.group_send)(
                    self.camp_id, {"type": "game_started"}
                )
        else:
            # Current camp is full: start a fresh one
            self.camp_id = generate_random_code()
            campid[0] = self.camp_id
            campstat[self.camp_id] = {"users": 1, "usernames": [self.username]}
            async_to_sync(self.channel_layer.group_add)(self.camp_id, self.channel_name)
            self.accept()
            self._broadcast_joined()

    def _broadcast_joined(self):
        async_to_sync(self.channel_layer.group_send)(
            self.camp_id,
            {
                "type": "user_joined",
                "message": f"{self.username} has joined the campfire!",
                'user': self.username,
                'camp_id': self.camp_id,
                'users_in_camp': campstat[self.camp_id]["users"],
                'usernames_in_camp': list(campstat[self.camp_id]["usernames"]),
            }
        )

    def receive(self, text_data=None, bytes_data=None):
        if not self.camp_id:
            return

        if bytes_data:
            async_to_sync(self.channel_layer.group_send)(
                self.camp_id,
                {
                    "type": "voice_stream",
                    "bytes": bytes_data,
                    "sender_channel": self.channel_name,
                    'user': self.username,
                }
            )
            return

        try:
            data = json.loads(text_data or "{}")
        except json.JSONDecodeError:
            return
        data_type = data.get('type')

        # The sender name always comes from the authenticated connection,
        # never from what the client claims in the message.
        if data_type == "chat":
            message = data.get('message')
            if not message:
                return
            print(f"DEBUG: chat from {self.username} in camp {self.camp_id}: {message}")
            async_to_sync(self.channel_layer.group_send)(
                self.camp_id,
                {"type": "chat", "message": str(message)[:200], 'user': self.username}
            )
        elif data_type == "mic_status":
            mic_status = bool(data.get('status'))
            async_to_sync(self.channel_layer.group_send)(
                self.camp_id,
                {"type": "mic_status", "mic_status": mic_status, 'user': self.username}
            )

    def disconnect(self, close_code):
        camp_id = self.camp_id
        username = self.username
        print(f"DEBUG: {username} disconnected from {camp_id} (code {close_code})")
        if not camp_id or camp_id not in campstat:
            return

        campstat[camp_id]["users"] -= 1
        if username in campstat[camp_id]["usernames"]:
            campstat[camp_id]["usernames"].remove(username)
        if campstat[camp_id]["users"] <= 0:
            del campstat[camp_id]
            if camp_id in campid:
                campid.remove(camp_id)

        async_to_sync(self.channel_layer.group_discard)(camp_id, self.channel_name)
        async_to_sync(self.channel_layer.group_send)(
            camp_id,
            {
                "type": "user_left",
                "message": f"{username} has left the campfire.",
                'user': username,
                'camp_id': camp_id,
            }
        )

    # ---------------- group event handlers ----------------
    def chat(self, event):
        self.send(text_data=json.dumps({
            'type': 'chat',
            'message': event["message"],
            'user': event["user"],
        }))

    def voice_stream(self, event):
        if self.channel_name != event["sender_channel"]:
            name_bytes = event["user"].encode("utf-8")
            header = bytes([len(name_bytes)]) + name_bytes  # 1 byte length + UTF-8 name
            self.send(bytes_data=header + event["bytes"])

    def mic_status(self, event):
        self.send(text_data=json.dumps({
            'type': 'mic_status',
            'mic_status': event["mic_status"],
            'user': event["user"],
        }))

    def user_left(self, event):
        self.send(text_data=json.dumps({
            'type': 'user_left',
            'message': event["message"],
            'user': event['user'],
            'camp_id': event['camp_id'],
        }))

    def user_joined(self, event):
        self.send(text_data=json.dumps({
            'type': 'user_joined',
            'message': event["message"],
            'user': event['user'],
            'camp_id': event['camp_id'],
            'users_in_camp': event['users_in_camp'],
            'usernames_in_camp': event['usernames_in_camp'],
        }))

    def game_started(self, event):
        self.send(text_data=json.dumps({
            'type': 'game_started',
            'roles': campstat.get(self.camp_id, {}).get('roles', {}),
        }))
class adminconsumer(WebsocketConsumer):
    def connect(self):
        user = self.scope.get("user")
        if user and user.is_authenticated and user.is_staff:
            self.accept()
            print("DEBUG: Admin connected")
        else:
            self.close()
        async_to_sync(self.channel_layer.group_add)("admin_group", self.channel_name)
        return async_to_sync(self.channel_layer.group_send)(
            "admin_group",
            {
                "type": "admin_connected",
                "message": f"Admin {user.username} connected.",
            }
        )
    def receive(self, text_data=None, bytes_data=None):
        if text_data:
            try:
                data = json.loads(text_data)
            except json.JSONDecodeError:
                return
            action = data.get('type')
            print(campstat)
            if action == 'get_camp_status':
                self.send(text_data=json.dumps({
                    'type': 'camp_status',
                    'campstat': campstat,
                }))

    def disconnect(self, close_code):
        remove_from_group = async_to_sync(self.channel_layer.group_discard)("admin_group", self.channel_name)
        return remove_from_group
        print(f"DEBUG: Admin disconnected (code {close_code})")
    def admin_connected(self, event):
        self.send(text_data=json.dumps({
            'type': 'admin_connected',
            'message': event["message"],
        }))
    def get_camp_status(self, event):
        self.send(text_data=json.dumps({
            'type': 'camp_status',
            'campstat': event["campstat"],
        }))