# The local sites: the site contract

**In plain words.** Computer use world never opens a live web page. Instead, four made-up companies run their own
websites inside the virtual machine: a supplier's ordering portal, a sales CRM, a company intranet and a travel
booking site. Chrome reaches them at names like `http://supplier.test`, exactly as it would reach a real site, and
each one looks, behaves and remembers like a real one (sign-in, search, forms that complain, downloads). Behind the
scenes each site keeps its records in a small database that starts from the same seed every time, and has a hidden
back door the scorer uses to read what changed. The page never links to that door and the browser cannot reach it.

Think of it as a film set: the shop fronts are real enough to walk into and buy something, the stock in the back is
the same at the start of every take, and only the crew can open the door at the back.

**One line to say out loud:** "Each fake company's website runs inside the test machine, starts from the same data
every time, and the scorer reads what the assistant changed through a door the assistant cannot see."

This file is the contract every site follows. `supplier` and `crm` are the owner; `intranet` and `travel` are the owner.
Paths are relative to the world folder (`worlds/computeruseworld/`). When this file and CONTRACT.md disagree,
CONTRACT.md wins.

## 1. Folder layout

```
src/sites/
  README.md               this contract
  sitekit/                shared stdlib helpers; optional for a site, but recommended
    app.py                  routing, requests, responses, sessions, flash messages, the server loop
    db.py                   build the database from schema + seed, reset, the event log, the diff against the seed
    state.py                the /__state checker endpoint (token check, common queries)
    html.py                 escaping, form fields with labels, tables, pagination, filter bars
    pdf.py                  a small PDF writer (text, lines, boxes, tables, page breaks) for invoices and the like
    charts.py               server-side SVG charts (bar, line, donut, funnel, stacked bar) with text labels
    state_query.py          the checker's command line inside the VM (reads the token, calls /__state)
    fiction.py              the shared invented world (Fernlow, its staff and clients, name pools); seed generators only
    tabular.py              read an uploaded CSV, TSV or XLSX file; write CSV and a plain one-sheet XLSX (stdlib only)
    mail.py                 the site's own emails (order confirmations, quotes) sent over SMTP to the VM's mail server
    testclient.py           for tests on the host: start a site on a free port, browse with cookies (forms, file uploads),
                            call /__state, read PDF text, find form fields without a label, list a page's forms, and
                            drive a headless Chrome with the agent's own Chrome tools
  <site>/                 one folder per site, owned by the site's owner
    site.json               the manifest setup executor reads (start command, health path)
    server.py               the entry point (the command line in section 3)
    schema.sql              the SQLite schema
    static/                 CSS, JavaScript, the logo (SVG) and the favicon; never a CDN
    build_seed.py           (optional) the generator that writes data/sites/<site>/ on the host
data/sites/<site>/
  seed.json               the seed: {"site", "version", "meta": {...}, "tables": {"<table>": [row, ...]}}
  files/                  (optional) binary files the seed refers to
```

Everything under `src/sites/` is uploaded to the VM on each scenario start as `/opt/cuw/sites/src/`, so keep it small: code, CSS, SVG, no media. A site imports `sitekit` with
`sys.path.insert(0, <parent of its folder>)`. The seed goes to `/opt/cuw/sites/<site>/seed/`.

## 2. The runtime inside the VM

| site | host name (Chrome) | own port | process |
|---|---|---|---|
| `supplier` | `http://supplier.test` | 8101 | `src/sites/supplier/server.py` |
| `crm` | `http://crm.test` | 8102 | `src/sites/crm/server.py` |
| `intranet` | `http://intranet.test` | 8103 | `src/sites/intranet/server.py` |
| `travel` | `http://travel.test` | 8104 | `src/sites/travel/server.py` |

- `/etc/hosts` maps every `.test` name to 127.0.0.1 (`src/vm/provision/image_spec.yaml`).
- router (`src/vm/provision/site_router.py`) listens on `127.0.0.1:80` and forwards by the `Host` header to the
 site's own port. It refuses every path under `/__state` with a plain 404, and adds `X-Forwarded-For` and
 `X-Forwarded-Host` to what it forwards.
- The interpreter is the VM's `/usr/bin/python3` (3.10 on Ubuntu 22.04), standard library only: no pip, no Flask,
 no Jinja. Code must run on 3.10 (no `tomllib`, no `datetime.UTC`, no `except*`).
- Every server binds `127.0.0.1`, never all interfaces, inside the VM and on the host.

## 3. The command line (what executor runs)

```
/usr/bin/python3 <site>/server.py --host 127.0.0.1 --port <port> --state <state dir> --seed <seed dir> [--reset]
```

- `--state`: a writable folder. The site keeps `site.db` (the live database), `seed.db` (the database built from
 the seed, kept to reset and to diff against), `state.token` (section 6) and `server.json` (`pid`, `port`,
 `started`, `version`) there. The executor empties it before each start, so each scenario starts from the seed.
- `--seed`: the folder holding `seed.json` (and `files/`).
- `--reset`: rebuild `seed.db` and `site.db` from the seed, then exit (no server).
- `--port 0` picks a free port; the server prints `listening on 127.0.0.1:<port>` to stderr either way.
- Defaults for working on the host: `--state` a temporary folder, `--seed` the world's `data/sites/<site>/`.

`site.json` (read by the executor; every key optional):

```json
{"start": ["/usr/bin/python3", "{app}/server.py", "--host", "127.0.0.1", "--port", "{port}",
           "--state", "{state}", "--seed", "{seed}"],
 "health": "/healthz", "health_timeout_s": 30}
```

`GET /healthz` answers `200 ok` without a sign-in, so the executor's health check never depends on a session.
Both the owner sites ship a `site.json` with `"health": "/healthz"`; without one, executor checks `/`, which also
works (a 200 or a redirect to the sign-in page).

## 4. Seeding, reset and the site clock

- **Seed:** on start, when `site.db` is missing, the server creates `seed.db` from `schema.sql` plus `seed.json`
 (rows inserted in file order, column names from each row's keys), then copies it to `site.db`. Seeding hundreds of
 rows takes well under a second.
- **Reset to the seed:** delete the state folder (what the executor does), run `--reset`, or `POST /__state/reset`
 (section 6). A reset copies `seed.db` over `site.db`, signs everybody out and empties the event log.
- **Overlay:** when `<seed>/overlay.json` exists it is applied after the seed (`{"meta": {...}, "tables":
 {"<table>": [row, ...]}}`; each row inserted or replaced by its primary key, `meta` keys such as `clock_anchor`,
 `autologin`, `mail` or the CRM's `data_export` timing replace the seed's), so a scenario can change a few records,
 the date, who is signed in, whether the site sends email or how long a slow job takes, without forking the whole
 seed. The seed hash then covers both files. setup
 executor copies `data/scenarios/<id>/sites/<site>/overlay.json` there (confirmed in loop 2, `executor.py`).
- **The site clock:** `meta.clock_anchor` (ISO local time, for example `2026-10-19T09:30:00`) is "now" when the server
 starts, and the site clock runs forward from it in real time. Every date the site shows or writes comes from this
 clock, so dates are the same in every run whatever the VM's own clock says. The event log also stores the real
 wall time (`t_wall`, Unix seconds) so the scorer can line events up with the call record.
- **Match the VM's clock:** a scenario that uses a site sets `start.clock` to
 the same moment as `clock_anchor`, so the top bar, Thunderbird and the site agree on the date.
- **The seed never changes at run time.** A scenario that needs a record (a product, a deal, an order) asks the site
 owner, who adds it to the shared seed (cell agents: "Site needs" in your build log).

## 5. Sign-in and what the page looks like to the agent

- Each site has a seeded account. With `meta.autologin` set to that account's email, a browser without a session is
 signed in as it on its first request (a remembered device), so scenarios start signed in. After **Sign out**, the
 sign-in page appears and the seeded password works (documented per site in `docs/SITES.md`).
- The session cookie is named per site (`<site>_sid`, and `<site>_signed_out` after Sign out), because cookies
 ignore the port: two sites tested on one host (127.0.0.1) would otherwise share one sign-in. In the VM each site
 also has its own host name.
- **The agent acts only through Chrome's tools**: open a URL, click a thing by its visible text (with `near`
 for the text next to it), fill fields by their labels, choose options, download a link. So every page must be
 usable that way:
 - every input, select and textarea has a visible `<label for=...>` (or an `aria-label` when a label would look
 wrong, like a table's quantity box);
 - buttons and links carry visible text; repeated buttons ("Add to cart", "Edit") sit in a row or card whose text
 names the item, so `near` can pick one;
 - nothing important is hover-only, drag-only or drawn on a canvas; a drag (for example the deals board) always has
 a click or form path too; charts are SVG with their numbers as text;
 - links and pages have stable, readable URLs (`/orders/SO-104233`, not an opaque token), so a scenario can open a
 page by address; record ids in routes use `<int:id>` so `/deals/new` never reads as deal "new";
 - a field repeated per row (a cart line's quantity) has a visible label in the row ("Quantity"), so the fill tool
 picks it by `occurrence`, and the row's button ("Update", "Remove") is picked by `near` with the item's name;
 - no browser dialogs (`confirm()`, `alert()`): a destructive action (cancel an order) has its own page with a
 reason and a button, and every action answers with a flash message on the next page;
 - downloads use a link with visible text and `Content-Disposition: attachment` with a sensible file name.
- **Forms say what is wrong on the page.** A site sets `app.novalidate = True` (both B10 sites do): every form then
 carries `novalidate`, the browser's own bubbles (which vanish after a few seconds and a 1 fps video can miss) never
 show, and the server writes its message next to the field and keeps it there. Every POST form must answer an empty
 or half-filled submission with a page or a redirect, never a server error (both the owner test suites post every form on
 their main pages empty).
- **Uploads and spreadsheets.** A file field is an `<input type="file">` with a label inside a
 `multipart/form-data` form; the Chrome tool fills it with a full path. `sitekit.tabular.read_table(name, bytes)`
 reads CSV, TSV and XLSX (Calc's .xlsx save format) and refuses .ods and .xls with a message to show;
 `xlsx_bytes(header, rows)` writes a workbook Calc opens, for downloads. The uploaded bytes are kept as sent
 (the multipart parser strips only the CRLF around each part), so a checker's sha256 of the file on disk matches.
- **Realism:** each site has its own look (palette, logo, type, layout), its own CSS and a little JavaScript, no CDN
 and no web font download (use the VM's fonts: Inter, Lato, Roboto, Open Sans, Noto Sans, Fira Code, JetBrains
 Mono, with a generic fallback). Forms validate on the server and show the error next to the field; lists have
 search, filters, sorting and pagination; volumes are hundreds of records with dates that hang together.
- **Never on a page:** anything that tells the agent what a scenario is testing, any `/__state` link, any text that
 names a tool.

## 6. The checker endpoint `/__state`

Plain words: a read-out door for the scorer, which the page never shows and the browser cannot open.

- Served on the site's own port only. The router refuses it by name; the site itself answers **404 Not Found** (the
 same page as any unknown address) unless all of these hold:
 1. the peer address is loopback;
 2. the request carries no `X-Forwarded-For` or `X-Forwarded-Host` header (so it did not come through the router);
 3. the header `X-CUW-State` equals the token in `<state>/state.token` (32 hex characters, written at start, mode
 0600). A browser navigation cannot add a header, and a page script cannot read the file.
- Replies are JSON: `{"ok": true, "site": "<site>", "query": "<path>", "result": ...}`; errors are
 `{"ok": false, "error": "..."}` with status 400.
- Common queries (sitekit, every site):

| query | result |
|---|---|
| `GET /__state/info` | `{site, version, seed_sha256, clock_now, started_wall, tables: {name: row count}}` |
| `GET /__state/events?since=<seq>` | the event log: `[{seq, t_wall, t_site, actor, action, table, key, detail}]` |
| `GET /__state/diff` | per table, rows `inserted`, `updated` (with the changed columns, before and after) and `deleted` against `seed.db` |
| `GET /__state/history?since=<seq>` | the pages the browser asked for, in order: `[{seq, t_wall, t_site, method, path, status, actor}]` (for "did it open the promotion page" checks) |
| `GET /__state/table/<name>?<col>=<value>&...` | the rows of one table, filtered by equality on any columns |
| `GET /__state/record/<name>?<col>=<value>&...` | side-by-side evidence for a check: `{now: [rows], seed: [rows], changed: [columns], created_during_call, deleted_during_call}` for the matching records, now and in the start state |
| `GET /__state/sql?q=<SELECT ...>` | the rows of one read-only query (the database is opened read-only; only SELECT or WITH; the start state is attached as `seed`, so `... WHERE id NOT IN (SELECT id FROM seed.orders)` means "made during the call"; `state_query.py` sends a `+` as a plus sign) |
| `GET /__state/mail?since=<seq>` | the emails the site sent (section 6a): `[{seq, t_wall, t_site, sent, to, cc, subject, attachments, message_id, about_table, about, error}]` |
| `POST /__state/reset` | resets to the seed (section 4) and answers `{"reset": true}` |

- Site-specific queries (named, readable results for the checks the owner writes) are listed per site in `docs/SITES.md`.
 A site adds one with `@app.state_query("/orders/new")`; `db.ro_with_seed(sql)` runs a read-only query with the
 seed attached as `seed`, which is how "created or changed during the call" is answered
 (`... WHERE id NOT IN (SELECT id FROM seed.deals)`).
- **The event log** records every write a page makes (`actor` is the signed-in account, `action` a verb such as
 `order.placed`, `cart.add`, `deal.stage_changed`), in order, with both clocks. Rubrics that need "before" and
 "after" use `seq` and `t_wall`.
- **From inside the VM**:

```
/usr/bin/python3 /opt/cuw/sites/src/sitekit/state_query.py supplier /orders/new
/usr/bin/python3 /opt/cuw/sites/src/sitekit/state_query.py crm "/sql?q=SELECT stage FROM deals WHERE name='...'"
```

 It reads the port from `/opt/cuw/sites/<site>/state/server.json` and the token from `state.token`, and prints the
 JSON reply. `--root` changes `/opt/cuw/sites` (for tests on the host).

## 6a. The sites' own emails (`sitekit/mail.py`)

Plain words: a real portal emails you after you order; ours do too, into the test machine's own post office.

- Off unless the seed's `meta.mail` is set, which a scenario does in its overlay:
 `{"meta": {"mail": {"smtp": "127.0.0.1:2525"}}}`. The shared seeds leave it off, so a scenario without Thunderbird is unchanged.
- `mail.send(db, actor, to, subject, body, sender=, cc=, attachments=[(name, bytes, ctype)], about=(table, key))`
 sends one plain-text email over SMTP (5 s timeout) dated by the site clock, with a stable Message-ID, and logs
 `mail.sent` or `mail.failed` (a failure never breaks the page). server keeps every message in its spool and
 drops a copy into Thunderbird's inbox when a recipient is the seeded account's address, so the scenario's mail
 seed account and the site's signed-in login (or the address typed on the form) must be the same person for the
 email to show up in Thunderbird.
- What each site sends is listed in `docs/SITES.md` (supplier: order confirmation with its PDF, approval requests,
 approved, cancelled, quote request, return, payment receipt; CRM: the email to a contact, with the quote PDF and
 "Send me a copy").

## 6b. Slow jobs (the CRM's data export)

Plain words: some real site actions take a while and say so on screen. The CRM's data export waits in a queue, then
fills a progress bar for tens of seconds before its Download button appears (`crm/exports.py`, docs/SITES.md).

- The job's status is computed from the wall clock on every read (`t_start`, `duration_s` in its row), and a timer
 marks it Ready on time, so the page, the top bar and `/__state/data-exports` agree without anyone polling.
- The page polls a JSON status address of its own every 2 seconds and updates in place (no reload), so the agent's
 Chrome tools are never interrupted by a page change they did not cause.
- The timing comes from `meta.data_export` (`queue_s` 5, `rows_per_s` 80, `min_s` 20, `max_s` 90 by default); tests
 set it to a few seconds through an overlay.
- A site that adds another slow job follows the same rule: state in the database, time from the wall clock, the
 result built at the start (a snapshot), a visible status, and a `/__state` query that reports the live status.

## 7. Data rules

- Every brand, company, product and person is invented; no real company, product, brand or person. Check a new
 name before using it. Never use a user simulator persona name (the harness's voice personas) for anyone.
- E-mail addresses use the company's `.test` domain (`orders@tarnwick.test`). Phone numbers use the fictional
 `555-01xx` exchange. Street addresses are invented streets in real cities.
- **One shared world (proposed):** the user works at **Fernlow Workspace Co.** (`fernlow.test`), a small firm in
 Portland, Oregon that designs and fits out offices, studios and clinics. Fernlow buys from **Tarnwick Supply**
 (`supplier.test`, `tarnwick.test`) and tracks its clients in **Quoralis CRM** (`crm.test`). If the intranet and the
 travel site are Fernlow's too, the four sites tell one story and a scenario can carry a value from one to another.
- Money is US dollars with cents; dates show as `Oct 14, 2026` on pages and ISO (`2026-10-14`) in data and CSV.
- Seeds are deterministic: a generator with a fixed random seed, its output committed as `seed.json`, so scenario
 authors can read the data they write golds against.

## 8. Testing a site

- Offline tests (`tests/test_sites_<site>.py`) start the server as a subprocess on `127.0.0.1` with a free port and a
 temporary state folder, under `/usr/bin/python3.10` when the host has it (the VM's version), and walk the pages,
 submit forms (good and bad), download files, call `/__state` with and without the token, and reset.
 `sitekit/testclient.py` does the plumbing:

```python
from sitekit.testclient import SiteProcess, unlabelled_fields, pdf_text
site = SiteProcess("supplier").start()          # free port, throwaway state folder
b = site.browser()                              # keeps the session cookie, follows redirects
r = b.post("/cart/add", {"sku": "TW-11013", "qty": "4", "next": "/cart"})
assert not unlabelled_fields(b.get("/checkout").text)
assert site.state("/cart")[0]["qty"] == 4       # /__state with the token
site.state("/reset", post=True); site.stop()
```
- **With the agent's own tools** (opt in, `CUW_SITES_CHROME=1`): `HeadlessChrome().start()` runs a throwaway headless
 Chrome on 127.0.0.1 (Playwright's build in `~/.cache/ms-playwright`, or `CUW_SITES_CHROME_BIN`), and
 `AgentChrome(chrome).do("click", target="Add to cart", near="Arc Mesh")` runs `chrome.click` op on it, exactly
 the code the VM runs, so a test can do a whole task the way the agent would and then check `/__state`. Two things
 learned on this host: a new headless Chrome needs about 15 s before its first network navigation (the helper waits),
 and in a container Chrome needs `--shm-size=1g` or it hangs on the first upload or download.
- By hand on the host:

```
/usr/bin/python3.10 src/sites/supplier/server.py --host 127.0.0.1 --port 0     # prints the free port it took
# then open http://127.0.0.1:<port> through an SSH tunnel or a VS Code port forward
```
