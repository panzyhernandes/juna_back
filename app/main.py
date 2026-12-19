import json
import os
import re
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.captcha import client_ip, guard_auth, site_key, too_many
from app.catalog import PRODUCTS
from app.database import Customer, ProfilePost, Purchase, PurchaseItem, get_session_factory
from app.google_auth import google_client_id, read_google_profile
from app.security import check_password, current_customer, db_session, hash_password, make_token

EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


class AuthIn(BaseModel):
    email: str
    password: str = Field(min_length=6, max_length=72)
    name: str | None = None
    captcha: str = ''
    fax: str = ''


class GoogleIn(BaseModel):
    credential: str


class EarnIn(BaseModel):
    amount: int = Field(ge=1, le=30)


class SpendIn(BaseModel):
    amount: int = Field(ge=1, le=30)


class ItemIn(BaseModel):
    id: str
    qty: int = Field(ge=1, le=20)


class PurchaseIn(BaseModel):
    items: list[ItemIn] = Field(min_length=1, max_length=30)


class ProfilePatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=60)
    bio: str | None = Field(default=None, max_length=280)
    avatar: str | None = None
    avatar_outfit: dict | None = None


class PostIn(BaseModel):
    image: str = Field(min_length=32)
    caption: str = Field(default='', max_length=500)


class PostPatch(BaseModel):
    caption: str = Field(default='', max_length=500)


MAX_AVATAR_LEN = 280_000
MAX_POST_IMAGE_LEN = 700_000
MAX_POSTS = 40
AVATAR_SLOTS = frozenset({'doll', 'eyes', 'hair', 'top', 'bottom'})


def read_outfit(raw: str | None):
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {key: value for key, value in data.items() if key in AVATAR_SLOTS and isinstance(value, str)}


def clean_outfit(outfit: dict | None):
    if outfit is None:
        return None
    cleaned = {}
    for slot, product_id in outfit.items():
        if slot not in AVATAR_SLOTS:
            continue
        pid = (product_id or '').strip()
        if not pid:
            continue
        if pid not in PRODUCTS:
            raise HTTPException(status_code=422, detail='Tem uma peca que a loja nao reconhece.')
        cleaned[slot] = pid
    return cleaned


def image_data_url(value: str, limit: int) -> str:
    data = (value or '').strip()
    if not data.startswith('data:image/') or ';base64,' not in data:
        raise HTTPException(status_code=422, detail='Use uma foto JPG, PNG ou WebP.')
    if len(data) > limit:
        raise HTTPException(status_code=422, detail='Essa foto ficou grande demais. Tente outra.')
    return data


def customer_payload(customer: Customer):
    return {
        'id': customer.id,
        'name': customer.name,
        'email': customer.email,
        'coins': customer.coins,
        'bio': customer.bio or '',
        'avatar': customer.avatar_data,
        'avatar_outfit': read_outfit(customer.avatar_outfit),
    }


def post_payload(post: ProfilePost):
    return {
        'id': post.id,
        'caption': post.caption,
        'image': post.image_data,
        'created_at': post.created_at.isoformat(),
        'updated_at': post.updated_at.isoformat(),
    }


def clean_email(value: str) -> str:
    email = value.strip().lower()
    if not EMAIL.match(email) or len(email) > 255:
        raise HTTPException(status_code=422, detail='Esse e-mail não parece válido.')
    return email


@asynccontextmanager
async def lifespan(_app: FastAPI):
    get_session_factory()
    yield


app = FastAPI(title='JUNA API', lifespan=lifespan)

origins = ['http://localhost:5173', 'http://127.0.0.1:5173']
origins.extend(
    origin.strip() for origin in os.environ.get('CORS_ORIGINS', '').split(',') if origin.strip()
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(dict.fromkeys(origins)),
    allow_origin_regex=r'https://.*\.vercel\.app',
    allow_methods=['*'],
    allow_headers=['*'],
)


@app.exception_handler(RequestValidationError)
def invalid_body(_request, _exc):
    return JSONResponse(status_code=422, content={'detail': 'Confere os dados e tenta de novo.'})


@app.get('/health')
def health():
    return {'ok': True}


@app.get('/auth/captcha')
def captcha_config():
    return {'siteKey': site_key()}


@app.get('/auth/google')
def google_config():
    return {'clientId': google_client_id()}


@app.post('/auth/register')
def register(body: AuthIn, request: Request, session: Session = Depends(db_session)):
    guard_auth(body, request)
    name = (body.name or '').strip()
    if len(name) < 2 or len(name) > 60:
        raise HTTPException(status_code=422, detail='O nome precisa ter entre 2 e 60 letras.')
    email = clean_email(body.email)
    exists = session.scalar(select(Customer).where(Customer.email == email))
    if exists:
        raise HTTPException(status_code=409, detail='Esse e-mail já tem conta.')
    customer = Customer(
        id=str(uuid.uuid4()),
        name=name,
        email=email,
        password_hash=hash_password(body.password),
        coins=0,
    )
    session.add(customer)
    session.commit()
    return {'token': make_token(customer.id), 'user': customer_payload(customer)}


@app.post('/auth/login')
def login(body: AuthIn, request: Request, session: Session = Depends(db_session)):
    guard_auth(body, request)
    email = clean_email(body.email)
    customer = session.scalar(select(Customer).where(Customer.email == email))
    if customer is not None and not customer.password_hash:
        raise HTTPException(status_code=401, detail='Essa conta entra com o Google.')
    if customer is None or not check_password(body.password, customer.password_hash):
        raise HTTPException(status_code=401, detail='E-mail ou senha não conferem.')
    return {'token': make_token(customer.id), 'user': customer_payload(customer)}


@app.post('/auth/google')
def google_login(body: GoogleIn, request: Request, session: Session = Depends(db_session)):
    if too_many(client_ip(request)):
        raise HTTPException(status_code=429, detail='Muitas tentativas. Espera um pouco e tenta de novo.')
    profile = read_google_profile(body.credential)
    email = clean_email(profile['email'])
    customer = session.scalar(select(Customer).where(Customer.google_id == profile['google_id']))
    created = False
    if customer is None:
        customer = session.scalar(select(Customer).where(Customer.email == email))
        if customer is None:
            customer = Customer(
                id=str(uuid.uuid4()),
                name=profile['name'],
                email=email,
                password_hash=None,
                google_id=profile['google_id'],
                coins=0,
            )
            session.add(customer)
            created = True
        elif customer.google_id and customer.google_id != profile['google_id']:
            raise HTTPException(status_code=409, detail='Esse e-mail já está ligado a outra conta Google.')
        else:
            customer.google_id = profile['google_id']
    session.commit()
    session.refresh(customer)
    return {'token': make_token(customer.id), 'user': customer_payload(customer), 'created': created}


@app.get('/me')
def me(customer: Customer = Depends(current_customer)):
    return customer_payload(customer)


@app.patch('/profile')
def patch_profile(body: ProfilePatch, customer: Customer = Depends(current_customer), session: Session = Depends(db_session)):
    if body.name is not None:
        customer.name = body.name.strip()
    if body.bio is not None:
        customer.bio = body.bio.strip()
    if body.avatar is not None:
        if body.avatar == '':
            customer.avatar_data = None
        else:
            customer.avatar_data = image_data_url(body.avatar, MAX_AVATAR_LEN)
    if body.avatar_outfit is not None:
        cleaned = clean_outfit(body.avatar_outfit)
        customer.avatar_outfit = json.dumps(cleaned or {})
    session.commit()
    session.refresh(customer)
    return customer_payload(customer)


@app.get('/profile/posts')
def list_posts(customer: Customer = Depends(current_customer), session: Session = Depends(db_session)):
    rows = session.scalars(
        select(ProfilePost)
        .where(ProfilePost.customer_id == customer.id)
        .order_by(ProfilePost.created_at.desc())
    ).all()
    return [post_payload(row) for row in rows]


@app.post('/profile/posts')
def create_post(body: PostIn, customer: Customer = Depends(current_customer), session: Session = Depends(db_session)):
    count = len(session.scalars(select(ProfilePost).where(ProfilePost.customer_id == customer.id)).all())
    if count >= MAX_POSTS:
        raise HTTPException(status_code=400, detail=f'O perfil já tem {MAX_POSTS} fotos. Apague uma para postar outra.')
    post = ProfilePost(
        id=str(uuid.uuid4()),
        customer_id=customer.id,
        image_data=image_data_url(body.image, MAX_POST_IMAGE_LEN),
        caption=body.caption.strip(),
    )
    session.add(post)
    session.commit()
    session.refresh(post)
    return post_payload(post)


@app.patch('/profile/posts/{post_id}')
def edit_post(
    post_id: str,
    body: PostPatch,
    customer: Customer = Depends(current_customer),
    session: Session = Depends(db_session),
):
    post = session.scalar(
        select(ProfilePost).where(ProfilePost.id == post_id, ProfilePost.customer_id == customer.id)
    )
    if post is None:
        raise HTTPException(status_code=404, detail='Não achei essa publicação.')
    post.caption = body.caption.strip()
    session.commit()
    session.refresh(post)
    return post_payload(post)


@app.delete('/profile/posts/{post_id}')
def delete_post(post_id: str, customer: Customer = Depends(current_customer), session: Session = Depends(db_session)):
    post = session.scalar(
        select(ProfilePost).where(ProfilePost.id == post_id, ProfilePost.customer_id == customer.id)
    )
    if post is None:
        raise HTTPException(status_code=404, detail='Não achei essa publicação.')
    session.delete(post)
    session.commit()
    return {'ok': True}


@app.post('/coins')
def earn(body: EarnIn, customer: Customer = Depends(current_customer), session: Session = Depends(db_session)):
    session.execute(
        update(Customer)
        .where(Customer.id == customer.id)
        .values(coins=Customer.coins + body.amount)
    )
    session.commit()
    session.refresh(customer)
    return {'coins': customer.coins}


@app.post('/coins/spend')
def spend(body: SpendIn, customer: Customer = Depends(current_customer), session: Session = Depends(db_session)):
    changed = session.execute(
        update(Customer)
        .where(Customer.id == customer.id, Customer.coins >= body.amount)
        .values(coins=Customer.coins - body.amount)
    )
    if changed.rowcount != 1:
        session.refresh(customer)
        missing = body.amount - customer.coins
        raise HTTPException(status_code=400, detail=f'Faltam {missing} moedas no saldo.')
    session.commit()
    session.refresh(customer)
    return {'coins': customer.coins}


@app.post('/purchases')
def buy(body: PurchaseIn, customer: Customer = Depends(current_customer), session: Session = Depends(db_session)):
    lines = []
    total = 0
    for item in body.items:
        product = PRODUCTS.get(item.id)
        if product is None:
            raise HTTPException(status_code=400, detail='Tem um item que a loja não reconhece.')
        total += product['coins'] * item.qty
        lines.append((item, product))
    changed = session.execute(
        update(Customer)
        .where(Customer.id == customer.id, Customer.coins >= total)
        .values(coins=Customer.coins - total)
    )
    if changed.rowcount != 1:
        session.refresh(customer)
        missing = total - customer.coins
        raise HTTPException(status_code=400, detail=f'Faltam {missing} moedas no saldo.')
    session.refresh(customer)
    purchase = Purchase(id=str(uuid.uuid4()), customer_id=customer.id, total_coins=total)
    session.add(purchase)
    session.flush()
    saved_items = []
    for item, product in lines:
        row = PurchaseItem(
            id=str(uuid.uuid4()),
            purchase_id=purchase.id,
            product_id=item.id,
            name=product['name'],
            qty=item.qty,
            coin_price=product['coins'],
        )
        session.add(row)
        saved_items.append(row)
    session.commit()
    return {
        'id': purchase.id,
        'total_coins': total,
        'coins': customer.coins,
        'created_at': purchase.created_at.isoformat(),
        'items': [
            {'product_id': row.product_id, 'name': row.name, 'qty': row.qty, 'coin_price': row.coin_price}
            for row in saved_items
        ],
    }


@app.get('/purchases')
def list_purchases(customer: Customer = Depends(current_customer), session: Session = Depends(db_session)):
    rows = session.scalars(
        select(Purchase)
        .where(Purchase.customer_id == customer.id)
        .options(selectinload(Purchase.items))
        .order_by(Purchase.created_at.desc())
    ).all()
    return [
        {
            'id': purchase.id,
            'total_coins': purchase.total_coins,
            'created_at': purchase.created_at.isoformat(),
            'items': [
                {'product_id': item.product_id, 'name': item.name, 'qty': item.qty, 'coin_price': item.coin_price}
                for item in purchase.items
            ],
        }
        for purchase in rows
    ]
