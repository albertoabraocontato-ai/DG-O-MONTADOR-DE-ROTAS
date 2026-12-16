"""Persistência: SQLite (arquivo local, zero configuração) ou PostgreSQL (DATABASE_URL).

Na hospedagem gratuita (Render free) o disco é apagado a cada reinício, então lá usamos um
Postgres gratuito (Neon) via DATABASE_URL – é isso que mantém a memória da IA entre os dias.

Tabelas:
  planos         – um plano = um turno de um dia (itens, rotas, benchmark) em JSON
  memorias       – regras/preferências aprendidas pela IA (editáveis pelo usuário)
  chat_mensagens – histórico de conversa por plano
  geocache       – endereço normalizado -> coordenadas (inclui correções manuais)
"""
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager

from . import config

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS planos (
    id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    turno TEXT NOT NULL,
    estado TEXT NOT NULL,           -- JSON com origem, itens, rotas, benchmark
    criado_em REAL NOT NULL,
    atualizado_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS memorias (
    id TEXT PRIMARY KEY,
    tipo TEXT NOT NULL,             -- ver memory.TIPOS
    escopo TEXT NOT NULL DEFAULT 'global',  -- global | turno:06:00 | bairro:X ...
    conteudo TEXT NOT NULL,         -- frase legível ("Santo Agostinho fica no eixo Sul")
    dados TEXT NOT NULL DEFAULT '{}', -- JSON estruturado aplicado pelo motor
    ativo INTEGER NOT NULL DEFAULT 1,
    origem TEXT,                    -- 'chat' | 'manual' | 'edicao'
    vezes_aplicada INTEGER NOT NULL DEFAULT 0,
    criado_em REAL NOT NULL,
    atualizado_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_mensagens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plano_id TEXT,
    papel TEXT NOT NULL,            -- user | assistant
    texto TEXT NOT NULL,
    acoes TEXT NOT NULL DEFAULT '[]',
    criado_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS geocache (
    chave TEXT PRIMARY KEY,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    fonte TEXT NOT NULL,            -- google | nominatim | manual
    precisao TEXT,                  -- exato | rua | bairro | aproximado
    endereco_formatado TEXT,
    atualizado_em REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS uso_api (
    chave TEXT PRIMARY KEY,         -- ex.: google_matriz:2026-12 (contador mensal para ficar na cota grátis)
    total INTEGER NOT NULL DEFAULT 0
);
"""


class _PgConn:
    """Adaptador mínimo para o Postgres falar a mesma 'língua' do sqlite3 usada no código."""

    def __init__(self, url):
        self.url = url
        self._c = None

    def _conn(self):
        import psycopg
        from psycopg.rows import dict_row
        if self._c is None or self._c.closed:
            self._c = psycopg.connect(self.url, autocommit=True, row_factory=dict_row)
        return self._c

    @staticmethod
    def _sql(q):
        return q.replace("?", "%s")

    def execute(self, q, params=()):
        import psycopg
        for tentativa in (1, 2):  # Neon desliga conexões ociosas: reconecta uma vez
            try:
                return self._conn().execute(self._sql(q), params)
            except psycopg.OperationalError:
                self._c = None
                if tentativa == 2:
                    raise

    def executemany(self, q, seq):
        with self._conn().cursor() as cur:
            cur.executemany(self._sql(q), seq)

    def executescript(self, script):
        for stmt in [x.strip() for x in script.split(";") if x.strip()]:
            self.execute(stmt)

    def commit(self):
        pass

    def rollback(self):
        pass


def _schema(pg: bool):
    if not pg:
        return SCHEMA
    s = SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
    s = re.sub(r"\bREAL\b", "DOUBLE PRECISION", s)
    return re.sub(r"--[^\n]*", "", s)


def _connect():
    url = os.getenv("DATABASE_URL", "")
    if url.startswith(("postgres://", "postgresql://")):
        c = _PgConn(url)
        c.executescript(_schema(True))
        return c
    c = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.executescript(_schema(False))
    c.commit()
    return c


_conn = None


def conn():
    global _conn
    if _conn is None:
        _conn = _connect()
    return _conn


def reset_for_tests(path: str):
    global _conn
    config.DB_PATH = path
    _conn = None
    c = conn()
    if isinstance(c, _PgConn):
        c.execute("TRUNCATE planos, memorias, chat_mensagens, geocache, uso_api")


@contextmanager
def tx():
    with _lock:
        c = conn()
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise


def new_id() -> str:
    return uuid.uuid4().hex[:12]


# ---------------- planos ----------------
def salvar_plano(plano: dict) -> dict:
    agora = time.time()
    plano.setdefault("id", new_id())
    plano.setdefault("criado_em", agora)
    plano["atualizado_em"] = agora
    with tx() as c:
        c.execute(
            "INSERT INTO planos(id,data,turno,estado,criado_em,atualizado_em) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET data=excluded.data, turno=excluded.turno, "
            "estado=excluded.estado, atualizado_em=excluded.atualizado_em",
            (plano["id"], plano["data"], plano["turno"], json.dumps(plano, ensure_ascii=False),
             plano["criado_em"], agora),
        )
    return plano


def obter_plano(plano_id: str):
    r = conn().execute("SELECT estado FROM planos WHERE id=?", (plano_id,)).fetchone()
    return json.loads(r["estado"]) if r else None


def listar_planos(limite=30):
    rows = conn().execute(
        "SELECT id,data,turno,atualizado_em FROM planos ORDER BY atualizado_em DESC LIMIT ?", (limite,)
    ).fetchall()
    return [dict(r) for r in rows]


# ---------------- chat ----------------
def add_msg(plano_id, papel, texto, acoes=None):
    with tx() as c:
        c.execute(
            "INSERT INTO chat_mensagens(plano_id,papel,texto,acoes,criado_em) VALUES(?,?,?,?,?)",
            (plano_id, papel, texto, json.dumps(acoes or [], ensure_ascii=False), time.time()),
        )


def historico(plano_id, limite=30):
    rows = conn().execute(
        "SELECT papel,texto,acoes,criado_em FROM chat_mensagens WHERE plano_id = ? "
        "ORDER BY id DESC LIMIT ?", (plano_id, limite)
    ).fetchall()
    out = [dict(r) | {"acoes": json.loads(r["acoes"])} for r in rows]
    return list(reversed(out))


# ---------------- geocache ----------------
def geocache_get(chave):
    r = conn().execute("SELECT * FROM geocache WHERE chave=?", (chave,)).fetchone()
    return dict(r) if r else None


def geocache_put(chave, lat, lng, fonte, precisao=None, endereco_formatado=None):
    with tx() as c:
        c.execute(
            "INSERT INTO geocache(chave,lat,lng,fonte,precisao,endereco_formatado,atualizado_em) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(chave) DO UPDATE SET lat=excluded.lat, lng=excluded.lng, "
            "fonte=excluded.fonte, precisao=excluded.precisao, endereco_formatado=excluded.endereco_formatado, "
            "atualizado_em=excluded.atualizado_em",
            (chave, lat, lng, fonte, precisao, endereco_formatado, time.time()),
        )


# ---------------- uso de APIs pagas (cota grátis mensal) ----------------
def uso_get(chave) -> int:
    r = conn().execute("SELECT total FROM uso_api WHERE chave=?", (chave,)).fetchone()
    return int(r["total"] if isinstance(r, dict) or hasattr(r, "keys") else r[0]) if r else 0


def uso_add(chave, n: int):
    with tx() as c:
        c.execute("INSERT INTO uso_api(chave,total) VALUES(?,?) "
                  "ON CONFLICT(chave) DO UPDATE SET total=uso_api.total+excluded.total", (chave, int(n)))
