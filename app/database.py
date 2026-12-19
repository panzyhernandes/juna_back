import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / 'schema.sql'


class Base(DeclarativeBase):
    pass


def utcnow():
    return datetime.now(timezone.utc)


class Customer(Base):
    __tablename__ = 'customers'
    __table_args__ = (CheckConstraint('coins >= 0', name='coins_nonnegative'),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=True)
    google_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=True)
    coins: Mapped[int] = mapped_column(Integer, default=0)
    bio: Mapped[str] = mapped_column(String(280), default='')
    avatar_data: Mapped[str | None] = mapped_column(Text, nullable=True)
    avatar_outfit: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    purchases: Mapped[list['Purchase']] = relationship(back_populates='customer')
    posts: Mapped[list['ProfilePost']] = relationship(back_populates='customer', cascade='all, delete-orphan')


class Purchase(Base):
    __tablename__ = 'purchases'
    __table_args__ = (CheckConstraint('total_coins > 0', name='purchase_total_positive'),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey('customers.id'), index=True)
    total_coins: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    customer: Mapped[Customer] = relationship(back_populates='purchases')
    items: Mapped[list['PurchaseItem']] = relationship(back_populates='purchase', cascade='all, delete-orphan')


class PurchaseItem(Base):
    __tablename__ = 'purchase_items'
    __table_args__ = (
        CheckConstraint('qty > 0', name='item_qty_positive'),
        CheckConstraint('coin_price > 0', name='item_price_positive'),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    purchase_id: Mapped[str] = mapped_column(ForeignKey('purchases.id', ondelete='CASCADE'), index=True)
    product_id: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(80))
    qty: Mapped[int] = mapped_column(Integer)
    coin_price: Mapped[int] = mapped_column(Integer)
    purchase: Mapped[Purchase] = relationship(back_populates='items')


class ProfilePost(Base):
    __tablename__ = 'profile_posts'

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey('customers.id', ondelete='CASCADE'), index=True)
    image_data: Mapped[str] = mapped_column(Text)
    caption: Mapped[str] = mapped_column(String(500), default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    customer: Mapped[Customer] = relationship(back_populates='posts')


def _sqlite_profile_columns(connection):
    columns = {row[1] for row in connection.execute(text('pragma table_info(customers)'))}
    if 'google_id' not in columns:
        connection.execute(text('alter table customers add column google_id text'))
    if 'bio' not in columns:
        connection.execute(text("alter table customers add column bio text not null default ''"))
    if 'avatar_data' not in columns:
        connection.execute(text('alter table customers add column avatar_data text'))
    if 'avatar_outfit' not in columns:
        connection.execute(text('alter table customers add column avatar_outfit text'))


def database_url():
    raw = os.environ.get('DATABASE_URL', '').strip() or os.environ.get('url_database', '').strip()
    raw = raw.strip('"').strip("'")
    if not raw:
        return f"sqlite:///{(ROOT / 'juna.db').as_posix()}"
    if raw.startswith('postgres://'):
        return 'postgresql+psycopg://' + raw[len('postgres://'):]
    if raw.startswith('postgresql://'):
        return 'postgresql+psycopg://' + raw[len('postgresql://'):]
    return raw


def create_session_factory():
    url = database_url()
    kwargs = {'pool_pre_ping': True}
    if url.startswith('sqlite'):
        kwargs['connect_args'] = {'check_same_thread': False}
        if ':memory:' in url:
            kwargs['poolclass'] = StaticPool
    engine = create_engine(url, **kwargs)
    if url.startswith('sqlite'):
        Base.metadata.create_all(engine)
        with engine.begin() as connection:
            _sqlite_profile_columns(connection)
    else:
        statements = [part.strip() for part in SCHEMA.read_text(encoding='utf-8').split(';') if part.strip()]
        statements.extend([
            'alter table customers alter column password_hash drop not null',
            'alter table customers add column if not exists google_id text',
            'create unique index if not exists customers_google_id_key on customers (google_id)',
            "alter table customers add column if not exists bio text not null default ''",
            'alter table customers add column if not exists avatar_data text',
            'alter table customers add column if not exists avatar_outfit text',
        ])
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(text(statement))
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


SessionLocal = None


def get_session_factory():
    global SessionLocal
    if SessionLocal is None:
        SessionLocal = create_session_factory()
    return SessionLocal

