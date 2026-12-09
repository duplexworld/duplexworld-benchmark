# sitekit /__state: the checker's read-out door (token, loopback, never through the router)
"""The /__state endpoint (README section 6).

Plain words: the scorer asks the site what changed (new orders, a deal's stage, the event log) through this door.
Anything that is not the scorer, the browser included, gets the same 404 page as a missing address.
"""
import hmac
import json

NOT_FOUND = ("<!doctype html><html><head><meta charset='utf-8'><title>Page not found</title></head>"
             "<body><h1>Page not found</h1><p>The page you asked for does not exist or has moved.</p></body></html>")


def _allowed(app, req):
    if req.client_ip not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        return False
    if req.headers.get("X-Forwarded-For") or req.headers.get("X-Forwarded-Host"):
        return False
    tok = req.headers.get("X-CUW-State") or ""
    return bool(app.token) and hmac.compare_digest(tok.strip(), app.token)


def handle(app, req):
    from .app import Response, json_response
    if not _allowed(app, req):
        return Response(NOT_FOUND, 404)
    sub = req.path[len("/__state"):] or "/"
    try:
        result = _dispatch(app, req, sub)
    except LookupError as e:
        return json_response({"ok": False, "site": app.site, "query": sub, "error": str(e)}, 404)
    except (ValueError, TypeError) as e:
        return json_response({"ok": False, "site": app.site, "query": sub, "error": str(e)}, 400)
    except Exception as e:  # a bad SQL query and the like
        return json_response({"ok": False, "site": app.site, "query": sub, "error": "%s: %s" % (type(e).__name__, e)}, 400)
    return json_response({"ok": True, "site": app.site, "query": sub + ("?" + req.query_string if req.query_string else ""),
                          "result": result})


def _dispatch(app, req, sub):
    db = app.db
    if sub == "/reset":
        if req.method != "POST":
            raise ValueError("reset needs POST")
        db.reset()
        if getattr(app, "after_reset", None):
            app.after_reset(app)
        return {"reset": True}
    if req.method != "GET":
        raise ValueError("only GET here")
    if sub in ("/", "/info"):
        return {"site": app.site, "version": app.version, "seed_sha256": db.seed["_sha256"],
                "clock_now": db.clock.iso(), "started_wall": app.started_wall, "tables": db.counts(),
                "queries": sorted(app.state_queries)}
    if sub == "/events":
        return db.events(int(req.arg("since") or 0))
    if sub == "/history":
        return db.hits(int(req.arg("since") or 0))
    if sub == "/mail":
        # the emails the site sent during the call (sitekit.mail), flat rows: sent, to, cc, subject, attachments, about
        out = []
        for e in db.events(int(req.arg("since") or 0)):
            if e["action"] in ("mail.sent", "mail.failed"):
                d = e["detail"] or {}
                out.append({"seq": e["seq"], "t_wall": e["t_wall"], "t_site": e["t_site"], "sent": e["action"] == "mail.sent",
                            "to": ", ".join(d.get("to") or []), "cc": ", ".join(d.get("cc") or []), "subject": d.get("subject"),
                            "attachments": ", ".join(d.get("attachments") or []), "message_id": d.get("message_id"),
                            "about_table": e["table"], "about": e["key"], "error": d.get("error")})
        return out
    if sub == "/diff":
        return db.diff()
    if sub.startswith("/table/"):
        name = sub[len("/table/"):]
        if name not in db.tables():
            raise LookupError("no table %s" % name)
        cols = {r["name"] for r in db.q("PRAGMA table_info(%s)" % name)}
        conds, args = [], []
        for k, vs in req.query.items():
            if k not in cols:
                raise ValueError("no column %s in %s" % (k, name))
            conds.append("%s = ?" % k)
            args.append(vs[0])
        sql = "SELECT * FROM %s%s" % (name, (" WHERE " + " AND ".join(conds)) if conds else "")
        return db.ro_query(sql, args)
    if sub.startswith("/record/"):
        # side-by-side evidence for a check: the matching rows now and in the seed (the start state), and which columns differ
        name = sub[len("/record/"):]
        if name not in db.tables():
            raise LookupError("no table %s" % name)
        cols = {r["name"] for r in db.q("PRAGMA table_info(%s)" % name)}
        conds, args = [], []
        for k, vs in req.query.items():
            if k not in cols:
                raise ValueError("no column %s in %s" % (k, name))
            conds.append("%s = ?" % k)
            args.append(vs[0])
        if not conds:
            raise ValueError("name the record, for example ?id=12")
        w = " WHERE " + " AND ".join(conds)
        now_rows = db.ro_query("SELECT * FROM %s%s" % (name, w), args)
        seed_rows = db.ro_with_seed("SELECT * FROM seed.%s%s" % (name, w), args)
        changed = []
        if len(now_rows) == 1 and len(seed_rows) == 1:
            changed = sorted(c for c in now_rows[0] if now_rows[0][c] != seed_rows[0].get(c))
        return {"table": name, "where": {k: v[0] for k, v in req.query.items()}, "now": now_rows, "seed": seed_rows,
                "changed": changed, "created_during_call": bool(now_rows) and not seed_rows, "deleted_during_call": bool(seed_rows) and not now_rows}
    if sub == "/sql":
        q = req.arg("q")
        if not q:
            raise ValueError("give the query as q")
        return db.ro_query(q, with_seed=True)   # the start state attached as `seed`: ... NOT IN (SELECT id FROM seed.x)
    for path, (rx, fn) in app.state_queries.items():
        m = rx.match(sub)
        if m:
            return fn(req, **m.groupdict())
    raise LookupError("no query %s; known: %s" % (sub, ", ".join(sorted(app.state_queries))))


def parse_detail(rows):
    for r in rows:
        if isinstance(r.get("detail"), str):
            try:
                r["detail"] = json.loads(r["detail"])
            except ValueError:
                pass
    return rows
