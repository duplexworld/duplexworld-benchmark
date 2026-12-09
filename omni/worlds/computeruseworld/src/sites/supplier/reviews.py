# Tarnwick Supply ratings, reviews and questions: the product page sections, the full lists and the forms
"""What other buyers say.

Plain words: each product shows its star rating with a bar per star level, a few reviews from other businesses, and
questions buyers asked with Tarnwick's answers. There are full pages for all reviews (sorted and filtered) and all
questions, a form to write a review and one to ask a question (both wait for Tarnwick to check them before they
appear for everyone), and a Helpful button on each review and answer.
"""
from sitekit.app import redirect, not_found
from sitekit.html import esc, fdate, plural, field, textarea, select, radios, pager, paginate, stars
from core import app, page, product, now_iso, today

REVIEW_SORTS = [("helpful", "Most helpful"), ("newest", "Newest"), ("highest", "Highest rating"), ("lowest", "Lowest rating")]
RATING_WORDS = {5: "5 stars: Excellent", 4: "4 stars: Good", 3: "3 stars: Average", 2: "2 stars: Poor", 1: "1 star: Terrible"}


def summary(db, sku):
    s = db.q1("SELECT * FROM rating_summary WHERE sku = ?", (sku,)) or {}
    hist = {k: s.get("s%d" % k, 0) or 0 for k in range(1, 6)}
    n = sum(hist.values())
    avg = (sum(k * c for k, c in hist.items()) / float(n)) if n else None
    pub = db.q("SELECT recommend FROM reviews WHERE sku = ? AND status = 'Published' AND recommend IS NOT NULL", (sku,))
    rec = round(100.0 * sum(1 for r in pub if r["recommend"]) / len(pub)) if pub else None
    return {"n": n, "avg": avg, "hist": hist, "recommend_pct": rec,
            "written": db.val("SELECT COUNT(*) FROM reviews WHERE sku = ? AND status = 'Published'", (sku,), 0),
            "questions": db.val("SELECT COUNT(*) FROM questions WHERE sku = ? AND status != 'Hidden'", (sku,), 0)}


def rating_line(db, sku, link=True):
    """'4.3 stars, 19 ratings' for cards and the product header."""
    s = summary(db, sku)
    if not s["n"]:
        return '<span class="muted">No ratings yet</span>'
    txt = '%s <span>%.1f</span> <span class="muted">(%s)</span>' % (stars(s["avg"]), s["avg"], plural(s["n"], "rating"))
    return ('<a class="rating-link" href="/product/%s/reviews">%s</a>' % (esc(sku), txt)) if link else txt


def _hist_html(s):
    rows = []
    for k in range(5, 0, -1):
        c = s["hist"][k]
        pct = (100.0 * c / s["n"]) if s["n"] else 0
        rows.append('<div class="hbar"><span class="hk">%d star%s</span><span class="ht"><span style="width:%.0f%%"></span></span>'
                    '<span class="hv">%s</span></div>' % (k, "" if k == 1 else "s", pct, "{:,}".format(c)))
    return '<div class="hist">%s</div>' % "".join(rows)


def _review_html(r, voted=False):
    badges = []
    if r["verified"]:
        badges.append('<span class="vbadge">Verified purchase</span>')
    if r["status"] != "Published":
        badges.append('<span class="st st-pending-approval">Waiting for review</span>')
    who = ", ".join(x for x in (r["author_title"], r["org_kind"]) if x)
    rec = ""
    if r["recommend"] == 1:
        rec = '<div class="rec yes">Yes, I recommend this product.</div>'
    elif r["recommend"] == 0:
        rec = '<div class="rec no">No, I would not recommend this product.</div>'
    helpful = ""
    if r["status"] == "Published":
        helpful = ('<form class="helpful" method="post" action="/reviews/%d/helpful"><span class="muted">Was this review helpful?</span> '
                   '<button class="btn small" type="submit"%s>Helpful (%d)</button></form>' % (
                       r["id"], " disabled" if voted else "", r["helpful"] or 0))
    return ('<article class="review"><div class="rv-head">%s <strong class="rv-title">%s</strong></div>'
            '<div class="rv-by">%s%s%s | %s %s</div><p>%s</p>%s%s</article>') % (
        stars(r["rating"]), esc(r["title"]), esc(r["author"]), (", " + esc(who)) if who else "",
        (", " + esc(r["location"])) if r["location"] else "", esc(fdate(r["posted"])), " ".join(badges), esc(r["body"]), rec, helpful)


def _voted(db, uid, kind):
    return {r["item_id"] for r in db.q("SELECT item_id FROM helpful_votes WHERE kind = ? AND user_id = ?", (kind, uid))}


def _question_html(q, voted=False):
    ans = ""
    if q["answer"]:
        ans = ('<div class="qa-a"><span class="qa-k">A:</span> %s<div class="muted" style="font-size:13px">%s, %s | '
               '<form class="helpful inline" method="post" action="/questions/%d/helpful"><button class="btn link" type="submit"%s>Helpful (%d)</button></form></div></div>'
               % (esc(q["answer"]), esc(q["answered_by"]), esc(fdate(q["answered"])), q["id"], " disabled" if voted else "", q["helpful"] or 0))
    else:
        ans = '<div class="qa-a muted">%s</div>' % ("Waiting for an answer from Tarnwick." if q["status"] != "Waiting for review" else
                                                     "Your question is waiting for review.")
    return ('<div class="qa"><div class="qa-q"><span class="qa-k">Q:</span> <strong>%s</strong><div class="muted" style="font-size:13px">Asked by %s on %s</div></div>%s</div>'
            % (esc(q["question"]), esc(q["asked_by"]), esc(fdate(q["asked"])), ans))


def _visible_reviews_sql(uid):
    return "(status = 'Published' OR user_id = %d)" % int(uid)


def product_sections(req, p):
    """The Reviews and Questions sections of a product page (ids reviews and questions)."""
    db = req.db
    sku = p["sku"]
    uid = req.account["id"]
    s = summary(db, sku)
    voted = _voted(db, uid, "review")
    top = db.q("SELECT * FROM reviews WHERE sku = ? AND " + _visible_reviews_sql(uid) +
               " ORDER BY status != 'Published' DESC, helpful DESC, posted DESC LIMIT 3", (sku,))
    if s["n"]:
        head = ('<div class="rv-summary"><div class="big">%.1f</div><div>%s<div class="muted">Based on %s</div>%s</div></div>'
                % (s["avg"], stars(s["avg"]), plural(s["n"], "rating"),
                   ('<div style="font-size:14px;margin-top:4px">%d%% of reviewers recommend this product</div>' % s["recommend_pct"])
                   if s["recommend_pct"] is not None else ""))
        rv = (head + _hist_html(s) + "".join(_review_html(r, r["id"] in voted) for r in top) +
              '<div class="actions"><a class="btn" href="/product/%s/reviews">See all %s</a> <a class="btn" href="/product/%s/review">Write a review</a></div>'
              % (esc(sku), plural(s["written"], "review"), esc(sku)))
    else:
        rv = ('<p>No one has rated this product yet.</p><div class="actions"><a class="btn" href="/product/%s/review">Write a review</a></div>'
              % esc(sku))
    qvoted = _voted(db, uid, "question")
    qs = db.q("SELECT * FROM questions WHERE sku = ? AND (status IN ('Answered', 'Waiting for an answer') OR user_id = ?) "
              "ORDER BY answer IS NULL, helpful DESC, asked DESC LIMIT 3", (sku, uid))
    qa = "".join(_question_html(q, q["id"] in qvoted) for q in qs) or '<p class="muted">No questions yet.</p>'
    qa += ('<div class="actions"><a class="btn" href="/product/%s/questions">%s</a></div>'
           '<form method="post" action="/product/%s/questions" class="ask">%s<button class="btn" type="submit">Ask a question</button></form>'
           % (esc(sku), "See all %s" % plural(s["questions"], "question") if s["questions"] else "Questions page", esc(sku),
              textarea("Your question", "question", "", rows=2, fid="ask_q", hint="Tarnwick's product team answers within two business days.")))
    return ('<div class="card" id="reviews"><h2>Ratings and reviews</h2>%s</div>'
            '<div class="card" id="questions"><h2>Questions and answers</h2>%s</div>') % (rv, qa)


def _prod_or_404(req, sku):
    p = product(req.db, sku)
    if not p:
        raise not_found()
    return p


def _crumbs(db, p, last):
    dept = db.q1("SELECT * FROM categories WHERE id = ?", (p["dept_id"],))
    return [("Shop by department", "/catalog"), (dept["name"], "/c/" + dept["slug"]), (p["category"], "/c/" + p["category_slug"]),
            (p["name"], "/product/" + p["sku"]), (last,)]


@app.get("/product/<sku>/reviews")
def all_reviews(req, sku):
    db = req.db
    p = _prod_or_404(req, sku)
    uid = req.account["id"]
    sort = req.arg("sort") or "helpful"
    star = req.int_arg("stars", 0, 0, 5)
    verified = req.arg("verified") == "1"
    where, args = ["sku = ?", _visible_reviews_sql(uid)], [p["sku"]]
    if star:
        where.append("rating = ?")
        args.append(star)
    if verified:
        where.append("verified = 1")
    order = {"newest": "posted DESC, id DESC", "highest": "rating DESC, helpful DESC", "lowest": "rating ASC, helpful DESC"}.get(sort, "helpful DESC, posted DESC")
    total = db.val("SELECT COUNT(*) FROM reviews WHERE " + " AND ".join(where), args, 0)
    pg, pages, off = paginate(total, req.int_arg("page", 1, 1), 10)
    rows = db.q("SELECT * FROM reviews WHERE " + " AND ".join(where) + " ORDER BY " + order + " LIMIT 10 OFFSET ?", args + [off])
    s = summary(db, p["sku"])
    voted = _voted(db, uid, "review")
    star_opts = [(0, "All ratings")] + [(k, RATING_WORDS[k].split(":")[0] + " only") for k in range(5, 0, -1)]
    filters = ('<form class="toolbar" method="get" action="/product/%s/reviews" style="gap:14px;justify-content:flex-start">%s%s'
               '<div class="check" style="align-self:end"><input type="checkbox" id="rv_ver" name="verified" value="1"%s> <label for="rv_ver">Verified purchases only</label></div>'
               '<button class="btn small dark" type="submit">Show</button></form>') % (
        esc(p["sku"]), select("Sort by", "sort", REVIEW_SORTS, sort, fid="rv_sort"), select("Rating", "stars", star_opts, star, fid="rv_stars"),
        " checked" if verified else "")
    body = ('<h1>Reviews of %s</h1><div class="cols-r"><div>%s%s%s</div><div class="card"><h2>Overall</h2>%s%s'
            '<div class="actions"><a class="btn primary" href="/product/%s/review">Write a review</a> <a class="btn" href="/product/%s">Back to the product</a></div></div></div>') % (
        esc(p["name"]), filters, "".join(_review_html(r, r["id"] in voted) for r in rows) or '<div class="empty"><h3>No reviews match</h3></div>',
        pager(req, pg, pages, total, 10, "reviews"),
        ('<div class="rv-summary"><div class="big">%.1f</div><div>%s<div class="muted">%s</div></div></div>' % (s["avg"], stars(s["avg"]), plural(s["n"], "rating")))
        if s["n"] else "<p>No ratings yet.</p>", _hist_html(s) if s["n"] else "", esc(p["sku"]), esc(p["sku"]))
    return page(req, "Reviews of " + p["name"], body, active="catalog", crumbs=_crumbs(db, p, "Reviews"))


def _review_form(req, p, v, errs):
    body = ('<h1>Write a review</h1><p class="muted">%s, item %s</p><div class="card" style="max-width:720px"><form method="post" action="/product/%s/review">'
            '%s%s%s%s<p class="hint">Reviews show your first name, last initial and job title. Tarnwick checks every review before it appears, '
            'usually within two business days.</p><div class="actions"><button class="btn primary" type="submit">Submit review</button>'
            '<a class="btn" href="/product/%s">Cancel</a></div></form></div>') % (
        esc(p["name"]), esc(p["sku"]), esc(p["sku"]),
        select("Rating", "rating", [(k, RATING_WORDS[k]) for k in range(5, 0, -1)], v.get("rating", ""), required=True, error=errs.get("rating"), blank="Choose a rating"),
        field("Review title", "title", v.get("title", ""), required=True, error=errs.get("title"), maxlength="120"),
        textarea("Your review", "body", v.get("body", ""), required=True, rows=6, error=errs.get("body"),
                 hint="What did you buy it for, and how has it worked out? At least 30 characters."),
        radios("Would you recommend this product?", "recommend", [("1", "Yes"), ("0", "No")], v.get("recommend", "")) +
        ('<div class="field-error">%s</div>' % esc(errs["recommend"]) if errs.get("recommend") else ""), esc(p["sku"]))
    return page(req, "Write a review", body, active="catalog", crumbs=_crumbs(req.db, p, "Write a review"))


@app.get("/product/<sku>/review")
def review_form(req, sku):
    return _review_form(req, _prod_or_404(req, sku), {}, {})


@app.post("/product/<sku>/review")
def review_post(req, sku):
    db = req.db
    p = _prod_or_404(req, sku)
    v = {k: req.field(k) for k in ("rating", "title", "body", "recommend")}
    errs = {}
    if v["rating"] not in ("1", "2", "3", "4", "5"):
        errs["rating"] = "Choose a rating from 1 to 5 stars."
    if not v["title"]:
        errs["title"] = "Give your review a title."
    elif len(v["title"]) > 120:
        errs["title"] = "Keep the title under 120 characters."
    if len(v["body"]) < 30:
        errs["body"] = "Write at least 30 characters so other buyers can learn from it."
    elif len(v["body"]) > 3000:
        errs["body"] = "Keep the review under 3,000 characters."
    if v["recommend"] not in ("0", "1"):
        errs["recommend"] = "Say whether you would recommend it."
    if db.q1("SELECT id FROM reviews WHERE sku = ? AND user_id = ?", (p["sku"], req.account["id"])):
        errs["title"] = "Your login has already reviewed this product."
    if errs:
        return _review_form(req, p, v, errs)
    first, _, last = (req.account["name"] or "").partition(" ")
    rid = db.insert("reviews", {"sku": p["sku"], "author": ("%s %s." % (first, last[:1])).strip() if last else first,
                                "author_title": req.account["title"], "org_kind": "Fernlow Workspace Co.", "location": "Portland, OR",
                                "rating": int(v["rating"]), "title": v["title"], "body": v["body"], "posted": today(db).isoformat(),
                                "verified": 1 if db.q1("SELECT 1 FROM order_lines WHERE sku = ?", (p["sku"],)) else 0, "helpful": 0,
                                "recommend": int(v["recommend"]), "status": "Waiting for review", "user_id": req.account["id"]})
    db.log(req.account["email"], "review.submitted", "reviews", rid, {"sku": p["sku"], "rating": int(v["rating"]), "title": v["title"]})
    req.flash("ok", "Thanks for your review. It will appear for everyone once Tarnwick has checked it, usually within two business days.")
    return redirect("/product/%s#reviews" % p["sku"])


@app.post("/reviews/<int:rid>/helpful")
def review_helpful(req, rid):
    db = req.db
    r = db.q1("SELECT * FROM reviews WHERE id = ?", (rid,))
    if not r:
        raise not_found()
    if db.q1("SELECT 1 FROM helpful_votes WHERE kind = 'review' AND item_id = ? AND user_id = ?", (rid, req.account["id"])):
        req.flash("info", "You already marked this review as helpful.")
    else:
        db.insert("helpful_votes", {"kind": "review", "item_id": rid, "user_id": req.account["id"], "voted": now_iso(db)})
        db.ex("UPDATE reviews SET helpful = helpful + 1 WHERE id = ?", (rid,))
        db.log(req.account["email"], "review.helpful", "reviews", rid, {"sku": r["sku"]})
        req.flash("ok", "Thanks for your feedback.")
    nxt = req.headers.get("Referer") or ""
    path = nxt.split("://", 1)[-1]
    path = path[path.find("/"):] if "/" in path else "/product/" + r["sku"]
    return redirect(path if path.startswith("/product/") else "/product/" + r["sku"])


@app.get("/product/<sku>/questions")
def all_questions(req, sku):
    db = req.db
    p = _prod_or_404(req, sku)
    uid = req.account["id"]
    q = req.arg("q")
    where, args = ["sku = ?", "(status IN ('Answered', 'Waiting for an answer') OR user_id = ?)"], [p["sku"], uid]
    if q:
        where.append("(LOWER(question) LIKE ? OR LOWER(IFNULL(answer, '')) LIKE ?)")
        args += ["%" + q.lower() + "%"] * 2
    total = db.val("SELECT COUNT(*) FROM questions WHERE " + " AND ".join(where), args, 0)
    pg, pages, off = paginate(total, req.int_arg("page", 1, 1), 10)
    rows = db.q("SELECT * FROM questions WHERE " + " AND ".join(where) + " ORDER BY answer IS NULL, helpful DESC, asked DESC LIMIT 10 OFFSET ?", args + [off])
    voted = _voted(db, uid, "question")
    body = ('<h1>Questions about %s</h1><div class="cols-r"><div><form class="toolbar" method="get" action="/product/%s/questions" style="justify-content:flex-start;gap:12px">%s'
            '<button class="btn small dark" type="submit" style="align-self:end">Search</button></form>%s%s</div>'
            '<div class="card"><h2>Ask a question</h2><form method="post" action="/product/%s/questions">%s<button class="btn primary" type="submit">Ask a question</button></form>'
            '<p><a href="/product/%s">Back to the product</a></p></div></div>') % (
        esc(p["name"]), esc(p["sku"]), field("Search questions and answers", "q", q, fid="qa_q"),
        "".join(_question_html(x, x["id"] in voted) for x in rows) or '<div class="empty"><h3>No questions match</h3></div>',
        pager(req, pg, pages, total, 10, "questions"), esc(p["sku"]),
        textarea("Your question", "question", "", rows=4, fid="ask_q2", hint="At least 10 characters."), esc(p["sku"]))
    return page(req, "Questions about " + p["name"], body, active="catalog", crumbs=_crumbs(db, p, "Questions"))


@app.post("/product/<sku>/questions")
def ask_question(req, sku):
    db = req.db
    p = _prod_or_404(req, sku)
    text = req.field("question")
    if len(text) < 10:
        req.flash("error", "Write your question in at least 10 characters.")
        return redirect("/product/%s#questions" % p["sku"])
    if len(text) > 500:
        req.flash("error", "Keep your question under 500 characters.")
        return redirect("/product/%s#questions" % p["sku"])
    first, _, last = (req.account["name"] or "").partition(" ")
    qid = db.insert("questions", {"sku": p["sku"], "asked_by": ("%s %s." % (first, last[:1])).strip() if last else first,
                                  "asked": today(db).isoformat(), "question": text, "answer": None, "answered_by": None, "answered": None,
                                  "status": "Waiting for review", "helpful": 0, "user_id": req.account["id"]})
    db.log(req.account["email"], "question.asked", "questions", qid, {"sku": p["sku"], "question": text})
    req.flash("ok", "Thanks. Your question was sent to Tarnwick's product team; the answer will show on this page.")
    return redirect("/product/%s#questions" % p["sku"])


@app.post("/questions/<int:qid>/helpful")
def question_helpful(req, qid):
    db = req.db
    q = db.q1("SELECT * FROM questions WHERE id = ?", (qid,))
    if not q:
        raise not_found()
    if not db.q1("SELECT 1 FROM helpful_votes WHERE kind = 'question' AND item_id = ? AND user_id = ?", (qid, req.account["id"])):
        db.insert("helpful_votes", {"kind": "question", "item_id": qid, "user_id": req.account["id"], "voted": now_iso(db)})
        db.ex("UPDATE questions SET helpful = helpful + 1 WHERE id = ?", (qid,))
        db.log(req.account["email"], "question.helpful", "questions", qid, {"sku": q["sku"]})
        req.flash("ok", "Thanks for your feedback.")
    return redirect("/product/%s#questions" % q["sku"])
