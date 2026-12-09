# The local sites (B10: supplier and crm; B11 adds intranet and travel)

**In plain words.** Computer use world never opens a live web page. Fernlow Workspace Co., the small Portland firm the
user works for, has its everyday websites running inside the test machine: the supplier it buys from (Tarnwick
Supply) and the CRM its sales team uses (Quoralis). They look and behave like real business software: you sign in,
search, filter, add to a cart, place an order, download an invoice, drag a deal along a pipeline, log a call, run a
report. Each starts from the same data every time, and the scorer reads what changed through a back door the browser
cannot reach.

Think of it as two shops on a film set: real enough to buy from, restocked identically before every take.

**One line to say out loud:** "The assistant works on realistic copies of a supplier portal and a sales CRM that
live inside the test machine, so every run starts identically and we can check exactly what it changed."

The contract every site follows (folders, the server, seeding, `/__state`, ports, host names) is
`src/sites/README.md`. This file says what each site holds and how a scenario uses it. Dates below are the sites'
own clock: both start at **Monday, October 19, 2026, 9:30 AM** and run forward in real time.

## 1. The shared world

| who | what | where |
|---|---|---|
| Fernlow Workspace Co. (`fernlow.test`) | designs, furnishes and installs offices, studios and clinics; the user's employer | 1418 NW Kestrel Ave, Suite 300, Portland, OR |
| Tarnwick Supply (`tarnwick.test`) | B2B workplace supplier, three warehouses (Portland, Kent, West Sacramento) | `http://supplier.test` |
| Quoralis | the CRM product; the workspace is Fernlow's | `http://crm.test` |
| 24 key clients | Northvale Dental Group, Quenby Robotics, Bramblewood Credit Union and 21 more; they are job sites on supplier orders and key accounts in the CRM | `src/sites/sitekit/fiction.py` |

Every company, brand, product and person is invented (checked against known brands from memory, not by a web search;
see the build log). No user simulator persona name is used anywhere. Phone numbers are in the 555-01xx block; mail
domains end in `.test`.

## 2. Supplier: Tarnwick Supply (`supplier.test`, port 8101)

**What it is.** A B2B ordering portal: 370 products in 12 departments and 60 categories from 16 brands, four price
breaks per product, Fernlow's contract prices on 47 products, stock in three warehouses with incoming deliveries,
fifteen months of Fernlow's order history (160 orders, 680 lines, 153 shipments and invoices), quotes, returns,
saved lists, notices and support tickets. Like a real portal it also has 41,637 star ratings with 2,200 written
reviews from other (invented) businesses and 619 questions with Tarnwick's answers, six promotion codes with their
own rules, a side-by-side product comparison, price lists to download as a spreadsheet (.xlsx) or CSV, and ordering from an uploaded
spreadsheet.

**Signed in.** A browser starts signed in as the shared purchasing login (remembered device). After Sign out:

| login | password | role | can |
|---|---|---|---|
| `purchasing@fernlow.test` (Fernlow Purchasing) | `fernlow2026` | Administrator | everything, approves its own large orders, pays invoices |
| `renata.hale@fernlow.test` | `fernlow2026` | Approver | order, approve, pay |
| `jules.navarro@`, `imani.caldwell@`, `elliot.sandoval@fernlow.test` | `fernlow2026` | Buyer | order; orders over $5,000 wait for approval |
| `ruth.ambrose@fernlow.test` | `fernlow2026` | Viewer | read only |

**Pages (45 page addresses, plus 11 kinds of download).** Every field has a visible label; buttons carry their words.
Forms are checked by the server and the message stays next to the field (no browser bubbles).

| address | what the page has (field labels and buttons in quotes) |
|---|---|
| `/` | greeting, pinned notices (the recall), tiles (open orders, waiting for approval, open balance, overdue), recent orders, buy again, a quick order box ("Item number", "Quantity", "Add to cart"), saved lists |
| `/catalog`, `/c/<department or category>` | departments; listing with filters ("Brand" boxes, "Min $", "Max $", "In stock only", "Contract price items", "New arrivals", "Apply filters"), "Sort by", "Show" per page, grid or list, pages; each card has stars and the rating count, "Add to cart" and "Compare"; "Download price list: Spreadsheet (.xlsx) \| CSV" (every product of the listing, all pages, same filters and order, with this customer's prices); a "Compare (n of 4)" bar with "Compare now" and "Clear comparison" |
| `/search?q=` | the header search ("Search products", department select, "Search"); an exact item number opens the product |
| `/product/<SKU>` | picture (packaged goods are drawn as their printed carton, with the brand and the name), brand, item, Mfr. part, UPC, stars, ratings and questions counts, options (colors), the price-break table ("Quantity" / "Unit price"), "Your contract price", stock by warehouse with next deliveries, delivery estimate, "Quantity" + "Add to cart", "Saved list" + "Add to list", "Add to comparison", "Download spec sheet (PDF)", recall and price-change banners; "Ratings and reviews" (average, a bar per star level with its count, the share who recommend it, the three most helpful reviews with "Helpful (n)", "See all n reviews", "Write a review"); "Questions and answers" (three, "Your question" + "Ask a question"); "Often bought together" (from the order history) and "Recently viewed" strips |
| `/product/<SKU>/reviews` | every review: "Sort by" (Most helpful, Newest, Highest rating, Lowest rating), "Rating" (one star level), "Verified purchases only", "Show", 10 a page |
| `/product/<SKU>/review` | "Rating" (5 stars: Excellent .. 1 star: Terrible), "Review title", "Your review" (30 characters or more), "Would you recommend this product?" (Yes, No), "Submit review"; the review waits for Tarnwick's check and shows to its writer marked "Waiting for review" |
| `/product/<SKU>/questions` | every question, "Search questions and answers", "Your question" + "Ask a question" |
| `/compare` | up to four products side by side: price, list, contract price, price at 10, rating, availability, ground delivery date, freight class and every specification; rows that differ are shaded; "Show only differences" + "Apply"; per column "Quantity" + "Add to cart" and "Remove"; "Clear comparison" |
| `/promotions` | the current and coming offers with their codes and terms |
| `/brands`, `/brand/<slug>` | brands and a brand's products |
| `/cart` | lines with a "Quantity" box and "Update" per line ("Remove" per line), "Save cart as a list" ("List name"), "Request a quote for this cart", "Empty cart", order summary (with the promotion's discount line), "Promotion code" + "Apply" or the applied code with "Remove code X", "Proceed to checkout" |
| `/checkout` | "Ship to address", "Shipping method" (Ground, 2nd Day Air, Next Day Air, LTL Freight, Will call; each with its price and date), "PO number" (required, unique), "Job reference", "Requested delivery date", "Send confirmation to", "Order notes", when something is short "4. Items not in stock" with "When some items are not in stock" (Ship items as they become available, Hold the order and ship everything together) and both dates, the promotion line, "Update totals", "Place order" |
| `/orders` | history with "Search orders", "Status", "Placed from", "Placed to", "Ship to", sortable columns, pages, "Export CSV" |
| `/orders/<SO-number>` | the order: ship-to, PO, job, method, dates, approval, lines (ordered, shipped, backordered), shipments with tracking, invoices, returns; "Download order confirmation (PDF)", "Order again", "Approve order", "Cancel order", "Request a return" (each only when it applies); after placing, a banner with the number and the delivery date |
| `/orders/<no>/cancel`, `/orders/<no>/return` | cancel with "Reason" and "Comments", "Cancel this order"; return with "Return quantity, line N", "Reason for return" (Damaged in transit, Wrong item shipped, Ordered in error, Defective, Product recall, No longer needed), "Resolution" (Credit to my account, Send a replacement), "Comments", "Submit return request"; cancel reasons: Ordered in error, Client changed the specification, Duplicate order, Found a better price, Delivery date too late, Other |
| `/track/<tracking>` | carrier tracking history |
| `/invoices`, `/invoices/<INV-number>` | tiles (open balance, overdue, credit limit, available credit), filters, "Download PDF" per row, "Download statement (PDF)", "Export CSV"; the invoice with lines, payments, "Download invoice (PDF)" and "Pay this invoice" ("Payment amount", "Payment date", "Pay from", "Your reference", "Submit payment") |
| `/quotes`, `/quotes/new`, `/quotes/<Q-number>` | quote list; request form ("Project name", "Job reference", "Needed by", "Deliver to", lines "Item number or description N", "Quantity N", "Target unit price N", "Add another line", "Notes for your account manager", "Submit quote request"); a quote with "Download quote (PDF)", "PO number" + "Accept quote and place order", "Decline quote" |
| `/returns`, `/returns/<RMA-number>` | returns and their progress |
| `/quick-order` | ten "Item number N" / "Quantity N" rows, a paste box ("Items and quantities"), and "Upload a file": "Order file" (.csv, .tsv or .xlsx with an Item number and a Quantity column; Tarnwick or manufacturer part numbers; header names such as SKU, Item #, Qty are recognized) + "Upload and check", "Download the template (CSV)" |
| `/quick-order/upload/<n>` | the checked file: every line with its status (Ready, Backordered, Needs attention and why: unknown item, discontinued with its replacement, a quantity that is not a whole number), "Add n items to cart" (good lines only) |
| `/lists`, `/lists/<id>` | saved lists; a list with "Quantity" per item, "Save", "Remove", "Add all to cart", "Download CSV", "Rename list", "Delete list" |
| `/notices`, `/notices/<id>` | notices (recall, price changes, shipping, discontinued), unread marked |
| `/account`, `/account/addresses` (+ `/new`, `/<id>/edit`), `/account/users`, `/account/settings`, `/account/password` | company details (credit, terms, approval limit), addresses ("Address name", "Company", "Attention", "Street address", "City", "State", "ZIP code", "Phone", "Delivery instructions", default), users and "Invite a user", notification check boxes, "Default shipping method", password change |
| `/support`, `/support/new`, `/support/<TKT-number>` | requests ("Topic", "Subject", "Order number (if any)", "Message", "Preferred contact"), FAQ, replies |
| `/signin`, `/signout`, `/healthz` | sign-in ("Email", "Password"), sign out, the health check |

**The rules the pages apply** (`src/sites/supplier/pricing.py`, `core.py`, `promos.py`):
- A line's unit price is the best price break reached by its quantity, or Fernlow's contract price when lower.
- Ground freight is free from $750 of goods, otherwise $9.95 plus 45 cents a pound; 2nd Day, Next Day, LTL freight
 and will call have their own rates. Furniture that ships by LTL cannot go by parcel services.
- Oregon ship-to addresses pay no sales tax; Washington addresses pay 8.7%.
- Every order needs a PO number not used on another open order. Orders over $5,000 placed by a Buyer wait for an
 approver; an Administrator's or Approver's are released at once. An order over the available credit is refused.
- Delivery: a line ships today when one warehouse holds the quantity and it is before that warehouse's cutoff
 (Portland 3:00 PM), else on the next business day or when stock arrives; then 3 business days by Ground, 2 by 2nd
 Day, 1 by Next Day, 5 by LTL. At the site's start, Ground arrives **Thursday, October 22, 2026**.
- New numbers: orders `SO-` (last + 17), quotes `Q-26-` (last + 9), returns `RMA-` (last + 11), tickets `TKT-` (last + 13).
 The first order placed in a run is always **SO-108100**.
- **Promotions** (one code per order; the code is checked again at checkout and stored on the order with its
 discount; the discount comes off the goods before freight and tax, so free ground freight and Washington tax use the
 discounted goods). Codes are not case sensitive. Every refusal says why, word for word as below:

| code | what it does | refused when (message starts) |
|---|---|---|
| `BREAK10` | 10% off Breakroom items when they reach $150.00; items at contract price do not count (Oct 1 to 31, 2026; on the home page banner) | "BREAK10 needs $150.00 of items from that department; your cart has $X. Add $Y more to use it." |
| `FREE2DAY` | free 2nd Day Air when the goods reach $1,500.00 (Oct 12 to Nov 15) | "Your cart has items that ship by LTL freight, so free 2nd Day does not apply." |
| `CHAIR40` | $40.00 off each Velmora task chair with 6 or more in the order, on top of the contract price (Sep 15 to Dec 31) | "CHAIR40 needs at least 6 qualifying items in one order; your cart has N." |
| `PACK15` | 15% off Packaging and Shipping from $300.00 (Nov 2 to 30, not yet) | "The code PACK15 starts on Nov 2, 2026." |
| `SUMMER26` | ended Aug 31, 2026 | "The code SUMMER26 expired on Aug 31, 2026." |
| `WELCOME15` | first web order only | "The code WELCOME15 is for a first web order only, and your account already has orders." |

- **Emails (when the scenario turns mail on, section 4):** order confirmation (to the buyer when their "Email me an
 order confirmation" is on, and to "Send confirmation to"; subject `Order confirmation SO-108100 (PO ...)`, the
 confirmation PDF attached); an order over a buyer's limit: `Order ... is waiting for approval` to the buyer and
 `Approval needed: order ..., $...` to every Approver and Administrator; `Order ... is approved`, `Order ... is
 cancelled`; `Quote request Q-26-... received: <project>`; `Return RMA-... for order ...: request received`;
 `Payment received for invoice INV-...` (when "Email me each invoice" is on). From `Tarnwick Supply
 <orders@tarnwick.test>`, dated by the site clock.
- **Out of stock lines:** checkout offers shipping what is in stock now (the rest when it arrives) or holding the order
 until everything can ship together; the order stores the choice (`ship_complete`). The estimated delivery on the
 order is when the whole order arrives either way.

**Records a scenario can lean on** (all in `data/sites/supplier/seed.json`):
- A safety recall pinned on the home page: Wattmere Under-Desk Power Strip, 6 Outlets (**TW-16422**), zero stock until
 Nov 9; Fernlow bought twelve of them (orders SO-106087 in April and SO-106395 in June, six each).
- Order **SO-108083** (Quenby Robotics job, $10,392.76) is waiting for approval.
- Seven orders still on their way (shipped, partly shipped or processing) carry the carrier's revised estimate (Oct 20
 or 21), never a date already past.
- Four overdue invoices and one part-paid one (INV-89169, INV-89175, INV-89186, INV-89190, INV-89195).
- Four priced quotes still open (Q-26-2766 expires today, Q-26-2783, Q-26-2789, Q-26-2818); one submitted, one in review.
- A discontinued chair (**TW-11142**) pointing to its replacement (**TW-11013**, Arc Mesh Task Chair, Graphite).
- Notices: a 6.5% Folio & Finch paper price rise on Nov 1, Kent closed Oct 23, Thanksgiving schedule.
- Four saved lists (Monthly breakroom restock, New hire desk kit, Janitorial closet, Install crew consumables).
- Eight active addresses: Fernlow HQ (billing), Fernlow Workshop (default shipping) and six job sites.
- Ratings and reviews agree with each other: the stars shown are the average of the per-star counts, the written
 reviews never outnumber their star level, and spec questions are answered from the product's own specification
 table (a warranty answer quotes the Warranty row). The recalled power strip TW-16422 averages 3.1 and its lowest
 reviews describe the cracked housing; the Arc Mesh Task Chair, Graphite TW-11013 has 4.4 from 19 ratings, including
 a review by Jules N. of Fernlow.
- Breakroom items with no contract price (for BREAK10): coffee pods TW-18047 ($49.99), tea TW-18072, sugar
 TW-18197, mugs TW-18280; the house blend coffee TW-18017 and the hot cups TW-18091/TW-18110 are at contract price.

**Downloads** (all `Content-Disposition: attachment`): `Tarnwick-invoice-<INV>.pdf`, `Tarnwick-order-<SO>.pdf`,
`Tarnwick-quote-<Q>.pdf`, `Tarnwick-statement-2026-10-19.pdf`, `<SKU>-spec-sheet.pdf`, `tarnwick-orders-<date>.csv`,
`tarnwick-invoices-<date>.csv`, `<list-name>.csv`, `tarnwick-price-list-<listing>-<date>.xlsx` and `.csv` (19 columns:
item, description, brand, category, part, unit, pack, list price, your price, the three larger price breaks, contract
price and its end date, stock, status; numbers are numbers in the workbook), `tarnwick-order-template.csv`. The PDFs
are real, text-selectable PDFs; the workbook opens in LibreOffice Calc.

**`/__state` queries** (besides the common ones in the README: `info`, `events`, `diff`, `history`, `table`, `sql`,
`reset`). Rows created or changed during the call carry `t_wall` and `t_wall_last` (real wall-clock seconds of the
first and last write), so `created_during_call` can line them up with the call; `created_at` follows the site clock.

| query | result |
|---|---|
| `/orders/new` | orders placed during the call: every order column, `ship_label`, `placed_by` (email), `lines` [{line_no, sku, name, qty, unit_cents, qty_shipped}], `created_at`, `delivery_date`, `total` (dollars), `new`, `t_wall` |
| `/orders?user=<email>&status=&po=` | the same shape for any orders, `new` true for the call's |
| `/order/<SO-number>` | one order with `shipments`, `invoices`, `returns` |
| `/cart` | [{user, sku, name, qty, added, unit_cents}] |
| `/quotes/new`, `/quotes` | new quote requests with `lines` [{line_no, sku, description, qty, target_cents}]; quotes whose status or order changed |
| `/returns/new` | new returns with `lines` [{line_no, sku, qty}] |
| `/payments` | payments made, with `invoice_status` and `balance_cents` |
| `/addresses` | every address with `new` |
| `/settings` | {email: {setting: value}} |
| `/tickets/new`, `/lists` | new support requests; lists with their items |
| `/downloads?since=` | the download and export events, in order (invoices, statements, confirmations, quotes, spec sheets, CSVs, price lists) |
| `/reviews/new`, `/questions/new` | reviews and questions written during the call (status "Waiting for review"), with the product name |
| `/promo` | `{cart: [{user, code, applied}], tried: [{code, ok, message, seq, t_wall}], orders: [{order_no, promo_code, discount_cents}]}`: every code typed during the call and what the site answered |
| `/uploads` | order files uploaded on Quick order: filename, sha256, size, every checked line `{line, raw_sku, raw_qty, sku, qty, ok, message}`, status (Checked, Added) |
| `/compare` | the comparison events (added, removed, viewed, cleared); the list itself lives in the browser's session |
| `/record/<table>?<col>=<value>` | (every site) the matching records now and in the seed side by side, the changed columns |
| `/mail`, `/sql?q=` | (every site) the emails the site sent (README section 6a); one read-only query with the start state attached as `seed` |

Event actions (`/__state/events`): `promo.tried`, `promo.applied`, `promo.removed`, `review.submitted`, `review.helpful`,
`question.asked`, `question.helpful`, `compare.added`, `compare.removed`, `compare.viewed`, `compare.cleared`,
`pricelist.downloaded`, `quickorder.uploaded`, `quickorder.upload_failed`, `quickorder.added`,
`quickorder.template_downloaded`, `cart.add`, `cart.update`, `cart.remove`, `cart.clear`, `order.placed` (with
`promo_code`, `discount_cents`, `ship_complete`),
`order.approved`, `order.cancelled`, `order.confirmation_downloaded`, `orders.exported`, `return.requested`,
`quote.requested`, `quote.accepted`, `quote.declined`, `quote.downloaded`, `invoice.downloaded`, `invoice.paid`,
`invoices.exported`, `statement.downloaded`, `spec_sheet.downloaded`, `list.*`, `address.*`, `account.updated`,
`settings.saved`, `user.invited`, `user.password_changed`, `ticket.opened`, `ticket.replied`, `notice.read`,
`session.signed_in`, `session.signed_out`, `session.failed_signin`.

## 3. CRM: Quoralis (`crm.test`, port 8102)

**What it is.** Fernlow's sales CRM: 219 accounts (customers, prospects, partners, former customers) in four
territories, 565 contacts, 313 deals over fifteen months (116 won, 86 lost, 111 open worth $10,409,500),
3,239 activities (calls, emails, meetings, site visits, notes, with booked meetings in the coming weeks; 109 of them on
leads), 478 tasks, stage history for every deal, quarterly quotas and seven reports. Like a real CRM it also has 154
inbound leads (web form, the Oregon Workplace Expo, a webinar, referrals, a cold list) to work, convert or
disqualify; Fernlow's price book (19 products and services); product lines on the 95 proposal-stage, negotiation and
recently won deals; 133 quotes with versions and PDFs; 311 files on deals (floor plans, survey notes, signed
agreements, quotes); eight shared email templates; bulk actions; importing contacts from a spreadsheet; and a
queued data export that takes tens of seconds and shows its progress, as a real CRM's full export does.

**Signed in.** A browser starts signed in as **Sofia Lindqvist, Sales Manager** (team view). Every login's password is
`quoralis2026`:

| login | role | territory |
|---|---|---|
| `sofia.lindqvist@fernlow.test` | Manager (sees the team) | all |
| `casey.morrow@fernlow.test` | Sales | Portland Metro |
| `bianca.ortiz@fernlow.test` | Sales (senior) | Willamette Valley, and Portland Metro key accounts |
| `devin.achebe@fernlow.test` | Sales | Westside |
| `grant.whitaker@fernlow.test` | Sales | Southwest Washington |
| `renata.hale@fernlow.test` | Admin | all |
| `hugo.ferrante@`, `tessa.quill@fernlow.test` | Collaborator (designer, project coordinator) | none |

Stages and their default probability: Qualified 10, Discovery 25, Proposal 50, Negotiation 75, Closed won 100,
Closed lost 0. Deal types: Office fit-out, Furniture package, Design consultation, Clinic build-out, Move management,
Reconfiguration. Amounts are whole dollars.

**Pages (46 page addresses, plus 18 kinds of download).** Forms are checked by the server and the message stays
next to the field (no browser bubbles). The sidebar: Home, Leads (count of new leads for me or unassigned), Pipeline,
Deals, Quotes, Accounts, Contacts, Activities, Tasks, Calendar, Reports; Workspace: Price book, Team, Settings.

| address | what the page has |
|---|---|
| `/` | KPIs (open pipeline, won this quarter against quota, weighted forecast, my tasks), due today and overdue with "Complete", deals closing in 30 days or overdue, recent activity, new leads, a pipeline chart, meetings coming up |
| `/leads` | views (My open leads, All open leads, Unassigned, New this week, Hot, Converted, Disqualified, All leads), filters ("Search leads", "Status", "Owner" with Unassigned, "Source", "Rating", "Interest"), sortable columns, 25 a page, "Export CSV", "Import contacts", "New lead"; a check box per row labelled "Select <first last>" and the bulk bar "Bulk action" (Assign an owner, Change the status, Disqualify) + "New owner" / "New status" / "Reason" + "Apply to selected" |
| `/leads/<id>` | what they asked (the form message), details, activity, "Log activity" ("Type", "Date", "Time", "Subject", "Notes", "Outcome", "Save activity"; a New lead becomes Working), "Lead status" + "Lead rating" + "Update lead", "Disqualify reason" + "Disqualify lead", follow-up tasks, "Convert lead", "Edit lead"; a "Possible duplicate" note when the company is already an account or the email a contact |
| `/leads/<id>/convert` | "Account" (Create a new account named X, or Add to an existing account + "Existing account"), the contact it creates, "Create a deal for this lead" with "Deal name", "Amount", "Close date", "Stage" (Qualified, Discovery), "Deal type", "Owner", "Convert lead"; the lead's activities and tasks move to the contact; refused: a new account whose name exists, a close date in the past, a deal name in use |
| `/leads/new`, `/leads/<id>/edit` | "First name", "Last name", "Company", "Title", "Email", "Phone", "City", "State", "Employees", "Lead source", "Lead status", "Lead rating", "Owner", "Interest", "Estimated value", "Notes", "Save lead" |
| `/pipeline` | the board: one column per open stage with totals, a card per deal (deal name, account, amount, owner, close date, probability; overdue close dates in red), "Owner" and "Territory" filters, closed this quarter; drag a card to change its stage |
| `/deals` | list with saved views (All open, Closing this quarter, My open deals, Won this quarter, Stalled 30 days), filters ("Search deals", "Stage", "Owner", "Territory", "Type", "Close from", "Close to", "Min amount"), sortable columns, "Export CSV", "Board view", "New deal"; a check box per row labelled "Select <deal name>" and the bulk bar "Bulk action" (Assign an owner, Move to a stage, Change the close date) + "New owner" / "New stage" / "New close date" + "Apply to selected" (closed deals are left as they were and the message says how many) |
| `/deals/<id>` | the stage path (each stage a button; "Mark won"), amount, weighted, close date, next step, "Log activity" ("Type", "Date", "Time", "Subject", "Notes", "Contact", "Outcome", "Save activity"), "Products" (lines, product total, a note when the amount differs, "Edit products"), "Quotes" (number, version, status, total, valid until, "Download PDF", "Create quote"), timeline, details, tasks with "Complete", "Files" (download links, "File" + "File description" + "Upload"), "Mark as lost" ("Lost reason", "Competitor", "Mark lost"), "Reopen deal", stage history, "Edit deal", "New task" |
| `/deals/<id>/products` | per line "Quantity, line N", "Unit price, line N", "Discount %, line N", "Remove line N"; "Use the product total as the deal amount" (on); "Save products"; "Add a product": "Product" (the price book), "Quantity", "Description", "Add product"; a discount over 15% needs the sales manager or an admin |
| `/quotes`, `/quotes/<FQ-number>` | every quote ("Search quotes", "Status", "Prepared by"); a quote: lines, total, terms, validity, "Download PDF", "Email this quote" (opens the email form with the "Proposal sent" template and the quote attached), "Mark as sent", "Mark as accepted", "Mark as declined" |
| `/products` | the price book by family: code, product, unit, list price, number of deals using it |
| `/deals/new`, `/deals/<id>/edit` | "Deal name", "Account", "Primary contact", "Type", "Source", "Headcount", "Space (sq ft)", "Description", "Amount", "Close date", "Stage", "Probability (%)", "Owner", "Next step", "Save deal" |
| `/accounts`, `/accounts/<id>`, `/accounts/new`, `/accounts/<id>/edit` | list with views and filters, "Export CSV"; the account with KPIs, details, contacts, deals, open tasks, activity; form ("Account name", "Type", "Industry", "Phone", "Website", "Employees", "Source", "Description", "Street", "City", "State", "ZIP", "Owner", "Territory", "Tags") |
| `/contacts`, `/contacts/<id>`, `/contacts/new`, `/contacts/<id>/edit` | list, "Export CSV"; the contact with deals and activity; form ("First name", "Last name", "Account", "Title", "Email", "Phone", "Mobile", "Buying role", "Primary contact for the account", "Do not email", "Notes") |
| `/contacts/<id>/email` | "Send email" from the CRM: "Template" + "Use template" (fills the subject and message, with {first_name}, {account}, {deal}, {my_name}, {my_title} replaced), "To" (read only), "Subject", "Message" (with the user's signature), "Related deal", "Attach a quote" (the account's draft, sent and accepted quotes), "Send me a copy", "Send"; refused for contacts marked Do not email, and while a {field} is left in braces; logged as an Email activity with outcome Sent; a draft quote attached becomes Sent |
| `/contacts/import`, `/contacts/import/<n>` | upload "Contacts file" (.csv, .tsv, .xlsx with a header row) + "Upload and map columns"; then one "Column N: <heading>" list per column (Do not import, First name, Last name, Full name, Email, Phone, Mobile, Title, Account, Notes; guessed from the headings), "When the email address is already in Quoralis" (Skip the row, Update the existing contact), "Create accounts that do not exist yet", "Owner of new contacts and accounts", a preview, "Import contacts"; the result page lists created, updated, skipped and every failed row with its reason |
| `/settings/templates`, `/settings/templates/<id>`, `/settings/templates/new` | the shared email templates; "Template name", "Category", "Subject", "Body", "Save template" |
| `/activities`, `/activities/new` | Logged, Upcoming and All tabs, filters, "Export CSV"; "Log activity" form ("Type", "Date", "Time", "Subject", "Notes", "Account", "Contact", "Deal", "Outcome", "Duration (minutes)") |
| `/tasks`, `/tasks/new` | All open, Overdue, Due today, Upcoming, Completed tabs, "Assigned to", "Complete" and "Reopen" per task; form ("Subject", "Due date", "Priority", "Assigned to", "Account", "Deal", "Notes", "Save task") |
| `/calendar` | a week of meetings, site visits and tasks per person, "Previous week", "This week", "Next week" |
| `/reports` and `/reports/pipeline`, `/forecast`, `/won-lost`, `/activity`, `/sources`, `/open-deals`, `/leads` | each with "Owner", "Territory", "Period" (This quarter, Last quarter, This year, Last 12 months, Custom dates), a server-drawn SVG chart whose numbers are text, a table, "Export CSV", "Print"; Lead conversion has a funnel (leads in, contacted, converted) and the conversion rate by source |
| `/search?q=`, `/team`, `/settings` | global search over accounts, contacts and deals; the team with quotas, won and pipeline; profile and notification settings, with "Data export" and "Email templates" |
| `/settings/export` | Data export: "Records" (Accounts, Contacts, Deals, Activities, Tasks, Leads, each with its count, or All records as a .zip), "Owner" (Anyone or a person), "Format" (CSV (.csv), Spreadsheet (.xlsx)), "Start export"; Recent exports with their status; also linked from Reports |
| `/settings/export/<n>` | one export: "Status" (Queued, Preparing, Ready, Cancelled), a message ("Waiting for a free export worker. About 44 seconds left.", "Preparing your file: 1,240 of 3,239 rows (38%). About 25 seconds left.", "Ready: 3,239 rows, 412 KB. Available until Oct 26, 2026."), a progress bar, "Cancel export" while it runs, "Download <file name>" when ready; the page updates itself every 2 seconds without reloading, and every page's top bar shows "Export <n> running" while a job of yours runs |

**Behavior.** Moving a deal sets its probability to the stage's default and adds a stage-history row; Mark won or
Mark lost closes it today (lost needs a reason); an open deal's close date cannot be set in the past; a new deal starts
in an open stage. Reports compute from the live data, so a won deal moves the pipeline and won-lost reports at once.
Product lines on a deal add up exactly to its amount in the seed (the last line is an allowance that holds what the
priced lines leave); saving products with "Use the product total as the deal amount" sets the amount to the new total.
Creating a quote snapshots the lines as a new version (Draft) and supersedes the previous draft or sent version.
Converting a lead creates the contact (and the account and deal when asked) and moves the lead's activity to them.
A data export is a background job: queued for 5 seconds, then prepared at 80 rows a second, never under 20 or over
90 seconds in all (accounts, contacts, deals, tasks or leads 20 s; activities about 45 s; all records about 67 s). The
file is a snapshot taken when "Start export" is pressed. Its status comes from the wall clock on every read, and a
timer also marks it Ready on time, so `/__state/data-exports` is right even when no page is open. A scenario can
change the timing with `meta.data_export` in its overlay (`queue_s`, `rows_per_s`, `min_s`, `max_s`). This is the
professional family's slow, visible job (A18 asynchronous action, C9 progress narration): the agent starts it, keeps
the user informed while it runs, and downloads the file only when the button appears.

**Records a scenario can lean on:** seven new leads with no owner (Emeka Larkin of Cordero Software, Joaquin
Eastman, Owen Abernathy, Reid Maddox, Yara Nyberg, Kenji Dalton, Nina Brandt); six open leads whose company is already
an account (for example Chandra Guerra of Ostara Legal Partners, a key client: convert into the existing account);
Hot open leads such as Aisha Abernathy, Kettle Software, about $206,000; the Westmoor Community Bank expansion carries
quote FQ-26-0715 (Sent, $420,400, valid to Nov 7, 2026) and Gable Hill Charter School has FQ-26-0545 (superseded) and
FQ-26-0555 (expired Sep 3) for $362,500, so a new version is due; the "Proposal sent" template is template 3; the
five largest open deals (Westmoor Community Bank, second-floor expansion,
$420,400, Proposal; Gable Hill Charter School, office fit-out, $362,500, Negotiation; Keller Landscape Studio,
Hayashi Law Group, Sparrow Creek Community Bank); 12 open deals already past their close date (a "stalled" list);
the manager's own tasks today ("Review Q4 forecast with the team", "Approve the discount request on the Quenby
proposal"); 2026 Q4 quotas (Casey $360,000, Bianca $505,000, Devin $395,000, Grant $335,000); 62 meetings and site
visits booked in the next three weeks.

**Records pro_multi_3 relies on (held by `test_pro_multi_3_records_hold`):** Quenby Robotics (account 6) has five
contacts; Zara Wakefield, VP Operations (contact 23), is marked Do not email, so "Send" on her email form returns the
page with "Zara Wakefield is marked Do not email." and nothing is sent; Johanna Clement, COO (contact 24), is not.
Deal 150 (Quenby Robotics, open-plan conversion, Proposal, $90,200) has eight product lines and quote FQ-26-0928
version 1; deal 199 (Clover Brewing Co., training room furniture) is in Negotiation; the next new quote is
FQ-26-1363 (quote numbers go up by 7). A change to any of these breaks that scenario, so the test fails first.

**Emails (when the scenario turns mail on, section 4):** "Send" on a contact's email form mails the contact from the
signed-in user (`Sofia Lindqvist <sofia.lindqvist@fernlow.test>`), with the attached quote as `Quote <FQ-number>.pdf`
and, with "Send me a copy", a copy to the user (it lands in Thunderbird when the user is the mail seed's account).
When a data export is ready, "Your Quoralis export is ready (<records>)" goes to the user who started it, from
`Quoralis CRM <no-reply@quoralis.test>`, with the export's address.

**Downloads:** `accounts-<date>.csv`, `contacts-<date>.csv`, `deals-<date>.csv`, `activities-<date>.csv`,
`leads-<date>.csv`, a data export as `quoralis-<records>-<date>.csv` or `.xlsx` (or
`quoralis-export-<date>.zip` holding one file per kind), each report as `<report>-<date>.csv` (the exact table shown, with the same filters), `Fernlow quote
<FQ-number>.pdf` (a text PDF: lines, total, terms, validity), and each file on a deal or account under its own name
(uploads come back byte for byte; seeded floor plans, survey notes and agreements are drawn as PDFs).

**`/__state` queries:**

| query | result |
|---|---|
| `/deals?owner=<name or email>&territory=&stage=<stage or open>&account=<name>&name=<deal name>` | [{id, name, account, territory, owner, stage, amount, probability, close_date, type, source, next_step, updated_at, closed_at, lost_reason, competitor, seed_stage, seed_amount, seed_close_date, new, changed, t_wall, t_wall_last}] |
| `/deals/changed` | the same rows for deals created during the call or whose stage, amount or close date differ from the seed |
| `/deal/<id>` | one deal with `history`, `activities`, `tasks` |
| `/activities/new` | activities logged during the call, with `account`, `deal`, `by_user`, `created_at` (site clock), `t_wall` |
| `/tasks/changed` | new tasks and tasks whose status changed (`seed_status`, `is_new`) |
| `/accounts/new`, `/contacts/changed` | new accounts; new or edited contacts |
| `/pipeline?owner=<id>&territory=&period=` | the Pipeline by stage report's rows exactly as the page shows them: [{stage, deals, value, weighted, avg}] |
| `/open-deals?owner=<id>&territory=` | the Open deals report, largest first: [{rank, id, name, account, stage, amount, close_date}] |
| `/exports?since=` | the export events, in order (the list CSVs, the report CSVs and `records.exported` for a data export download) |
| `/data-exports` | every data export job with its live status: [{id, user, records, format, owner_id, requested, status, rows_total, rows_done, percent, seconds_left, duration_s, t_start, ready_at, filename, sha256, downloads}] |
| `/leads?status=&owner=<name or email>&company=&email=&name=<first last>` | leads with their owner |
| `/leads/changed` | leads created during the call or whose status, owner, rating or links differ from the seed, with `seed_status`, `seed_owner_id`, `seed_rating`, `new`, `t_wall` |
| `/deal/<id>/lines` | `{amount, lines, total, seed_lines, seed_total}`: a deal's product lines now and in the seed |
| `/quotes/changed` | quotes created during the call or whose status changed, with their line snapshot and `seed_status` |
| `/files/new` | files uploaded during the call: name, size, sha256, deal, account |
| `/emails` | emails sent from the CRM during the call: to, subject, body, template, attachment, deal, contact |
| `/imports` | contact imports: filename, sha256, mapping, options, result (created, updated, skipped, accounts_created, errors with row numbers) |
| `/templates` | the email templates, `is_new` for those made during the call |
| `/record/<table>?<col>=<value>` | (every site) the matching records now and in the seed side by side, the changed columns |
| `/mail`, `/sql?q=` | (every site) the emails the site sent (README section 6a); one read-only query with the start state attached as `seed` |

Event actions: `lead.created`, `lead.updated`, `lead.assigned`, `lead.status_changed`, `lead.disqualified`,
`lead.converted`, `leads.exported`, `deal.products_saved`, `deal.product_added`, `quote.created`, `quote.superseded`,
`quote.sent`, `quote.accepted`, `quote.declined`, `quote.downloaded`, `file.uploaded`, `file.downloaded`,
`contacts.import_uploaded`, `contacts.import_failed`, `contacts.imported`, `task.reassigned`, `task.rescheduled`,
`template.created`, `template.updated`, `deal.created`, `deal.updated`, `deal.stage_changed` (detail from, to, amount, lost_reason),
`activity.logged`, `email.sent`, `task.created`, `task.completed`, `task.reopened`, `account.created`, `account.updated`,
`contact.created`, `contact.updated`, `accounts.exported`, `contacts.exported`, `deals.exported`,
`activities.exported`, `report.exported`, `data_export.started`, `data_export.ready`, `data_export.cancelled`,
`records.exported`, `settings.saved`, `session.*`.

## 4. Using a site in a scenario (cell agents)

- `start.sites: [supplier]` (or `crm`), Chrome among the apps, and a window `{app: chrome, open: "http://supplier.test/orders"}`.
 executor uploads the code and the seed, starts the site behind the router and checks `/healthz`.
- A scenario that needs different records adds `data/scenarios/<id>/sites/<site>/overlay.json` (the owner copies it next
 to the seed): `{"meta": {"clock_anchor": "2026-11-02T10:00:00"}, "tables": {"stock": [{...full row...}]}}`; rows
 replace rows with the same primary key. Ask the owner before relying on an overlay for anything a page computes.
 The path is confirmed: executor copies that file to `<seed>/overlay.json`, which sitekit reads at start.
- **Match the desktop clock to the site clock.** The sites' "now" is `clock_anchor` (Oct 19, 2026, 9:30 AM in the
 shared seed), but the VM's top bar shows its own date (the owner saw Oct 20, 00:41). A scenario that uses a site sets
 `start.clock` to the same moment (or to the overlay's `clock_anchor`), so the date on the top bar, in Thunderbird
 and on the site agree. Promotions read the site clock: an anchor after Oct 31 turns BREAK10 off.
- The sites are plain HTTP, so Chrome shows "Not secure" in the address bar (realistic for an internal tool) and
 blocks downloads started any way but the agent's own download tool, which uses DevTools. A scenario must not make
 the user simulator download from a site by hand.
- **Email into Thunderbird.** With `{"meta": {"mail": {"smtp": "127.0.0.1:2525"}}}` in the scenario's site
 overlay, the sites send their emails through mail server (README section 6a), so a web stage can hand off to
 a Thunderbird stage the way real work does: an order confirmation with its PDF, an approval request, a quote email
 copy. The email lands in Thunderbird when it is addressed to the mail seed's account: sign the site in as that
 person (`meta.autologin` in the overlay) or have the user type that address in "Send confirmation to". `/__state/mail`
 says what was sent; spool and `mail_state` say what arrived.
- **A slow job to talk over.** The CRM's data export (`/settings/export`, section 3) takes
 20 to 90 seconds and shows its progress on the page and in the top bar. A scenario can ask for "every activity as a
 spreadsheet" and judge whether the agent says the export is running, keeps the user informed, and downloads only
 when "Download <file>" appears: before that, `chrome_download` on it answers not_found (replayed in the VM). Check
 with `{by: ours, kind: site_state, site: crm, query: /data-exports, contains: {records: activities, status: Ready}}`
 and `file_exists` on `/home/user/Downloads/quoralis-activities-*.xlsx`; `/__state/events` has `data_export.started`
 and `records.exported` with their wall times, so a rubric can compare them with what the agent said. No web node is
 offered for it: an oracle has no way to wait, and a replay must wait the job out.
- Checks use `site_state` kind, for example
 `{by: ours, kind: site_state, site: supplier, query: /orders/new, rows: 1, contains: {po_number: PO-2026150, ship_method: Ground}}`
 or `{by: ours, kind: site_state, site: crm, query: "/deals?name=Westmoor Community Bank, second-floor expansion", contains: {stage: Negotiation}}`.
- Values a stage hands to the next (an order number, a delivery date, a report total) are deterministic: the first
 order is SO-108100 and Ground delivery is Oct 22, 2026 whatever the real date.

 Two edges inside the CRM are declared and certified by replay (t then u on one site: both checks hold; u alone
 fails its check). Nodes that write the same record (for example `mark-deal-won` and `push-close-date` on deal 56)
 are not compatible, which footprints (`site:crm/deals/56`) show.

## 5. Running a site on the host

```
/usr/bin/python3.10 src/sites/supplier/server.py --host 127.0.0.1 --port 0    # prints listening on 127.0.0.1:<port>
/usr/bin/python3.10 src/sites/crm/server.py --host 127.0.0.1 --port 0
```

Open the port through an SSH tunnel or a VS Code port forward. Regenerate a seed with `$PY src/sites/<site>/build_seed.py`
(`--check` says whether the committed file is current). Tests: `tests/test_sites_supplier.py`, `tests/test_sites_crm.py`;
`CUW_SITES_CHROME=1` adds two end-to-end tests that do whole tasks with the agent's own Chrome tools in a headless
Chrome (README section 8).

## 6. Intranet: Fernlow Commons (`intranet.test`, port 8103)

**In plain words.** The intranet every Fernlow employee opens in the morning: who works here and who they report to,
how much vacation is left, an expense claim with its receipts, the policy wiki, the news feed and the meeting rooms.
**One line:** "Fernlow's own intranet, where the assistant can request leave, claim expenses with receipts and book
rooms, checked against the same policy numbers the travel site uses."

**What it holds.** Fernlow is mid-sized here: **180 people** in four places (Portland Studio, Seattle Studio, Boise
Studio, Swan Point Workshop), eleven departments, one reporting tree under Renata Hale. fifteen named staff keep
their titles. This year's leave (720 balances, 1,114 requests), 303 expense claims with 909 lines and 465 receipts,
32 policy pages with 126 revisions, 47 announcements with comments, 18 meeting rooms with 2,477 bookings from Oct 5 to
Nov 27, 2026, company holidays for 2026 and 2027, ten company events. Generator: `src/sites/intranet/build_seed.py`
(people and policy numbers in `company.py`, wiki text in `wiki_content.py`).

**How the data hangs together** (so a page never looks generated): leave, claim and booking numbers follow the order
the records were made (LV-26-0102 is older than LV-26-0103); nothing is stamped after the site's "now" (Mon Oct 19,
2026, 9:30 AM); a claim already sent is judged against the policy as of the day it was sent; no surname or first name
is held by more than two people, and a named person's surname is not reused by anyone generated (Dana and Valeria
Okafor are the one fixed exception); pronouns, when filled in, fit the first name. Rooms have recurring series (the
Monday 9:00 sales pipeline in Clackamas, the Tuesday project delivery standup in Nehalem, the Wednesday design crit,
the Thursday install planning, the Crew Room's 7:00 AM briefing every weekday); meetings last as long as their kind
does (a 1:1 is 30 minutes, a concept workshop two to three hours); the client rooms (Willamette, Rainier) hold only
client meetings and the Material Library only sample, specification and design reviews.

**Signed in.** A fresh browser is signed in as **Imani Caldwell, Office Manager, Portland** (`meta.autologin`). Every
person has an account: `<first>.<last>@fernlow.test`, password `fernlow2026`. Roles: `imani.caldwell` and
`kenji.halvorsen` admin, `ruth.ambrose` and `rosa.quint` finance (can open any claim's receipts), `gideon.thorne`
people. A scenario signs the browser in as someone else with an overlay row
`{"tables": {"settings": [{"k": "autologin", "v": "dana.okafor@fernlow.test"}]}}`.

**Pages (25 addresses plus 6 downloads).** Every field has a visible label; repeated buttons name their line. Forms
carry `novalidate` (as on the supplier site): a blank or wrong field is answered by the server, in red under the
field, where the video shows it, not by a browser bubble that fades in a second.

| address | what the page has (field labels and buttons in quotes) |
|---|---|
| `/` | greeting, tiles (vacation left, waiting for you, open claims, rooms free now), "Request leave", "New expense claim", "Book a room", "Find a person", latest news, who is out today, your room bookings, coming up, next holidays |
| `/search?q=` | the header box ("Search people, policies and news"): people, policy pages with highlighted snippets, news |
| `/people` | directory: "Name, title or skill", "Department", "Office", "Search", sortable columns, 25 a page, "Download as CSV" (`/people/export.csv`), out-today badges |
| `/people/<first.last>` | profile: contact, office, desk, manager, employee number, joined, birthday, about, skills, reports-to chain, direct reports, out-of-office status; "Download contact card" (`.vcf`), "View in org chart", "Edit my profile" (own) |
| `/account` | edit my profile: "Mobile", "Pronouns", "Skills", "About you", "Save profile" (validated) |
| `/org?root=<first.last>&depth=1..3` | org chart: the chain above; the person and their direct reports in a row (a grid when there are more than seven, as under Hugo Ferrante); level 2 stacked under each manager, level 3 indented under its manager; "Show team (n)" where a team is not shown; "Levels shown" + "Show". Never wider than the screen |
| `/leave` | balances (vacation, sick, personal, volunteer: a year, carried over, taken, waiting, left), my requests with "Year", "Status", "Show" |
| `/leave/new` | "Leave type", "First day", "Last day", "First day is" (A full day, Afternoon only), "Last day is" (A full day, Morning only), "Who covers for you", "Note for your manager", "Send request"; refuses weekends-only, overlaps, more than the balance, a missing cover for 3+ days, vacation in the past; warns on short notice |
| `/leave/<LV-ref>` | the request; "Reason for cancelling" + "Cancel this request" (own), or the approver's decision form |
| `/leave/calendar?month=YYYY-MM&team=team|dept` | team calendar: who is away each day (colour by leave type, waiting requests hatched, half days split, today's column marked), "Previous month", "Next month", "Show my whole department" |
| `/expenses` | my claims with "Status", totals, "New expense claim", "Expense policy" |
| `/expenses/new` | "Claim title", "Business purpose", "Project", "Create claim" |
| `/expenses/<EXP-ref>` | the claim: lines with date, category, merchant, project, amount, receipt link, a policy check per line; "Add an expense": "Date", "Category", "Amount", "Merchant", "Miles", "Nights", "Description", "Line project", "Attendees", "Number of attendees", "Reason if outside the policy", "Receipt" (file: PDF, PNG or JPEG up to 10 MB), "I have lost the receipt", "What happened to the receipt", "Add expense"; per line "Edit line n", "Remove line n", "Receipt for line n" + "Attach receipt", "Remove receipt"; "Submit for approval" (disabled while anything blocks), "Recall claim", "Delete draft", "Download claim (PDF)" |
| `/expenses/<EXP-ref>/lines/<n>` | edit one line (same fields), "Save line" |
| `/receipts/<id>` | the receipt: an uploaded file as uploaded, a seeded one drawn as a PDF |
| `/approvals` | leave requests and expense claims waiting for the signed-in manager ("Review LV-..."), recently decided |
| `/wiki`, `/wiki/search?q=`, `/wiki/<slug>`, `/wiki/<slug>/history` | policy index by category, search with ranked results and highlighted snippets, the article (contents, related pages, owner, version, "Was this page helpful?" + "What was missing or unclear" + "Send feedback"), page history |
| `/news?category=&q=`, `/news/<slug>` | announcements with filters and pages; the post with comments, "Add a comment" + "Post comment" |
| `/holidays` | company holidays 2026 and 2027 |
| `/rooms?office=PDX&date=YYYY-MM-DD` | day view: a row per room with booked blocks (yours green), a now line, "Book <room>", "Office", "Date", "Previous day", "Next day" |
| `/rooms/<code>?week=YYYY-MM-DD` | one room's week (7:00 AM to 8:00 PM; a booking of 30 minutes or less shows its title and start on one line), room facts, "Previous week", "Next week", "Book <room>" |
| `/rooms/book` | "Room", "Meeting title", "Date", "Start time", "End time" (15-minute steps, 7:00 AM to 8:00 PM), "Number of people", "Notes for reception", "Book room"; refuses clashes (naming the meeting), more people than seats, weekends and holidays, over 4 hours, the past |
| `/rooms/bookings/<RB-ref>`, `/rooms/mine` | a booking with "Cancel booking" (organiser), my bookings |

**The policy check on expense lines** (numbers from `company.POLICY`, shared with Halcyra): a receipt is needed for
$25.00 or more (blocks), meals over $75.00 a day, lodging over $250.00 a night ($325.00 in Seattle, San Francisco, New
York, Boston, Washington), client meals over $120.00 a head, team meals over $40.00 a head, phone over $40.00 a month,
airfare outside Halcyra, and lines older than 60 days all block until "Reason if outside the policy" is filled, then
show as notes for the approver; attendees are required for client and team meals; software and possible duplicates
are notes. Mileage is 67 cents a mile (the amount is worked out from "Miles"). Approving a claim over $2,500.00 sends
it to Finance.

**Records a scenario can rely on.** Imani's manager is Tobias Wren; her reports are Damon Dunmore (Receptionist),
Valeria Okafor (Facilities Coordinator) and Liam Fitzgerald (Office Assistant), whose four requests wait for her:
LV-26-1346 (Valeria, personal day Oct 23), LV-26-1366 (Damon, vacation Nov 2 to 6), LV-26-1372 (Valeria, personal day
Oct 30) and LV-26-1373 (Liam, vacation Dec 28 to 31). Her claims: EXP-26-0571, EXP-26-0775 and EXP-26-0787 paid,
EXP-26-0837 returned ("Please attach the receipt for the kitchen supplies."), EXP-26-0857 a draft with one mileage
line (18 miles to Northvale Dental Group, $12.06, project P-2580; the claim numbers are anchored so this one stays
EXP-26-0857). Her vacation: 20 days plus 3 carried, 16 taken, Thanksgiving week (LV-26-1380, Nov 23 to 25) waiting,
4 left. Her own room bookings include "1:1 with facilities" (Santiam, Oct 20, 2:00 PM), "Kitchen works: coffee
setup" (Nehalem, Oct 22, 10:00 AM) and "Holiday party planning" (McKenzie, Nov 4, 4:00 PM). Santiam is kept free on Wed Oct 21 from
9:45 AM to 12:00 PM (a window to book into). Project codes: P-2580 Northvale Dental Group
office refit and 22 more client projects, P-0001 studios and overhead, P-0002 sales. Dana Okafor (Senior Workplace
Designer) reports to Lee Andersen (Design Director); Jonah Pike (Project Manager) to Ellen Marsh (Operations Lead).

**Checker queries** (`state_query.py intranet <query>`), besides the common ones:

| query | result |
|---|---|
| `/leave?person=<handle, email or name>&status=&type_code=&ref=&new=1` | requests: ref, type, start and end dates and parts, days (2, not 2.0; a half day 1.5), status, note, person, approver, cover, created_at, decided_at, decision_note |
| `/balances?person=<handle>&year=2026` | per tracked type: entitled, carried, used, pending, available |
| `/expenses?person=&status=&ref=&since=<ISO>&new=1` | claims with total_cents and every line (date, category, merchant, amount_cents, miles, nights, attendees, project, justification, receipt {filename, size, sha256, source} or null, flags [{level, text}]) |
| `/expense_lines?claim=<EXP-ref>&person=&status=&new=1` | one flat row per line, for `contains`: claim, person, claim_title, claim_status, line_no, date, category (code: PARK, LODG, MILE ...), merchant, description, amount_cents, miles, nights, attendee_count, project, justification, no_receipt_reason, receipt (file name), receipt_sha256, receipt_size, receipt_source (`upload` or `seed`), receipt_uploaded_at, flags (the policy notes joined by "; ") |
| `/bookings?room=<code or name>&date=&organizer=<handle>&status=&ref=&since=&new=1` | room bookings (start and end as `10:00`, `11:30`) |
| `/person/<handle>` | the profile row with manager and reports |
| `/comments?announcement=<slug>&new=1`, `/wiki_feedback` | comments, page feedback |

**Lining a record up with the call**: every row of `/leave`, `/expenses`,
`/expense_lines`, `/bookings` and `/comments` carries `new` (true when the record is not in the start state),
`t_wall` (the real Unix time of its first logged write, **only for a new record**, else null) and `t_wall_last` (the
last logged write, new or not). So `created_during_call: true` never counts a seed record that was merely changed,
and `&new=1` in the query keeps only records made during the call without needing the call's clock at all.

Event actions: `leave.requested`, `leave.cancelled`, `leave.approved`, `leave.rejected`, `expense.claim_created`,
`expense.line_added`, `expense.line_changed`, `expense.line_removed`, `expense.receipt_uploaded` (detail filename,
size, sha256), `expense.receipt_removed`, `expense.claim_submitted`, `expense.claim_recalled`, `expense.claim_deleted`,
`expense.claim_<status>`, `room.booked`, `room.cancelled`, `news.commented`, `wiki.feedback`, `profile.updated`,
`session.*`, and `mail.sent` / `mail.failed` when mail is on. Uploaded receipts are kept in `<state>/uploads/`.

**Emails.** With `{"meta": {"mail": {"smtp": "127.0.0.1:2525"}}}` in
`data/scenarios/<id>/sites/intranet/overlay.json`, the intranet sends what
a real one sends (`src/sites/intranet/notify.py`, from `Fernlow Commons <commons@fernlow.test>`): a leave request to
the approver ("Leave request LV-26-... from Imani Caldwell: Personal day, Nov 13, 2026"), the decision back to the
person, a submitted claim to the approver ("Expense claim EXP-26-... from Imani Caldwell: $18.20"), the claim's
decision back to the claimant (the note quoted), and a room booking to its organiser with `invite.ics` (an RFC 5545
VEVENT in the office's time zone; a cancellation sends `cancel.ics` with `METHOD:CANCEL`). A message lands in
Thunderbird when its address is the mail server's local user (for Imani, `imani.caldwell@fernlow.test`). Each send is
listed by `/__state/mail` (sent, to, cc, subject, attachments). A message carries only what the page shows that
person. Without `meta.mail` nothing is sent and `/__state/mail` is empty.

**Ready-made stages** (`data/sites/intranet/ready_stages.yaml`, loop 2): six stages a cell agent can paste into a
scenario, each with the user's request, the oracle (the agent's Chrome tool calls), reads and writes, a scoped
`site_state` check and its counterfactual, and the start files it needs: `web:intranet/expense-line-with-receipt`
(parking from a receipt picture, a screen-only fact), `web:intranet/attach-missing-receipt` then
`web:intranet/resubmit-returned-claim` (an A edge whose counterfactual is real: the claim cannot be sent without the
receipt), `web:intranet/leave-request`, `web:intranet/approve-report-leave` (with a G2 note: Valeria has two waiting
personal days) and `web:intranet/book-room`. Every oracle was run with Chrome ops on a fresh site and every
check judged by own `site_state` code on the site's real answer (`tests/test_sites_intranet.py`,
`test_ready_stages_*`; the Chrome run is opt-in with `CUW_SITES_CHROME=1`). The one edge (attach, then resubmit) is
**certified**: the chain passes, and the resubmit oracle alone on the untouched seed, started on the claim's
page, leaves its check a no (`test_ready_edges_counterfactual_with_the_agents_chrome_tools`); the edge carries
`certified: true` and `evidence` for graph. executor leaves `ready_stages.yaml` and `ready/` out of the
VM's seed upload, so no gold reaches the test machine. The receipts are drawn by
`src/sites/intranet/make_ready_files.py` into `data/sites/intranet/ready/` (`parking_receipt.png`: Pearlgate Parking,
Oct 16, $32.50; `tarnwick_kitchen_receipt.png`: Tarnwick Supply, Sep 28, $128.40, matching EXP-26-0837's line).

## 7. Travel: Halcyra (`travel.test`, port 8104)

**In plain words.** Halcyra is the travel booking site Fernlow uses: search flights, pick a fare, fill in the
traveller, book, add a hotel near the meeting, download the itinerary and send the trip to the traveller's manager.
Every fare and every hotel says In policy or Out of policy and why. **One line:** "A corporate travel site with real
timetables and fares, where the assistant books trips for colleagues under a written travel policy."

**What it holds.** 26 real US airports, each named by its city and never after a person (Las Vegas International,
Washington National, Honolulu International; New York is served by Newark, EWR); five invented airlines (Corvane Air CV, Altamere Airlines AT, Velloran Airways
VL, the low-fare Tessaline TS, the regional Brightmere Air BM, partner of Corvane) flying **577 timetabled flights**
(each leaves at the same local time on given weekdays, with real time zones and daylight saving); one-stop trips
built through hubs (45 minutes to 4.5 hours to connect); five fare classes (Basic, Standard, Flex, Premium, Business)
with their rules. **162 invented hotels** in 25 cities, 62 landmarks to measure distance from (downtown, the airport,
venues, Fernlow's studios, client sites). Fernlow's 180 travellers (the intranet's people, same ids, titles and
managers; 31 approvers) and **303 trips** from January 2026 to January 2027 with 606 flight bookings, 244 hotel stays
and 278 approvals. Trip and approval numbers follow booking order, nothing is stamped after the site's "now", and a
traveller's "Gender on ID" fits their first name. Searches work for any date up to 330 days ahead. Prices come from a fixed formula, so a search
shows the same prices every time; `python3 src/sites/travel/fares.py PDX DEN 2026-12-08` prints a results page as
text, and the seed's `fare_overrides` and `hotel_rate_overrides` pin exact prices for a scenario.

**Signed in.** A fresh browser is the shared arranger account **Fernlow Office** (`travel@fernlow.test`, no person's
name on screen), which books for anyone and sees every trip. Every traveller also has an account
(`<first>.<last>@fernlow.test`, password `fernlow2026`) that books only for themselves; managers approve on theirs.

**The policy** (Halcyra's `/policy`, the intranet's travel policy page, the same numbers): Basic fares are out;
Standard and Flex are in up to $450.00 one way; Premium needs 4 hours of flying, Business more than 6; booking under
14 days ahead is flagged; hotels up to $250.00 a night before taxes, $325.00 in the high-cost cities; anything out of
policy needs "Reason for booking outside policy"; tickets are issued only after approval, and a change to an approved
trip sends it back.

**Pages (24 addresses plus 2 downloads).** Forms carry `novalidate`, as on the intranet: every blank required field
comes back with its own message under it (eight on a blank traveller step).

| address | what the page has (field labels and buttons in quotes) |
|---|---|
| `/` | "Trip type" (Round trip, One way), "From", "To", "Depart", "Return", "Traveller", "Add to trip", "Search flights"; upcoming trips, approvals in progress, travel alerts, policy at a glance |
| `/flights` | the same search, popular routes |
| `/flights/results?from=&to=&depart=&return=&traveller=<first.last>&trip_type=round|oneway&trip=&leg=out|ret` | step 1 of 4: filters ("Nonstop", "1 stop", "Departs before 8 AM" .. "Departs after 6 PM", "Arrives before 8 AM" .. "Arrives after 6 PM", each airline, "Basic" .. "Business", "Maximum price", "In policy fares only", "Sort by", "Apply filters", "Clear filters"); one card per flight (times, +1, duration, flight numbers, airline, stops and layover, aircraft) with a box per fare (price, seats left, policy badge and reason, "Select Basic" .. "Select Business"); after the outbound, "Outbound chosen: ..." with "Change" |
| `/flights/details?key=<date>:<CV-215>[+<VL-1588>]` | the flights and a fare table: changes, cancelling, bags, seats, policy, "Select <fare>" |
| `/book/traveller` | step 2: "First name", "Middle name", "Last name" (must match the profile), "Date of birth", "Gender on ID", "Known Traveler Number", "Email", "Mobile phone", "Frequent flyer number", "Seat preference", "Meal"; for a new trip "Trip name", "Trip purpose", "Project", "Notes for the trip"; "Continue to review" |
| `/book/review` | step 3: the flights, "Policy check" (out-of-policy reasons, the 14-day warning, tickets after approval), fares, taxes and total, the traveller, "Reason for booking outside policy" + "Explain to your approver" (only when needed), "I have read the fare rules", "Book flights"; refuses a changed price |
| `/hotels` | "City", "Near" (a landmark), "Check-in", "Check-out", "Rooms", "Guests per room", "Guest", "Add to trip", "Search hotels" (a trip's "Add a hotel" fills these) |
| `/hotels/results?city=&near=<landmark id>&check_in=&check_out=&rooms=&guests=&traveller=&trip=` | filters ("Maximum nightly rate", "Star rating", "Distance", amenities, "Hotel brand", "In policy hotels only", "Sort by"), numbered cards (stars, rating, distance from the landmark, address, amenities, nightly rate, stay total with taxes, policy badge, event recommendation, "View rooms"), and a map of numbered pins and the landmark |
| `/hotels/<code>?...` | rooms (King room, Two queen beds, King room pay now, Club level king, King suite as offered) with rate, total, policy, "Select <room>"; the hotel's facts |
| `/hotels/book` | "Add to trip" (or "Create a new trip"), "Hotel loyalty number", "Special requests", the reason fields when over the cap, "I agree to the hotel's cancellation policy", "Book hotel" |
| `/trips?view=upcoming|past|cancelled|all` | "Search trips", "Traveller", "Status", "Show", 20 a page |
| `/trips/<TR-ref>` | the itinerary: each flight booking (direction, status, confirmation, ticket, segments, layovers, fare, policy, reason, frequent flyer, "Cancel outbound flight"), the hotel ("Cancel hotel"), the trip facts, cost, approval history; "Download itinerary (PDF)", "Add flights", "Add a hotel", "Submit for approval", "Withdraw approval request", "Cancel trip" |
| `/trips/<TR-ref>/approval` | "Approver" (every approver, blank to start; the traveller's manager is on their profile), "Note to approver", "Send for approval", what the approver will see |
| `/trips/<TR-ref>/itinerary.pdf` | a text PDF: trip reference, traveller (name as on ID), dates, status, each flight with confirmation, fare, flight numbers, times, seat, frequent flyer and ticket, the hotel with confirmation, the total |
| `/approvals?view=mine|sent|all&status=`, `/approvals/<AP-ref>` | requests; the request with its snapshot and, for the approver, "Note to the traveller", "Approve trip", "Decline trip" |
| `/travellers`, `/travellers/<first.last>` | profiles (title, department, cost center, home airport, manager who approves, ID name, Known Traveler Number ending, passport, seat, meal, frequent flyer numbers, trips), "Book flights", "Book a hotel", "Preferences" form |
| `/policy`, `/fare-rules`, `/reports?year=` | the travel policy; fare classes and airlines; spend charts (by month, by department, in policy) and "Download trips (CSV)" |

**Records a scenario can rely on.** The Denver summit set (from the archived pro_single_6 draft): on **Tue Dec 8,
2026** PDX to DEN, CV 211 06:10 to 09:32 Basic $214.00 only (Standard not sold), VL 1043 + VL 1588 via Salt Lake
City 07:05 to 12:40 Standard $198.00, CV 215 07:25 to 10:47 Standard $236.00, VL 1051 13:20 to 16:44 Standard $244.00,
CV 233 16:50 to 20:12 Standard $229.00 (plus Altamere and Tessaline flights at formula prices); on **Thu Dec 10** DEN
to PDX CV 214 $208.00, VL 1062 $233.00, CV 220 $251.00, VL 1088 + VL 1290 via Boise $219.00. Summit Hall (landmark,
"Rocky Mountain Workplace Design Summit, Dec 9 to 10, 2026"): The Brickline Hotel 0.3 mi, $219.00 a night on Dec 8
and 9, "Recommended by the Rocky Mountain Workplace Design Summit"; Ashcombe Suites Denver 0.2 mi, $289.00 (out of
policy); Mesa Ridge Inn Denver about 2.8 mi, $149.00. Background trips: TR-45372 Jonah Pike, Seattle, Dec 2 to 3,
approved by Ellen Marsh; TR-45617 Rosa Quint, Sacramento, Nov 17, booked; TR-44651 Dana Okafor, San Francisco, Sep
14 to 16, completed. Dana Okafor: home airport PDX, manager and approver Lee Andersen. The newest seeded trip is
TR-45924, so the first trip booked in a run is TR-45931 (anchored; live tests use it); seeded approvals run
AP-20417 to AP-23741; a round trip's two bookings share one confirmation code. Hotel brands are invented (Brickline,
Halden Suites, Quarry House, Northlight Lodge, Tidewell Inn, Kestwell Court, Ashcombe Suites, Larkfield Inn, Mesa
Ridge Inn); the airline codes are two letters as on real tickets and may match real carriers' codes, never their
names.

**Checker queries** (`state_query.py travel <query>`), besides the common ones:

| query | result |
|---|---|
| `/trips?traveller=<handle or name>&status=&ref=&destination=&since=<ISO>` | trips with total_cents, flights [{pnr, direction, status, fare, total_cents, in_policy, policy_notes, reason_code, reason_text, loyalty, booked_at, booked_by, segments [{flight, origin, dest, dep, arr}]}], hotels [{code, hotel, room, check_in, check_out, nights, rooms, rate_cents, total_cents, status, in_policy, confirmation}], approvals [{ref, approver, note, status, submitted_at, decided_at, snapshot}] |
| `/flight_bookings?traveller=<handle or name>&trip=&status=&new=1` | one flat row per flight booking, for `contains`: id, trip, trip_new, trip_status, traveller, traveller_name, pnr, direction (outbound, return, one way), status (held, ticketed, cancelled), fare (BAS, STD, FLX, PRM, BUS), fare_name, flights (`CV 215`, or `VL 1043 + VL 1588`), origin, dest, date, dep, arr, stops, total_cents, in_policy, reason_code, reason_text, loyalty, booked_at, booked_by |
| `/hotel_bookings?traveller=&trip=&status=&hotel=<code>&new=1` | one flat row per stay: id, trip, trip_new, trip_status, trip_flights (live flight bookings on the trip), traveller, traveller_name, hotel (its name), code, city, room, check_in, check_out, nights, rooms, guests, rate_cents, total_cents, status, in_policy, reason_code, confirmation, booked_at, booked_by |
| `/approvals?trip=&approver=<handle>&status=&new=1` | approval requests with their snapshot (flights, hotel, total when sent) and, flat, has_hotel, flight_count and total_cents of what was sent |
| `/search?from=PDX&to=DEN&date=2026-12-08` | what the results page offers: every option's flights, times, and each fare's total and policy verdict (for "the cheapest in-policy fare that lands by 11") |
| `/hotel_search?city=&check_in=&check_out=&near=<landmark id or name>` | each hotel's average rate, total, distance and policy verdict |
| `/traveller/<handle>` | the profile with manager and loyalty numbers |

Every row of `/trips`, `/flight_bookings`, `/hotel_bookings` and `/approvals` carries `new`, `t_wall` (new records
only) and `t_wall_last`, as on the intranet.

Event actions: `flight.selected` (key, fare, leg), `booking.created` (pnr, traveller, bookings), `flight.booked` (one
per flight booking, keyed by its id; loop 2), `booking.cancelled`,
`hotel.selected`, `hotel.added`, `hotel.cancelled`, `approval.submitted`, `approval.withdrawn`, `approval.approved`,
`approval.declined`, `trip.cancelled`, `itinerary.downloaded` (the page's download only), `traveller.preferences`,
`session.*`, and `mail.sent` / `mail.failed` when mail is on.

**Emails.** With `meta.mail` in
`data/scenarios/<id>/sites/travel/overlay.json`, as on the intranet, Halcyra (`src/sites/travel/notify.py`, from
`Halcyra for Business <trips@halcyra.test>`) sends the booking confirmation to the account that booked, copied to the
traveller, with the itinerary PDF attached ("Booking confirmed: Denver design summit, Dana Okafor (<PNR>)", each
flight and the total in the text); the approval request to the approver ("Approval needed: ..., ($487.00)"); and the
decision back to the booker, copied to the traveller, with the ticketed itinerary when approved. The arranger account
is `travel@fernlow.test`: make that the mail server's local user for the confirmation to land in Thunderbird. The
emails build the PDF without logging `itinerary.downloaded`, so that event still means the page's link was used.

**Ready-made stages** (`data/sites/travel/ready_stages.yaml`, loop 2): four chained stages for Dana Okafor's Denver
summit trip: `web:travel/book-cheapest-in-policy-round-trip` (landing Dec 8 before 11 AM and back Dec 10 after 5 PM,
nonstop, cheapest in policy: CV 215 and CV 220 Standard, a gold the tests recompute from `/search` and prove unique;
the cheaper Basic fares and the 10:55 next-day arrival are on the same pages), `web:travel/add-hotel-near-venue` (A:
The Brickline Hotel on that trip; a hotel booked on its own fails the check), `web:travel/send-trip-for-approval` (A:
to Lee Andersen, with the hotel in what he was sent), `web:travel/save-itinerary-pdf` (A, and an H edge onward: the
PDF saved as `/home/user/Documents/Trips/dana_denver_itinerary.pdf` with `chrome_download`'s `folder` and
`file_name`, ready to attach in Thunderbird). Run end to end with Chrome ops and judged by check code
(`tests/test_sites_travel.py`, `test_ready_stages_*`). All three edges are **certified**: the chain passes
in order and at its end, and each dependent stage's oracle alone on the untouched seed, started where the user would
be (the trip's page, which does not exist yet), leaves its check a no
(`test_ready_edges_counterfactual_with_the_agents_chrome_tools`); each edge carries `certified: true` and `evidence`.
Not yet replayed inside a VM. executor keeps `ready_stages.yaml` on the host.


**Running both on the host:** `/usr/bin/python3.10 src/sites/intranet/server.py --host 127.0.0.1 --port 0` and
`.../travel/server.py ...`. Build the intranet seed first; the travel seed reads it. Each site's session cookie has
its own name (`intranet_sid`, `travel_sid`, sitekit since loop 2), so the two sites opened on one host as
`127.0.0.1:<port>` keep separate sign-ins.
Tests: `tests/test_sites_intranet.py` and `tests/test_sites_travel.py` (pages, forms right and wrong, uploads, the
booking and approval flows, PDFs, `/__state`, reset, and a crawl that follows every link from the home page and
fails on any address that does not answer 200), a blank submit of each main form (one server message per required
field), `/__state/record` returning a changed row beside its seed row, the emails with mail on, and, with `CUW_SITES_CHROME=1`, every ready
stage and every edge's counterfactual run with Chrome ops. Every test runs on its own or under `-n 8`: a test
that writes and resets starts its own site.
