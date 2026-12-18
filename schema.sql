create extension if not exists pgcrypto;

create table if not exists customers (
  id text primary key,
  name text not null,
  email text not null unique,
  password_hash text,
  google_id text unique,
  coins integer not null default 0 check (coins >= 0),
  created_at timestamptz not null default now()
);

create table if not exists purchases (
  id text primary key,
  customer_id text not null references customers(id),
  total_coins integer not null check (total_coins > 0),
  created_at timestamptz not null default now()
);

create index if not exists purchases_customer_idx on purchases (customer_id);

create table if not exists purchase_items (
  id text primary key,
  purchase_id text not null references purchases(id) on delete cascade,
  product_id text not null,
  name text not null,
  qty integer not null check (qty > 0),
  coin_price integer not null check (coin_price > 0)
);
