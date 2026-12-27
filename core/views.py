import json
import urllib.parse
import hmac
import hashlib
import secrets

import requests
from django.conf import settings
from django.core import signing
from django.db import IntegrityError, transaction
from django.contrib.auth import login
from django.core.cache import cache
from django.http import FileResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt

from .models import Myuser

PI_API = "https://api.minepi.com/v2"
PI_FRAME_ANCESTORS = (
    "frame-ancestors 'self' https://sandbox.minepi.com "
    "https://app-cdn.minepi.com https://minepi.com https://*.minepi.com "
    "https://pinet.com https://*.pinet.com"
)
# Signed (stateless) WebSocket ticket: works even when the web server and the
# WebSocket server are different processes (a local-memory cache would not).
PI_TICKET_SALT = "campfire-pi-ws-ticket"
AUTH_BACKEND = "django.contrib.auth.backends.ModelBackend"


def validation_key(request):
    return FileResponse(
        open(settings.BASE_DIR / 'validation-key.txt', 'rb'),
        content_type='text/plain',
    )


def verify_telegram_web_app(init_data_string, bot_token):
    parsed_data = urllib.parse.parse_qs(init_data_string)
    if 'hash' not in parsed_data:
        return None

    received_hash = parsed_data.pop('hash')[0]
    data_check_string = "\n".join(
        f"{key}={parsed_data[key][0]}" for key in sorted(parsed_data.keys())
    )

    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calculated_hash = hmac.new(
        secret_key, data_check_string.encode(), hashlib.sha256
    ).hexdigest()

    if hmac.compare_digest(calculated_hash, received_hash):
        return json.loads(parsed_data['user'][0])
    return None


def get_or_create_pi_user(uid, pi_username):
    """
    Find or create the Django user for a Pi account.

    A Pioneer has a DIFFERENT uid on Testnet and Mainnet but the same Pi
    username, so a user created during testing (pi_<name>, old uid) would make
    a plain create() fail with a unique-username IntegrityError. We re-link that
    existing pure-Pi account to the new uid instead.
    """
    base = f"pi_{pi_username}"

    user = Myuser.objects.filter(piID=uid).first()
    if user:
        return user

    # Same Pioneer seen from the other network -> re-link. Never touch a
    # Telegram account that merely has the same username.
    user = Myuser.objects.filter(username=base, tgID__isnull=True).first()
    if user:
        user.piID = uid
        user.save(update_fields=["piID"])
        return user

    # Username taken by something else (e.g. a Telegram account): pick a free one.
    username, n = base, 1
    while Myuser.objects.filter(username=username).exists():
        n += 1
        username = f"{base}_{n}"

    try:
        with transaction.atomic():
            return Myuser.objects.create(
                piID=uid, username=username, picture='', is_premium=False,
            )
    except IntegrityError:
        # Two requests raced; whoever won already created it.
        return Myuser.objects.get(piID=uid)


@xframe_options_exempt          # the page Pi Sandbox puts in an iframe
@csrf_exempt
def home(request):
    if request.method == 'POST':
        try:
            body = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            body = {}
        init_data_string = body.get('initData', '')

        if init_data_string:
            user_data = verify_telegram_web_app(init_data_string, settings.BOT_APIKEY)
            if not user_data:
                return JsonResponse({'status': 'error', 'message': 'Invalid authentication'}, status=401)

            tgID = user_data.get('id')
            username = user_data.get('username') or f"User{tgID}"
            user, created = Myuser.objects.get_or_create(
                tgID=tgID,
                defaults={
                    'username': username,
                    'picture': user_data.get('photo_url', ''),
                    'is_premium': user_data.get('is_premium', False),
                },
            )
            login(request, user, backend=AUTH_BACKEND)
            return JsonResponse({'status': 'success', 'user': user.username, 'username': user.username})

        # Browser testing: one stable slot per browser session
        browser_number = request.session.get('browser_user_number')
        if browser_number not in range(1, 9):
            browser_number = 1
            request.session['browser_user_number'] = browser_number
        username = f"user {browser_number}"
        return JsonResponse({'status': 'success', 'user': username, 'username': username})

    response = render(request, 'home.html')
    response["Content-Security-Policy"] = PI_FRAME_ANCESTORS
    return response


@csrf_exempt  # authenticated by the Pi access token, not by a CSRF cookie
def piauth(request):
    """POST /api/pi/verify/  — Authorization: Bearer <Pi accessToken>"""
    if request.method != "POST":
        return JsonResponse({"error": "method"}, status=405)

    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return JsonResponse({"error": "unauthorized"}, status=401)

    try:
        r = requests.get(f"{PI_API}/me", headers={"Authorization": auth}, timeout=10)
    except requests.RequestException:
        return JsonResponse({"error": "pi api unreachable"}, status=502)
    if r.status_code != 200:
        return JsonResponse({"error": "unauthorized"}, status=401)

    me = r.json()  # {"uid": "...", "username": "..."}

    # Same idea as Telegram: find/create the user, then log them into the session.
    user = get_or_create_pi_user(me["uid"], me["username"])
    login(request, user, backend=AUTH_BACKEND)

    # Signed ticket the consumer can verify without sharing any cache.
    ticket = signing.dumps({"uid": me["uid"], "username": user.username}, salt=PI_TICKET_SALT)
    return JsonResponse({"uid": me["uid"], "username": user.username, "ws_ticket": ticket})


@csrf_exempt
def pi_payment_incomplete(request):
    """POST /api/pi/payments/incomplete/ — only fires if a payment was left unfinished."""
    if request.method != "POST":
        return JsonResponse({"error": "method"}, status=405)

    try:
        body = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "bad json"}, status=400)

    payment_id = body.get("paymentId")
    txid = body.get("txid")
    if not payment_id:
        return JsonResponse({"error": "missing paymentId"}, status=400)

    headers = {"Authorization": f"Key {settings.PI_API_KEY}"}   # server API key, never in the frontend
    try:
        p = requests.get(f"{PI_API}/payments/{payment_id}", headers=headers, timeout=10)
        if p.status_code != 200:
            return JsonResponse({"error": "payment not found"}, status=404)
        if txid:
            c = requests.post(
                f"{PI_API}/payments/{payment_id}/complete",
                headers={**headers, "Content-Type": "application/json"},
                json={"txid": txid},
                timeout=10,
            )
            return JsonResponse(c.json(), status=c.status_code)
    except requests.RequestException:
        return JsonResponse({"error": "pi api unreachable"}, status=502)

    return JsonResponse({"ok": True})
