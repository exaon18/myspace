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

from .models import Myuser

PI_API = "https://api.minepi.com/v2"
PI_FRAME_ANCESTORS = (
    "frame-ancestors 'self' https://sandbox.minepi.com "
    "https://app-cdn.minepi.com https://minepi.com"
)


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


@xframe_options_exempt          # <- this is the page Pi Sandbox puts in an iframe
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
            login(request, user)
            return JsonResponse({'status': 'success', 'user': user.username})

        browser_number = request.session.get('browser_user_number')
        if browser_number not in range(1, 9):
            browser_number = 1
            request.session['browser_user_number'] = browser_number
        username = f"user {browser_number}"
        return JsonResponse({'status': 'success', 'user': username, 'username': username})

    response = render(request, 'home.html')
    response["Content-Security-Policy"] = PI_FRAME_ANCESTORS
    return response


@csrf_exempt
def piauth(request):
    if request.method != "POST":
        return JsonResponse({"error": "method"}, status=405)

    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        return JsonResponse({"error": "unauthorized"}, status=401)

    access_token = auth.removeprefix("Bearer ").strip()
    if not access_token:
        return JsonResponse({"error": "unauthorized"}, status=401)

    try:
        pi_response = requests.get(
            f"{PI_API}/me",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        )
    except requests.RequestException:
        return JsonResponse({"error": "Pi verification unavailable"}, status=502)

    if pi_response.status_code == 401:
        return JsonResponse({"error": "unauthorized"}, status=401)
    if not pi_response.ok:
        return JsonResponse({"error": "Pi verification failed"}, status=502)

    try:
        me = pi_response.json()
    except ValueError:
        return JsonResponse({"error": "Invalid Pi response"}, status=502)
    if not isinstance(me, dict) or not me.get("uid") or not me.get("username"):
        return JsonResponse({"error": "Invalid Pi response"}, status=502)

    user, _ = Myuser.objects.get_or_create(
        piID=me["uid"],
        defaults={"username": f"pi_{me['username']}"},   # prefix avoids clashing with Telegram names
    )
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")

    ticket = secrets.token_urlsafe(32)
    cache.set(f"pi_ws_ticket:{ticket}",
              {"uid": me["uid"], "username": user.username},
              timeout=120)
    return JsonResponse({"uid": me["uid"], "username": user.username, "ws_ticket": ticket})