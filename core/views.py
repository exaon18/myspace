import json
import urllib.parse
import hmac
import hashlib
import secrets

import requests
from django.conf import settings
from django.contrib.auth import login
from django.core.cache import cache
from django.http import FileResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required
from django.contrib.auth import authenticate

from .models import Myuser

PI_API = "https://api.minepi.com/v2"
PI_FRAME_ANCESTORS = (
    "frame-ancestors 'self' https://sandbox.minepi.com "
    "https://app-cdn.minepi.com https://minepi.com"
)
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
    user, _ = Myuser.objects.get_or_create(
        piID=me["uid"],
        defaults={"username": f"pi_{me['username']}"},
    )
    login(request, user, backend=AUTH_BACKEND)

    # One-time WebSocket ticket (backup for when the iframe blocks cookies).
    # The username stored here is exactly what the consumer will use.
    ticket = secrets.token_urlsafe(32)
    cache.set(
        f"pi_ws_ticket:{ticket}",
        {"uid": me["uid"], "username": user.username},
        timeout=120,
    )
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
def mainad(request):
    if request.method == 'GET':
        return render(request, 'mainad.html')
    else:
        data = json.loads(request.body)
        username = data.get('username')
        password=data.get('password')
        user = authenticate(request, username=username, password=password)
        if user and user.is_staff:
            login(request, user, backend=AUTH_BACKEND)
            return JsonResponse({'status': 'success', 'message': 'Admin login successful'})
        return JsonResponse(
            {'status': 'error', 'message': 'Invalid credentials or insufficient permissions.'},
            status=403,
        )

@login_required
def ad_dashboard(request):
    if request.user.is_authenticated and request.user.is_staff:
        return render(request, 'ad_dashboard.html')
    else:
        return JsonResponse({'status': 'error', 'message': 'Unauthorized access'}, status=403)