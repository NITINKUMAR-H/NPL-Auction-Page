# Nagarjuna Premier League — NCET Auction Website

A reusable auction website for Nagarjuna College of Engineering & Technology
(NCET), Bengaluru — Devanahalli, est. 2001, NAAC A+.
Event: **Nagarjuna Premier League** — the NCET player auction.

- **Frontend:** HTML / CSS / JavaScript (vanilla, no build step)
- **Backend:** Python + Flask
- **Database:** PostgreSQL on Neon when `DATABASE_URL` is set (production);
  SQLite file fallback for local dev/tests when it is not set
- **Interface:** same as NCET Lost & Found (LostLink) — Deep Navy `#0E2455`
  + NCET Orange `#F6872A` / Deep Orange `#F05819`, glass hero and stat cards,
  orange-gold headline (orange gradient for Bid / Join / Register buttons).
  The home stat cards show live database counts: departments, fee-verified
  registered players, auction rooms, and players sold.

## How to run (simple steps)

```bash
cd college-auction
python -m venv venv
# Windows:  venv\Scripts\activate
# Mac/Linux:
source venv/bin/activate
pip install -r requirements.txt
python app.py
```

Then open **http://127.0.0.1:5000**


## Default logins — CHANGE THESE before real use

These are default logins only. Passwords are stored hashed, never in plain text.

| Username | Password | Who |
|---|---|---|
| `admin` | `admin123` | Admin (creates rooms, watches, can stop; cannot bid) |
| `cse` | `branch123` | CSE |
| `cse-aiml` | `branch123` | CSE (AI/ML) |
| `ece` | `branch123` | ECE |
| `ise` | `branch123` | ISE |
| `cse-ds` | `branch123` | CSE (Data Science) |
| `civil` | `branch123` | Civil |
| `cse-iot` | `branch123` | CSE (IoT & Cyber Security) |
| `bca` | `branch123` | BCA |
| `mba` | `branch123` | MBA |
| `mca` | `branch123` | MCA |
| `mtech-structural` | `branch123` | M.Tech Structural |

One separate login credential per branch/department for bidding.
No shared login across branches, no individual student login for bidding.

**Logins live permanently in the database.** On first start the admin and
all 11 branch logins are seeded into the `users` table (Neon PostgreSQL in
production, SQLite locally) with securely hashed passwords — never plain
text — plus role, branch name, an active flag and timestamps. After that
first seed the database is authoritative: restarts, redeploys, schema
migrations and Delete All Players never delete, overwrite or reset a login
row, and changing `ADMIN_PASSWORD` / `BRANCH_PASSWORD` in the environment
later does **not** change or invalidate the stored logins. A login row that
is missing entirely is re-seeded automatically on the next start.

**Set the first passwords** before the first real run by setting environment
variables (used only when a login is first seeded):

```bash
ADMIN_PASSWORD="your-strong-password" BRANCH_PASSWORD="another-strong-password" \
SECRET_KEY="a-long-random-secret" python app.py
```

**Forgot a password / need to reset one login?** In the Neon console SQL
editor (or the local SQLite file), delete just that login's row, make sure
`ADMIN_PASSWORD` / `BRANCH_PASSWORD` in Render holds the new password you
want, then restart/redeploy the service — the missing login is re-seeded
from the environment on startup and every other login stays untouched.
Never share the real passwords in chat or commit them to GitHub.

## How an auction works

1. **Admin sets the fee first** (Admin Dashboard → Registration Fee): enter
   the registration fee amount in ₹, the **college UPI ID** applicants pay
   to, and any payment instructions. Do this **before registrations open**.
   The real fee amount and college UPI ID are still to be given by the
   college — they are not hard-coded. If the fee is left blank, the Register
   page shows "amount to be confirmed by admin" and registrations are saved
   as fee-pending until the admin sets the fee and verifies payment.
2. **The applicant pays the fee while registering** on the separate Register
   webpage (`/register-player`), a two-step flow: **Step 1** player details
   (name, USN, Gmail, role, photo), then **Next: Entry Fee** to **Step 2**
   (fee amount, college UPI ID, payment instructions, summary, Back button).
   When a fee amount + college UPI ID are set, Step 2 shows a **UPI QR
   scanner with the exact admin-set amount fixed in it**
   (`upi://pay?pa=<UPI>&pn=Nagarjuna Premier League&am=<exact amount>&cu=INR`),
   plus "Pay exactly ₹<amount>", a copy button for the UPI ID and an
   "Open UPI app" link — scanning opens a UPI app with the amount
   pre-filled, so the player does not type an amount and cannot pay more
   or less by mistake. The player cannot edit the amount anywhere; the
   stored amount is a snapshot of the admin-set fee. After paying, the
   applicant uploads the **payment copy** (payment screenshot, PNG/JPG/
   WEBP/GIF, max 2 MB), enters the **12-digit UTR** (exactly 12 numbers;
   other lengths/letters and duplicate UTRs are rejected) and ticks
   "I have paid ₹<amount>". Registration is rejected without payment
   copy + valid UTR + confirmation. The submission mail (amount + UTR
   copy, waiting admin approval) is sent only after payment is
   submitted. Alternatively, when Razorpay keys are configured, Step 2
   shows "Pay with Razorpay" and payment is verified automatically at
   payment time (see "Razorpay" below; currently deferred/dormant).
3. **Admin approval only:** after payment copy + UTR submission the
   status is **Paid - waiting admin approval** — the player is NOT
   verified and NOT in the Players Pool/home count yet. In **Admin →
   Registered Players** the admin can **search by USN** (or name) with
   the search bar at the top — it filters live as they type, works
   together with the fee-status filters, and `?q=<USN>` keeps the
   search on refresh. The admin sees the payment copy thumbnail
   (click for full image), amount, UTR and paid time, checks them
   (and the college UPI account), then clicks **Approve**: only then
   the player is verified, enters the Players Pool, and the attractive
   confirmation mail (amount copy + UTR, payment verified) is sent.
   **Reject** sends the not-verified/action-needed mail, keeps the
   player out of the pool, and the player may register again with the
   same USN and re-upload the correct payment copy + UTR. Payment
   copies are stored permanently on Cloudinary (`npl-payment-copies`
   folder) when configured, else local uploads; deleting a player
   removes the payment copy too. Legacy already-verified players stay
   verified. **Only fee-verified (admin-approved) players enter the
   Players Pool and the auction room pool**; the home "Registered
   Players" count is the fee-verified count.
4. **Only the admin creates a room** (More menu (≡) → Auction Rooms → Create Auction Room):
   room name, purse per branch (points), rules text. All fee-verified
   players are added to the pool in registration order, so approve waiting players first,
   then create the room.
   There is no create button anywhere else.
5. **Branches join** the room from the Auctions page with their department login.
   Department accounts can never register as players — they only bid.
   Students register as players on `/register-player` while logged out;
   a logged-in department (or admin) opening that page is redirected
   with a message and no registration is saved. In the department
   **More** menu, **Players Pool** and **Reports & History** appear only
   after that department has joined an auction room; before joining, the
   menu shows Home, Auctions, Players and My Squad. Without login, the
   **Players**, **Players Pool** and **Reports & History** options do not
   show at all, and opening those pages directly redirects to login.
   After login, the **Players** page (`/all-players`, in both More menus)
   shows a card for everyone who has registered — photo, name, USN, role
   and entry-fee status — and clicking a card opens that player's details
   (registered date, base price, sold team/amount). Player Gmail is shown
   only to the admin; departments never see Gmail or payment details. The
   **Players Pool** (`/players`) stays fee-verified players only.
6. **Admin starts the auction → rules are shown first.** Every branch must read
   and accept the rules before entering. Admin then clicks **Open Bidding**.
   Rules text is admin-editable per room; the default placeholder is
   "Rules to be added by admin" — official rules are still to be supplied.
7. **Live bidding (10-second timer):** current player, current bid, leading
   branch, purse and squad count, with **Upcoming / Sold / Unsold** lists on
   the same screen, updating every 2 seconds. When the admin opens bidding a
   **10-second countdown** starts (big timer with ring + bar, red in the last
   3 seconds, same for admin and every branch — the deadline is stored on the
   server). **Every successful bid resets the timer to 10 seconds.** When it
   reaches zero bidding closes automatically: the highest bidder gets the
   player **SOLD** at that amount, and with no bids the player is **UNSOLD**;
   the next player then comes up with a fresh timer. Bids after the deadline
   are rejected by the server. Admin can still hammer **SOLD** / mark
   **UNSOLD** before time ends, and **Stop** pauses the timer while **Resume**
   continues with the seconds left. **PLACE BID** gives press feedback, shows
   "Placing bid..." and blocks double-clicks, validates the amount (minimum
   next bid auto-filled, purse checked), and shows success/error next to the
   button with the current bid and timer updating instantly.
   The admin has no team and no bid button, and bids recorded by the system
   cannot be edited by anyone, including the admin.
8. **Team size 11–15 + re-auction of unsold players:** bidding stops a branch
   at 15. After the main auction a team-size check runs; unsold players are
   re-auctioned **only after** the main auction, **only if** a team is below
   11, and **only if the admin approves — only admin decides**. The clear
   **Approve Re-auction of Unsold Players** option is **always visible to
   the admin** (live screen, Results page, Lobby and Auction Rooms) so it is
   easy to find: orange and enabled only when eligible, otherwise disabled
   with the reason shown (auction not finished yet / no unsold players / all
   teams have 11+ players / re-auction already done). Branches see no button (only
   "only the admin decides") and branch/guest attempts are blocked by the
   server (403 / login). On approval the unsold players come up again one by
   one with the same 10-second timer and PLACE BID button; timer expiry sells
   to the highest bidder or marks unsold again, and Results update. Results
   are final only after that check.
   Mobile alignment: students register on mobile, so Register Step 1/2
   (details, photo, QR scanner, payment-copy upload, UTR, buttons), Home and
   Login are aligned for 320–430px phones with no horizontal overflow and
   44px+ tap targets; the live auction is primarily a laptop screen and its
   desktop layout is unchanged, with mobile auction kept unbroken.
9. **Results (no leaderboard):** one row per sold player — player name, player
   details (USN, role), team, branch, final amount. Unsold players are listed
   as unsold. Past rooms are under **Reports & History**.

> Note: admin start / hammer / next-player / re-auction-approval controls are
> the practical default (this was an open question). If the admin should be a
> pure spectator apart from stopping, those buttons can be moved/removed in
> `templates/live.html` + `admin_room_action` in `app.py`.

## Changing things

- **Registration fee + college UPI ID:** Admin Dashboard → Registration Fee.
  Set the ₹ amount, college UPI ID and payment instructions before
  registrations open. Blank fee shows "amount to be confirmed by admin" and
  registrations stay fee-pending. With fee + UPI ID set, Step 2 shows the
  exact-amount UPI QR scanner; applicants scan, pay that fixed amount,
  upload the payment copy and enter their 12-digit UTR. Admin approves
  or rejects each payment in Admin → Registered Players after checking
  the payment copy, UTR and money received (the QR cannot auto-confirm
  receipt). Only admin-approved players enter the pool.
- **Rules:** set at room creation, or edit later on the live screen
  (Admin controls → Edit rules text).
- **Purse:** set per room at creation (points; form default 10000, editable).
- **Base price:** Admin Dashboard → Player Base Price sets one base price
  for **every player** — updating changes all registered players at once
  (overwriting individual prices) and new registrations get the same price.
  The Players Pool page still lets the admin edit one player's base price
  for an individual exception after a global update. Sold amounts and bids
  already placed do not change.
- **Front page design:** everything is in `templates/home.html` +
  `static/css/style.css`, kept easy to restyle. The home hero is full-screen:
  the NCET campus photo fills the first screen edge to edge under a light
  navy overlay, with the NCET logo in the header and hero pill. Images are
  embedded in `static/css/hero-images.css` (same images as LostLink).

## Delete players / clean start

There are no sample players in this project — a fresh database starts with
**0 registered players**. If old/test players are still showing on your
website, they are in your local database; `git pull` does not delete your
database. Clean them from the website itself:

1. Log in as **admin** → **Admin → Registered Players**.
2. Click **Delete** in a player's row to delete that one player, or
   **Delete All Players** to delete every registered player. Deleting is a
   permanent database delete (Neon PostgreSQL on Render, SQLite locally) —
   not just hiding from the list: the player row, their bids, room entries,
   results and uploaded photo and payment copy are removed, any sold amount is refunded to
   the buying branch, and the same USN can register again fresh.
3. Rooms, admin/branch logins and fee/UPI settings are kept. Deleting is
   blocked while an auction is live — stop or finish that auction first.

## Delete older auction rooms

Log in as **admin** → **Auction Rooms** (or the **Auctions** page): every
room has a red **Delete Room** button, admin only. Confirming deletes that
room permanently from the database together with its results
(`room_players`), bids and joined branches. Players themselves stay
registered and fee-verified — sold state lives only inside the room, so
everyone in a deleted room is free to be auctioned again in a new room.
While a room's auction is running (rules step / live bidding) the button
is disabled with the reason shown — stop or finish that auction first,
then delete the older room.

Alternative full reset: stop the server (`Ctrl + C`), delete the local
database file, then restart — a fresh database is created with 0 players
and the default logins:

```powershell
del instance\college_auction.db
python app.py
```

## Project structure

```
college-auction/
  app.py                  # Flask backend + SQLite schema + all routes
  requirements.txt        # Flask + gunicorn
  render.yaml             # Render Blueprint (free web service)
  Procfile                # fallback start command for Render/Heroku-style hosts
  .python-version         # Python 3.12.7
  README.md
  templates/              # HTML pages (home, live, admin, register_player, ...)
  static/css/style.css    # LostLink-style navy / orange interface
  static/css/hero-images.css  # NCET campus photo + logo, embedded base64
  static/img/             # optimized campus/logo files (embedded copy above
                          # is what the site loads, so GitHub/Render need
                          # no manual image upload)
  static/js/auction.js    # live-screen polling (2 seconds)
  instance/               # created at runtime: college_auction.db + uploads/
  test_app.py             # smoke tests (python test_app.py)
```

## Deploy on Render (live link)

This repo is deploy-ready: `render.yaml` (Blueprint), `Procfile`,
`.python-version` (Python 3.12.7) and gunicorn in `requirements.txt`.
Production start command:

```bash
gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120
```

### Option A — Blueprint (easiest, recommended)

1. Go to **https://render.com** and sign in with **GitHub**
   (account **NITINKUMAR-H**, the repo owner).
2. Click **New + → Blueprint**.
3. Connect/select the repository **NITINKUMAR-H/NPL-Auction-Page**
   (branch `main`). Render reads `render.yaml` automatically.
4. Render asks for `ADMIN_PASSWORD` and `BRANCH_PASSWORD` — type strong
   passwords. These become the admin login password and every branch login
   password. `SECRET_KEY` is generated for you.
5. Click **Apply / Create** and wait for the deploy to finish (a few minutes).
6. Open the live link Render shows, like
   `https://nagarjuna-premier-league.onrender.com`
   (Render may add a suffix if the name is taken).

### Option B — Manual Web Service

1. **New + → Web Service** → connect **NITINKUMAR-H/NPL-Auction-Page**, branch `main`.
2. Runtime: **Python 3**. Plan: **Free**.
3. Build Command: `pip install -r requirements.txt`
4. Start Command:
   `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120`
5. Environment variables: `PYTHON_VERSION=3.12.7`, `SECRET_KEY=` a long random
   value, `ADMIN_PASSWORD=` and `BRANCH_PASSWORD=` strong passwords.
6. **Create Web Service** and wait for the deploy.

### After the first deploy

1. Open the live link → **Login** as `admin` with the `ADMIN_PASSWORD` you set
   (if you did not set one, the default is `admin` / `admin123` and branches
   use `branch123`). Logins are seeded into the database once and then stay
   as stored — changing the env vars later does not change them; use the
   reset procedure under "Default logins" above if a password must change.
2. **Admin Dashboard → Registration Fee:** set the entry fee amount, college
   UPI ID and payment instructions before registrations open.
3. Set the official auction **rules** text when creating the room.
4. Every future `git push` to `main` auto-deploys on Render.

> **Warning — free plan data resets:** Render's **free** plan has **no
> persistent disk**. With `DATABASE_URL` set (Neon PostgreSQL, below) the
> **database survives** restarts/redeploys, and with `CLOUDINARY_URL` set
> (Cloudinary, below) uploaded player **photos survive** too. Without
> `CLOUDINARY_URL` photos are saved locally and reset on restart/redeploy.
> Without `DATABASE_URL` the app uses a local SQLite file that resets on
> every restart/redeploy. The free service also sleeps when idle (first
> open after sleep takes ~a minute).

### Database (Neon PostgreSQL) — permanent data

Production data (players, fee payments, rooms, bids, results, settings)
lives in a free **Neon PostgreSQL** database, connected through one
environment variable. Local runs without it keep using SQLite.

1. Create a free account at **neon.tech** and create a project
   (for example `NPL-Auction-Data`).
2. On the "Your project is ready" screen click
   **"Just give me the connection strings"**.
3. Copy the **pooled** connection string (the host contains `-pooler`;
   it looks like `postgresql://...@...-pooler....neon.tech/...?sslmode=require`).
4. In Render → your service → **Environment**, add
   `DATABASE_URL` = that pooled connection string. Save — Render redeploys.
   **Never paste the connection string in chat or commit it to GitHub.**
5. Open the live link and log in as admin. Tables and the admin/branch
   logins are created automatically on first start; then set the
   registration fee/UPI and base price again in the Admin Dashboard
   (the old ephemeral SQLite data does not carry over).

Notes: Neon free compute sleeps when idle and wakes on the next query
(the app retries the first connection once).

### Player photos (Cloudinary) — permanent photos

Player photos uploaded at registration are stored on **Cloudinary** when it
is configured, so they survive Render restarts/redeploys. The database keeps
the Cloudinary `secure_url` (plus its `public_id`, so deleting a player also
deletes the photo). Without Cloudinary, photos save to the local uploads
folder exactly as before (local dev).

1. Create a free account at **cloudinary.com**.
2. On the Cloudinary dashboard, copy the **API Environment variable**
   (`CLOUDINARY_URL=cloudinary://<api_key>:<api_secret>@<cloud_name>`).
3. In Render → your service → **Environment**, add `CLOUDINARY_URL` with
   that value (the part after `CLOUDINARY_URL=`). Save — Render redeploys.
   **Never paste it in chat or commit it to GitHub** (it contains the API
   secret). Alternatively set `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`
   and `CLOUDINARY_API_SECRET` separately.
4. Register a test player with a photo and check the photo shows on the
   Players page; photos are stored in the `npl-players` folder and
   payment copies in the `npl-payment-copies` folder in Cloudinary.

Photos uploaded before Cloudinary was connected were local files; on Render
free those are already gone after a restart, so affected players must
re-register (or admin deletes and they register again) to get a permanent
photo.

### Player emails (Brevo) — registration payment copy, verification, removal

The site emails the Gmail the player gave at registration:

- **After payment submission:** the submission mail is sent only after
  the player submits payment copy + UTR + "I have paid" in Step 2:
  "NPL Registration Submitted — Payment Copy Waiting Admin Approval"
  with name, USN, role, amount paid, UTR and status **Paid - waiting
  admin approval** (not verified yet). No payment / fee not configured
  gets **no** such mail.
- **Whenever a player becomes verified, confirmation mail is sent:**
  admin approval of payment copy + UTR (and Razorpay callback/webhook
  if ever configured) sends the registered + amount copy +
  UTR/payment-ID + verified mail exactly once (tracked by the
  `confirmation_mail_sent` flag in the database, so re-verify and
  webhook retries never duplicate it). If Brevo fails at verification
  time the player stays verified and the flag stays unsent. The admin
  can **resend the confirmation mail anytime** from Admin → Registered
  Players: every verified player has a **Resend confirmation mail**
  button, whether the mail was already sent or shows "Mail not sent"
  (manual resend intentionally sends another copy and updates the
  mail sent time/attempts). Unverified players cannot be resent the
  verified confirmation mail.
- **Admin rejects the fee:** "NPL Payment Not Verified" mail asking the
  player to contact the admin/college with the UTR (and not pay again
  until the admin confirms).
- **Admin deletes a player** (single delete or Delete All Players):
  "Removed from Nagarjuna Premier League" mail saying the registration
  was deleted from the database, and to contact the admin/college if it
  was a mistake.

Render blocks outbound SMTP, so sending uses the **Brevo HTTPS API**.
The code is ready; live sending starts only after these are set — until
then registration/deletion still succeed, email is skipped, and the site
says email is not configured (it never claims an email was sent when it
was not):

1. Create a free account at **brevo.com**.
2. In Brevo, add and **verify a sender email** (Senders & IP / Senders —
   use an email you control; a college domain sender is better if the
   college allows it).
3. Create an **API key** in Brevo (Settings → SMTP & API → API Keys).
4. In Render → your service → **Environment**, add:
   `BREVO_API_KEY=` your Brevo API key, and `MAIL_FROM=` the verified
   sender email. Save (Render redeploys).
5. Register a test player with your own Gmail and check the inbox
   (also check spam/promotions the first time).

Local development can instead use SMTP env vars (`SMTP_HOST`, `SMTP_PORT`,
`SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM`); on Render always use Brevo.

### Razorpay — automatic payment verification at payment time

When `RAZORPAY_KEY_ID` + `RAZORPAY_KEY_SECRET` are set in Render,
Step 2 also shows **"Pay ₹<admin amount> with Razorpay"** (UPI / card /
netbanking). The exact admin-set amount is locked in a server-created
Razorpay order (amount in paise), so the player cannot change it. Flow:

1. Player submits details → a **pending** registration is created (never
   verified before payment success) and a Razorpay order is created.
2. Razorpay Checkout opens; on success the site verifies the checkout
   signature server-side (HMAC-SHA256 of `order_id|payment_id`) and only
   then auto-marks the player **fee verified**, enters them in the
   Players Pool, and emails the registration + payment-verified copy
   (amount + Razorpay payment ID). No UTR entry, no admin waiting.
3. Backup: `POST /razorpay/webhook` verifies the webhook signature and
   auto-verifies on `payment.captured` / `order.paid`. It is idempotent —
   callback + webhook together still verify and email only once.
4. Payment failed / checkout closed: registration stays pending; the
   player registers again with the **same USN** to retry payment (a fresh
   order is created). Verified players cannot register again.
5. If Razorpay is **not** configured (current state — deferred by the
   user), the UPI QR scanner + payment copy upload + 12-digit UTR flow
   applies, and only admin approval verifies the player. If Razorpay
   is ever configured it auto-verifies at payment time instead.

Setup:

1. Create a Razorpay account (razorpay.com). **Test mode works without
   KYC**; live payments need account activation / KYC with college/bank
   details — only the account owner can complete that.
2. Dashboard → Settings → API Keys: generate **test keys**
   (`rzp_test_...`) first. The site clearly labels test mode and no real
   money is charged.
3. Dashboard → Settings → Webhooks: add webhook URL
   `https://nagarjuna-premier-league.onrender.com/razorpay/webhook`,
   select events **`payment.captured`** and **`order.paid`**, set a
   webhook secret.
4. In Render → service → **Environment**, add `RAZORPAY_KEY_ID`,
   `RAZORPAY_KEY_SECRET` and `RAZORPAY_WEBHOOK_SECRET` (never commit
   them to GitHub or send them in chat). Save (Render redeploys).
5. Set the fee in Admin Dashboard, register a test player, pay with
   Razorpay test UPI/card, and confirm the player is auto-verified, in
   the Players Pool, and gets the payment-verified mail. Then replace
   test keys with live keys (`rzp_live_...`) after KYC.

## Test day checklist for 10-15 people

For the practice auction with 10-15 people (admin + branch teams):

**Before the test (admin):**

1. **Wake the site 2 minutes before:** Render's free plan sleeps when
   idle, so open https://nagarjuna-premier-league.onrender.com about
   **2 minutes before** everyone joins and wait for the home page to
   load fully. First load after sleep is slow; after that it is fast.
2. **Fee + UPI set:** Admin Dashboard → Registration Fee — confirm the
   entry fee amount, college UPI ID and instructions are set (for a
   practice test, a small test amount like ₹1 is fine; set the real
   fee before real registrations).
3. **Players ready:** test players registered with payment copy + UTR,
   approved by admin (Admin → Registered Players → Approve), so they
   are in the Players Pool. Only approved players enter a room.
4. **Base price + purse:** Admin Dashboard → Player Base Price, and the
   purse when creating the room.
5. **Backup:** note the current Registered Players list / results
   (screenshot or export from the Neon database) before the test, so
   test data can be cleaned after (Admin → Delete All Players removes
   players from the database; logins and fee settings stay).

**Branch logins (one per department, share only with that team):**
`cse`, `cse-aiml`, `ece`, `ise`, `cse-ds`, `civil`, `cse-iot`, `bca`,
`mba`, `mca`, `mtech-structural` — each with the branch password set
on Render. Admin login is separate; admin watches/runs, cannot bid.

**Run the test:**

6. Admin creates the room (Auction Rooms → Create Room), branches open
   Auctions → room → Join. Admin clicks **Start Auction** (rules show
   first; every branch accepts), then **Open Bidding**.
7. **10-second timer:** countdown starts for each player, every bid
   resets it to 10s, at zero the highest bidder wins (no bid = unsold)
   and the next player comes up automatically. Admin **Stop** pauses
   the timer, **Resume** continues it; Hammer SOLD / Mark UNSOLD work
   any time before zero.
8. Everyone keep the Live Auction page open — it updates every
   2 seconds, no refresh needed. Bids show success/error next to the
   PLACE BID button instantly.
9. After the last player, check Results (team, branch, amount per
   player) and team sizes (min 11, max 15; re-auction of unsold only
   if a team is short and admin approves).
10. **Clean up after the test:** delete test players/rooms data as
    needed before the real auction, and set the real fee/UPI/rules.

## Still open (not invented in code)

- Registration fee amount and college UPI ID (admin enters both in
  Admin Dashboard → Registration Fee; not hard-coded)
- Razorpay live account/KYC and keys (code is ready; test keys first,
  live keys after activation — see "Razorpay" above)
- Official auction rules text
- Final front-page design
- NCET photo/logo reuse permission
- Purse value for the real event (admin sets it per room)
