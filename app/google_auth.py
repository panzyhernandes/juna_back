import json
import os
import urllib.parse
import urllib.request

from fastapi import HTTPException


def google_client_id():
    return os.environ.get('GOOGLE_CLIENT_ID', '').strip()


def read_google_profile(credential: str):
    client_id = google_client_id()
    if not client_id:
        raise HTTPException(status_code=503, detail='O login com Google ainda não está ligado.')
    token = (credential or '').strip()
    if not token:
        raise HTTPException(status_code=400, detail='Não deu para entrar com o Google.')
    url = 'https://oauth2.googleapis.com/tokeninfo?' + urllib.parse.urlencode({'id_token': token})
    try:
        with urllib.request.urlopen(url, timeout=8) as response:
            payload = json.loads(response.read().decode())
    except Exception:
        raise HTTPException(status_code=401, detail='Não deu para entrar com o Google.')
    issuer = payload.get('iss', '')
    audience = payload.get('aud', '')
    email = (payload.get('email') or '').strip().lower()
    verified = payload.get('email_verified')
    google_id = (payload.get('sub') or '').strip()
    if issuer not in ('accounts.google.com', 'https://accounts.google.com') or audience != client_id:
        raise HTTPException(status_code=401, detail='Não deu para entrar com o Google.')
    if verified not in (True, 'true'):
        raise HTTPException(status_code=401, detail='O Google não confirmou esse e-mail.')
    if not google_id or not email:
        raise HTTPException(status_code=401, detail='Não deu para entrar com o Google.')
    name = (payload.get('name') or '').strip() or email.split('@')[0]
    if len(name) < 2:
        name = 'Cliente'
    return {'google_id': google_id, 'email': email, 'name': name[:60]}
