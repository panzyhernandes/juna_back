import json
import os
import urllib.parse
import urllib.request
from time import time

from fastapi import HTTPException, Request

_attempts = {}


def site_key():
    return os.environ.get('RECAPTCHA_SITE_KEY', '').strip()


def client_ip(request: Request) -> str:
    forwarded = request.headers.get('x-forwarded-for', '')
    if forwarded:
        return forwarded.split(',')[0].strip()
    if request.client:
        return request.client.host
    return 'local'


def too_many(ip: str, limit: int = 8, window: int = 600) -> bool:
    now = time()
    recent = [stamp for stamp in _attempts.get(ip, []) if now - stamp < window]
    if len(recent) >= limit:
        _attempts[ip] = recent
        return True
    recent.append(now)
    _attempts[ip] = recent
    return False


def verify_captcha(token: str, remote_ip: str):
    secret = os.environ.get('RECAPTCHA_SECRET', '').strip()
    if not secret:
        return
    if not (token or '').strip():
        raise HTTPException(status_code=400, detail='Confirme que você não é um robô.')
    payload = urllib.parse.urlencode({
        'secret': secret,
        'response': token,
        'remoteip': remote_ip,
    }).encode()
    request = urllib.request.Request('https://www.google.com/recaptcha/api/siteverify', data=payload)
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            result = json.loads(response.read().decode())
    except Exception:
        raise HTTPException(status_code=400, detail='Não deu para confirmar o captcha. Tente de novo.')
    if not result.get('success'):
        raise HTTPException(status_code=400, detail='Confirme que você não é um robô.')


def guard_auth(body, request: Request):
    if (body.fax or '').strip():
        raise HTTPException(status_code=400, detail='Não deu para concluir agora.')
    ip = client_ip(request)
    if too_many(ip):
        raise HTTPException(status_code=429, detail='Muitas tentativas. Espera um pouco e tenta de novo.')
    verify_captcha(body.captcha, ip)
