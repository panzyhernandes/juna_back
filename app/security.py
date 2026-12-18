import os
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.database import Customer, get_session_factory

bearer = HTTPBearer(auto_error=False)
TOKEN_DAYS = 14


def jwt_secret():
    secret = os.environ.get('JWT_SECRET', '').strip()
    if secret:
        return secret
    if os.environ.get('RENDER'):
        raise RuntimeError('JWT_SECRET é obrigatório no Render')
    return 'juna-dev-only'


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')


def check_password(password: str, password_hash: str | None) -> bool:
    if not password_hash:
        return False
    return bcrypt.checkpw(password.encode('utf-8'), password_hash.encode('utf-8'))


def make_token(customer_id: str) -> str:
    payload = {
        'sub': customer_id,
        'exp': datetime.now(timezone.utc) + timedelta(days=TOKEN_DAYS),
    }
    return jwt.encode(payload, jwt_secret(), algorithm='HS256')


def db_session():
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def current_customer(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    session: Session = Depends(db_session),
) -> Customer:
    if credentials is None:
        raise HTTPException(status_code=401, detail='Entre na conta para continuar.')
    try:
        payload = jwt.decode(credentials.credentials, jwt_secret(), algorithms=['HS256'])
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail='Sua sessão expirou. Entre de novo.')
    customer = session.get(Customer, payload.get('sub'))
    if customer is None:
        raise HTTPException(status_code=401, detail='Sua sessão expirou. Entre de novo.')
    return customer
