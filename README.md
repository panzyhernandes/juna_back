# juna_back

API da JUNA. Cadastro, saldo de moedas e compras. O banco fica no Supabase e a API sobe no Render.

Variáveis: `DATABASE_URL`, `JWT_SECRET` e `CORS_ORIGINS`. O exemplo está em `.env.example`.

Na subida, a API cria as tabelas quando `DATABASE_URL` aponta para o Postgres.
