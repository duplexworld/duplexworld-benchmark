# sitekit database: build SQLite from schema plus seed.json, reset, event log, diff against the seed
"""The site database.

Plain words: the seed (data/sites/<site>/seed.json) is poured into a fresh SQLite file once (`seed.db`), and the live
database (`site.db`) starts as a copy of it. Resetting copies it again. Every write a page makes is also written to
an event log, and `diff` compares the live database with the seed, table by table, so the scorer can see exactly
what changed.
"""
import datetime as _dt
import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time

INTERNAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS _events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  t_wall REAL NOT NULL,
  t_site TEXT NOT NULL,
  actor TEXT,
  action TEXT NOT NULL,
  tbl TEXT,
  key TEXT,
  detail TEXT
);
CREATE TABLE IF NOT EXISTS _sessions (
  sid TEXT PRIMARY KEY,
  account TEXT,
  data TEXT NOT NULL DEFAULT '{}',
  created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS _meta (
  k TEXT PRIMARY KEY,
  v TEXT
);
CREATE TABLE IF NOT EXISTS _hits (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  t_wall REAL NOT NULL,
  t_site TEXT NOT NULL,
  method TEXT NOT NULL,
  path TEXT NOT NULL,
  status INTEGER,
  actor TEXT
);
"""
INTERNAL_TABLES = ("_events", "_sessions", "_meta", "_hits", "sqlite_sequence")


class Clock:
    """The site clock: `anchor` at server start, then forward in real time."""

    def __init__(self, anchor_iso=None):
        if anchor_iso:
            self.anchor = _dt.datetime.fromisoformat(anchor_iso)
        else:
            self.anchor = _dt.datetime.now().replace(microsecond=0)
        self._t0 = time.monotonic()

    def now(self):
        return (self.anchor + _dt.timedelta(seconds=time.monotonic() - self._t0)).replace(microsecond=0)

    def today(self):
        return self.now().date()

    def iso(self):
        return self.now().isoformat(timespec="seconds")


def _dict_factory(cur, row):
    return {d[0]: row[i] for i, d in enumerate(cur.description)}


def read_seed(seed_dir):
    """seed.json (and overlay.json when present) as a dict, with the sha256 of seed.json."""
    path = os.path.join(seed_dir, "seed.json")
    with open(path, "rb") as f:
        raw = f.read()
    seed = json.loads(raw.decode("utf-8"))
    seed.setdefault("meta", {})
    seed.setdefault("tables", {})
    seed["_sha256"] = hashlib.sha256(raw).hexdigest()
    ov = os.path.join(seed_dir, "overlay.json")
    if os.path.isfile(ov):
        with open(ov, "rb") as f:
            raw_ov = f.read()
        seed["_overlay"] = json.loads(raw_ov.decode("utf-8"))
        seed["meta"].update(seed["_overlay"].get("meta") or {})
        seed["_sha256"] = hashlib.sha256(raw + raw_ov).hexdigest()
    return seed


def build_db(path, schema_sql, seed):
    """A new SQLite file at `path`: internal tables, the site schema, the seed rows, then the overlay."""
    tmp = path + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect(tmp)
    try:
        con.executescript(INTERNAL_SCHEMA)
        con.executescript(schema_sql)
        for table, rows in seed["tables"].items():
            _insert_rows(con, table, rows, replace=False)
        for table, rows in ((seed.get("_overlay") or {}).get("tables") or {}).items():
            _insert_rows(con, table, rows, replace=True)
        con.execute("INSERT OR REPLACE INTO _meta (k, v) VALUES ('seed_sha256', ?)", (seed["_sha256"],))
        con.execute("INSERT OR REPLACE INTO _meta (k, v) VALUES ('meta', ?)", (json.dumps(seed["meta"]),))
        con.commit()
    finally:
        con.close()
    os.replace(tmp, path)


def _insert_rows(con, table, rows, replace):
    verb = "INSERT OR REPLACE" if replace else "INSERT"
    for row in rows:
        cols = list(row.keys())
        vals = [json.dumps(v) if isinstance(v, (dict, list)) else v for v in row.values()]
        con.execute("%s INTO %s (%s) VALUES (%s)" % (verb, table, ", ".join(cols), ", ".join("?" * len(cols))), vals)


class Database:
    """The live database of one site, its seed copy and the event log."""

    def __init__(self, state_dir, seed_dir, schema_sql, site):
        self.state_dir = state_dir
        self.seed_dir = seed_dir
        self.schema_sql = schema_sql
        self.site = site
        self.seed = read_seed(seed_dir)
        self.meta = self.seed["meta"]
        self.seed_path = os.path.join(state_dir, "seed.db")
        self.live_path = os.path.join(state_dir, "site.db")
        self.lock = threading.RLock()
        self.clock = Clock(self.meta.get("clock_anchor"))
        self.con = None
        os.makedirs(state_dir, exist_ok=True)
        self.ensure()

    # life cycle
    def ensure(self):
        """Build seed.db when it is missing or from another seed; create site.db from it when missing."""
        if not self._seed_db_current():
            build_db(self.seed_path, self.schema_sql, self.seed)
            if os.path.exists(self.live_path):
                os.remove(self.live_path)
        if not os.path.exists(self.live_path):
            shutil.copyfile(self.seed_path, self.live_path)
        self._open()

    def _seed_db_current(self):
        if not os.path.exists(self.seed_path):
            return False
        try:
            con = sqlite3.connect("file:%s?mode=ro" % self.seed_path, uri=True)
            try:
                row = con.execute("SELECT v FROM _meta WHERE k='seed_sha256'").fetchone()
            finally:
                con.close()
        except sqlite3.Error:
            return False
        return bool(row) and row[0] == self.seed["_sha256"]

    def _open(self):
        if self.con is not None:
            self.con.close()
        self.con = sqlite3.connect(self.live_path, check_same_thread=False, isolation_level=None)
        self.con.row_factory = _dict_factory
        self.con.execute("PRAGMA foreign_keys = ON")

    def reset(self):
        """Back to the seed: site.db replaced by a fresh copy of seed.db (sessions and events emptied with it)."""
        with self.lock:
            if self.con is not None:
                self.con.close()
                self.con = None
            build_db(self.seed_path, self.schema_sql, self.seed)
            shutil.copyfile(self.seed_path, self.live_path)
            self._open()

    def close(self):
        with self.lock:
            if self.con is not None:
                self.con.close()
                self.con = None

    # queries
    def q(self, sql, args=()):
        with self.lock:
            return self.con.execute(sql, args).fetchall()

    def q1(self, sql, args=()):
        with self.lock:
            return self.con.execute(sql, args).fetchone()

    def val(self, sql, args=(), default=None):
        row = self.q1(sql, args)
        if not row:
            return default
        v = list(row.values())[0]
        return default if v is None else v

    def ex(self, sql, args=()):
        """Run one write; returns lastrowid."""
        with self.lock:
            cur = self.con.execute(sql, args)
            return cur.lastrowid

    def insert(self, table, row):
        cols = list(row.keys())
        return self.ex("INSERT INTO %s (%s) VALUES (%s)" % (table, ", ".join(cols), ", ".join("?" * len(cols))),
                       [row[c] for c in cols])

    def update(self, table, where, values):
        sets = ", ".join("%s = ?" % c for c in values)
        conds = " AND ".join("%s = ?" % c for c in where)
        return self.ex("UPDATE %s SET %s WHERE %s" % (table, sets, conds), list(values.values()) + list(where.values()))

    def transaction(self):
        return _Tx(self)

    # event log
    def log(self, actor, action, table=None, key=None, detail=None):
        self.ex("INSERT INTO _events (t_wall, t_site, actor, action, tbl, key, detail) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (time.time(), self.clock.iso(), actor, action, table, None if key is None else str(key),
                 json.dumps(detail, sort_keys=True) if detail is not None else None))

    def hit(self, method, path, status, actor):
        """One page served (the browser's history, as the site saw it)."""
        self.ex("INSERT INTO _hits (t_wall, t_site, method, path, status, actor) VALUES (?, ?, ?, ?, ?, ?)",
                (time.time(), self.clock.iso(), method, path, status, actor))

    def hits(self, since=0):
        return self.q("SELECT seq, t_wall, t_site, method, path, status, actor FROM _hits WHERE seq > ? ORDER BY seq",
                      (int(since),))

    def stamp(self, rows, table, key="id"):
        """Add the real wall-clock times of the first and last logged write to each row (`t_wall`, `t_wall_last`), so
 a checker can line a record up with the call; the site's own dates (`created_at`) follow the site clock."""
        for r in rows:
            k = r.get(key)
            row = self.q1("SELECT MIN(t_wall) AS a, MAX(t_wall) AS b FROM _events WHERE tbl = ? AND key = ?", (table, None if k is None else str(k)))
            r["t_wall"] = row["a"] if row else None
            r["t_wall_last"] = row["b"] if row else None
        return rows

    def events(self, since=0):
        rows = self.q("SELECT seq, t_wall, t_site, actor, action, tbl AS 'table', key, detail FROM _events "
                      "WHERE seq > ? ORDER BY seq", (int(since),))
        for r in rows:
            if r["detail"]:
                try:
                    r["detail"] = json.loads(r["detail"])
                except ValueError:
                    pass
        return rows

    # read-only access for the checker
    def ro_query(self, sql, args=(), with_seed=False):
        """One SELECT or WITH query on the live database, opened read-only; with_seed attaches the seed as `seed`."""
        s = sql.strip().rstrip(";").strip()
        head = s.split(None, 1)[0].lower() if s else ""
        if head not in ("select", "with") or ";" in s:
            raise ValueError("only one SELECT or WITH query is allowed")
        con = sqlite3.connect("file:%s?mode=ro" % self.live_path, uri=True)
        con.row_factory = _dict_factory
        try:
            if with_seed:
                con.execute("ATTACH DATABASE ? AS seed", ("file:%s?mode=ro" % self.seed_path,))
            return con.execute(s, args).fetchall()
        finally:
            con.close()

    def ro_with_seed(self, sql, args=()):
        """A read-only query on the live database with the seed attached as `seed` (for "created during the call")."""
        con = sqlite3.connect("file:%s?mode=ro" % self.live_path, uri=True)
        con.row_factory = _dict_factory
        try:
            con.execute("ATTACH DATABASE ? AS seed", ("file:%s?mode=ro" % self.seed_path,))
            return con.execute(sql, args).fetchall()
        finally:
            con.close()

    def tables(self):
        names = [r["name"] for r in self.q("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return [n for n in names if n not in INTERNAL_TABLES]

    def counts(self):
        return {t: self.val("SELECT COUNT(*) FROM %s" % t, default=0) for t in self.tables()}

    def diff(self):
        """Per table: rows inserted, updated (changed columns, before and after) and deleted, against seed.db."""
        out = {}
        seed = sqlite3.connect("file:%s?mode=ro" % self.seed_path, uri=True)
        seed.row_factory = _dict_factory
        try:
            for t in self.tables():
                pk = [r["name"] for r in sorted(self.q("PRAGMA table_info(%s)" % t), key=lambda r: r["pk"]) if r["pk"]]
                key_sql = ", ".join(pk) if pk else "rowid"
                key_cols = pk or ["rowid"]
                sel = "SELECT %s%s FROM %s" % ("" if pk else "rowid, ", "*", t)
                before = {tuple(r[c] for c in key_cols): r for r in seed.execute(sel).fetchall()}
                after = {tuple(r[c] for c in key_cols): r for r in self.q(sel)}
                ins = [after[k] for k in after if k not in before]
                dele = [before[k] for k in before if k not in after]
                upd = []
                for k in after:
                    if k in before and after[k] != before[k]:
                        ch = {c: {"before": before[k].get(c), "after": after[k][c]}
                              for c in after[k] if before[k].get(c) != after[k][c]}
                        upd.append({"key": dict(zip(key_cols, k)), "changed": ch})
                if ins or dele or upd:
                    out[t] = {"key": key_sql, "inserted": ins, "updated": upd, "deleted": dele}
        finally:
            seed.close()
        return out


class _Tx:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.lock.acquire()
        self.db.con.execute("BEGIN")
        return self.db

    def __exit__(self, et, ev, tb):
        try:
            if et is None:
                self.db.con.execute("COMMIT")
            else:
                self.db.con.execute("ROLLBACK")
        finally:
            self.db.lock.release()
        return False
