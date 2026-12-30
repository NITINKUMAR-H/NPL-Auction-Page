"""Smoke tests: python test_app.py  (uses a throwaway temp database)"""
import io
import os
import re
import tempfile

_tmp = tempfile.mkdtemp(prefix="college-auction-test-")
os.environ.pop("DATABASE_URL", None)  # tests always use throwaway SQLite
for _k in ("CLOUDINARY_URL", "CLOUDINARY_CLOUD_NAME", "CLOUDINARY_API_KEY",
           "CLOUDINARY_API_SECRET"):
    os.environ.pop(_k, None)  # tests use local photos unless mocked
os.environ["DATABASE_PATH"] = os.path.join(_tmp, "test.db")
os.environ["INSTANCE_DIR"] = _tmp

import app as auction  # noqa: E402

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
       b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
       b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82")
passed = []


def check(name, cond):
    assert cond, f"FAIL: {name}"
    passed.append(name)
    print(f"PASS: {name}")


def csrf(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def post(client, path, data=None, **kw):
    data = dict(data or {})
    data["csrf_token"] = csrf(client)
    # UTR registrations must upload a payment copy: attach a sample one
    # unless the test explicitly passes payment_copy ("" = missing).
    if (path == "/register-player" and data.get("fee_txn_ref")
            and "payment_copy" not in data):
        data["payment_copy"] = (io.BytesIO(PNG), "payment-copy.png")
        kw.setdefault("content_type", "multipart/form-data")
    return client.post(path, data=data, follow_redirects=True, **kw)


def login(client, username, password):
    return post(client, "/login", {"username": username, "password": password})


c = auction.app.test_client()

r = c.get("/")
check("home 200 + headline + live stats", r.status_code == 200
      and b"Nagarjuna" in r.data and b"Premier League" in r.data
      and b"Innovate. Ignite. Inspire." not in r.data
      and b"<b>11</b><span>DEPARTMENTS</span>" in r.data
      and b"<b>0</b><span>REGISTERED PLAYERS</span>" in r.data
      and b"<b>0</b><span>AUCTION ROOMS</span>" in r.data
      and b"<b>0</b><span>PLAYERS SOLD</span>" in r.data
      and b"15000+" not in r.data)
r = c.get("/login")
check("login page redesigned + no motto", r.status_code == 200
      and b"Nagarjuna" in r.data and b"Premier League" in r.data
      and b"Welcome back" in r.data and b"passwordToggle" in r.data
      and b"Innovate. Ignite. Inspire." not in r.data)
check("login clean: no examples, eye show/hide design", b"Examples:" not in r.data
      and b"e.g. cse" not in r.data and b"Enter username" in r.data
      and b"Enter password" in r.data and b'aria-label="Show password"' in r.data
      and b"icon-eye" in r.data and b"icon-eye-off" in r.data)
check("header brand fixed to left, nav right (full-width header)",
      b"header.site .wrap{max-width:none;width:100%;margin:0" in
      c.get("/static/css/style.css").data
      and b"justify-content:flex-start" in c.get("/static/css/style.css").data)
_css = c.get("/static/css/style.css").data
check("header college name font: Poppins, clean white + orange gradient accent",
      b"family=Poppins:wght@400;500;600;700&display=swap" in _css
      and b'.brand{font-family:"Poppins",system-ui' in _css
      and b"font-weight:600" in _css and b"text-shadow:none" in _css
      and b".brand .brand-accent{" in _css
      and b"linear-gradient(90deg,#f6872a,#f5c518)" in _css
      and b".brand small{" in _css
      and b"color:rgba(255,255,255,.78)" in _css)
check("hamburger color: navy-glass bg + white lines, orange hover/expanded "
      "(specificity beats white .btn, no white square)",
      b"header.site nav.main .hamburger-btn{" in _css
      and b"background:rgba(255,255,255,.08)" in _css
      and b"border:1px solid rgba(255,255,255,.35)" in _css
      and b".hamburger-icon span{display:block;width:24px;height:3px;"
          b"border-radius:2px;background:#fff}" in _css
      and b'header.site nav.main .hamburger-btn[aria-expanded="true"]' in _css
      and b"linear-gradient(135deg,#f6872a,#f05819)" in _css
      and b".more-dropdown{position:absolute;right:0;" in _css
      and b"@media(max-width:480px){.more-dropdown{right:0;left:auto;" in _css)
_guest_home = c.get("/").data
_guest_nav = _guest_home.split(b'<nav class="main">')[1].split(b"</nav>")[0]
check("guest home header: no Players/Pool/Reports, Register + Login visible",
      b'href="/all-players"' not in _guest_home
      and b'href="/players"' not in _guest_home
      and b'href="/reports"' not in _guest_home
      and b">Players</a>" not in _guest_nav
      and b"Players Pool" not in _guest_home
      and b"Reports &amp; History" not in _guest_home
      and b"Register as Player" in _guest_nav and b"Login" in _guest_nav
      and b'id="more-btn"' not in _guest_nav)
_guest_auctions = c.get("/auctions").data
_guest_auctions_nav = _guest_auctions.split(b'<nav class="main">')[1].split(b"</nav>")[0]
check("guest other pages: no Players/Pool/Reports options without login",
      b'href="/all-players"' not in _guest_auctions
      and b'href="/players"' not in _guest_auctions
      and b'href="/reports"' not in _guest_auctions
      and b">Players</a>" not in _guest_auctions_nav
      and b"Players Pool" not in _guest_auctions
      and b"Reports &amp; History" not in _guest_auctions)
for _path in ("/all-players", "/players", "/reports"):
    r = c.get(_path)
    check(f"guest direct {_path} redirects to login, no data shown",
          r.status_code == 302 and "/login" in r.headers.get("Location", ""))
r = c.get("/all-players", follow_redirects=True)
check("guest players redirect shows login message",
      b"Please log in first." in r.data and b"No players registered yet" not in r.data)
check("auctions page 200 for guest", c.get("/auctions").status_code == 200)

# Separate register webpage, with a real photo upload
r = c.get("/register-player")
check("register page shows fee amount to be confirmed",
      b"amount to be confirmed" in r.data)
check("no UPI QR scanner when fee/UPI not set",
      b"upi-qr" not in r.data and b"upi://pay" not in r.data
      and b"Scan with any UPI app" not in r.data)
check("register unique design: campus banner, player card, steps, photo upload",
      b"register-banner" in r.data and b"player-card" in r.data
      and b"register-steps" in r.data and b"Join the Auction" in r.data
      and b"Enter full name" in r.data and b"Enter USN" in r.data
      and b"Enter Gmail" in r.data and b"upload-box" in r.data
      and b"photoPreview" in r.data
      and b"e.g. 1NC24CS146" not in r.data and b"you@gmail.com" not in r.data
      and b"Pay the Entry Fee" in r.data and b"Entry fee payment is required" in r.data
      and b"Mandatory" in r.data)
check("register two-step: details panel first, fee panel second, Next/Back",
      r.data.index(b'data-step-panel="1"') < r.data.index(b'data-step-panel="2"')
      and b"Step 1 of 2" in r.data and b"Next: Entry Fee" in r.data
      and b'id="backToDetails"' in r.data and b"Registering as" in r.data
      and b'data-step-indicator="1"' in r.data
      and b'data-step-indicator="2"' in r.data
      and b"Two simple steps" in r.data)
_upload_css = c.get("/static/css/style.css").data
check("register photo upload: original choose photo banner + states",
      b'id="photoUploadBox"' in r.data and b'class="upload-box"' in r.data
      and b'class="upload-icon"' in r.data
      and b"Choose photo" in r.data
      and b"PNG / JPG / WEBP / GIF, max 2 MB" in r.data
      and b'id="photoBrowse"' in r.data and b'id="photoBrowseText">Browse<' in r.data
      and b'id="photoPreview"' in r.data and b'id="photoRemove"' in r.data
      and b'id="photoError"' in r.data
      and b'name="photo"' in r.data
      and b'accept="image/png,image/jpeg,image/webp,image/gif"' in r.data
      and b"formatFileSize" in r.data and b"is-dragover" in r.data
      and b"DataTransfer" in r.data
      and b"NPL Player Card" not in r.data and b"Player Photo" not in r.data
      and b"Add your player photo" not in r.data
      and b"Upload your photo" not in r.data and b"Select Photo" not in r.data
      and b"player-photo-frame" not in r.data
      and b".upload-box{position:relative;display:flex;align-items:center;gap:14px" in _upload_css
      and b"border:2px dashed rgba(246,135,42,.75)" in _upload_css
      and b"background:#fff7ed" in _upload_css
      and b".upload-icon{" in _upload_css
      and b".upload-preview{flex:none;width:52px;height:52px;object-fit:cover" in _upload_css
      and b".upload-box.is-selected" in _upload_css
      and b".upload-box.is-error" in _upload_css
      and b".upload-btn{min-height:44px" in _upload_css
      and b"background:var(--navy)" in _upload_css
      and b".player-photo-frame" not in _upload_css
      and b".player-photo-strip" not in _upload_css
      and b"@media(max-width:520px)" in _upload_css
      and b".upload-box{flex-wrap:wrap}" in _upload_css)
for i, (name, usn) in enumerate([("Test One", "1NC24CS001"), ("Test Two", "1NC24CS002"),
                                 ("Test Three", "1NC24CS003")], start=1):
    data = {"name": name, "usn": usn, "gmail": f"test{i}@gmail.com", "role": "Batsman",
            "csrf_token": csrf(c, "/register-player"),
            "photo": (io.BytesIO(PNG), f"p{i}.png")}
    r = c.post("/register-player", data=data, content_type="multipart/form-data",
               follow_redirects=True)
    check(f"register player {i} with photo, fee pending (fee unset)",
          b"Registration saved" in r.data and b"fee status is pending" in r.data)
r = post(c, "/register-player", {"name": "Dup", "usn": "1NC24CS001",
                                 "gmail": "dup@gmail.com", "role": "Bowler"})
check("duplicate USN rejected", b"already registered" in r.data)
check("step-1 check-usn: existing, new and invalid USN",
      c.get("/register-player/check-usn?usn=1NC24CS001").get_json()
      == {"valid": True, "exists": True}
      and c.get("/register-player/check-usn?usn=1NC24CS999").get_json()
      == {"valid": True, "exists": False}
      and c.get("/register-player/check-usn?usn=x!").get_json()
      == {"valid": False, "exists": False})
r = c.get("/")
check("home count is fee-verified players only (3 pending = 0)",
      b"<b>0</b><span>REGISTERED PLAYERS</span>" in r.data)
r = c.get("/players", follow_redirects=True)
check("guest cannot see pending players or pool without login",
      b"Please log in first." in r.data and b"Test One" not in r.data)

# Admin login, sees registered players, verifies fee payments + fee setting
r = login(c, "admin", "admin123")
check("admin login", b"Admin Dashboard" in r.data)
r = c.get("/admin/registered-players")
check("admin sees registered players + total + photo",
      b"<b>3</b><span>Total registered</span>" in r.data and b"Test One" in r.data and b"/uploads/" in r.data
      and b"Pending" in r.data)
for pid in (1, 2, 3):
    r = post(c, f"/admin/players/{pid}/fee/verify")
check("admin verifies fee payments", b"Payment approved and verified" in r.data
      and b"Entry Fee Payments" in r.data and b"Verified" in r.data)
r = c.get("/")
check("home count rises after fee verification",
      b"<b>3</b><span>REGISTERED PLAYERS</span>" in r.data)
r = post(c, "/admin/settings/fee", {"fee_amount": "", "fee_upi_id": "",
                                    "fee_instructions": ""})
check("fee setting saved (blank = to be confirmed)", b"amount to be confirmed" in r.data)
r = post(c, "/admin/players/1/base-price", {"base_price": "500"})
check("admin edits base price in pool", b"Base price updated" in r.data)

# Admin Dashboard keeps only counts / Registered Players / base price / fee;
# Create Auction Room + Rooms list moved to the Auction Rooms page.
r = c.get("/admin")
check("admin dashboard only counts, registered players, base price, fee",
      b"Registered players" in r.data and b"fee-verified" in r.data
      and b"View Registered Players" in r.data
      and b"Player Base Price" in r.data and b"Registration Fee" in r.data
      and b"Create Auction Room" not in r.data
      and b'action="/admin/rooms"' not in r.data
      and b">Create Room</button>" not in r.data
      and b"<h2>Rooms</h2>" not in r.data and b"No rooms yet." not in r.data)
r = c.get("/admin/manage-rooms")
check("auction rooms page has create form + rooms list (admin)",
      b"Auction Rooms" in r.data and b"Create Auction Room" in r.data
      and b'action="/admin/rooms"' in r.data
      and b">Create Room</button>" in r.data
      and b"<h2>Rooms</h2>" in r.data and b"No rooms yet." in r.data
      and b'href="/admin/manage-rooms"' in r.data and b">Auction Rooms</a>" in r.data)
_admin_css = c.get("/static/css/style.css").data
r = c.get("/admin")
check("admin dashboard base price + fee side by side grid",
      b'class="admin-two-col"' in r.data
      and r.data.index(b'class="admin-two-col"') < r.data.index(b"Player Base Price")
          < r.data.index(b"Registration Fee")
      and b".admin-two-col{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))" in _admin_css
      and b"@media(max-width:860px){.admin-two-col,.admin-rooms-layout{grid-template-columns:1fr}}" in _admin_css)
r = c.get("/admin/manage-rooms")
check("auction rooms create form + rooms list side by side grid",
      b'class="admin-two-col admin-rooms-layout"' in r.data
      and b'class="card admin-rooms-list"' in r.data
      and r.data.index(b"Create Auction Room") < r.data.index(b"<h2>Rooms</h2>")
      and b".admin-rooms-layout{grid-template-columns:minmax(0,.92fr) minmax(0,1.08fr)" in _admin_css)

# Only admin can create a room: form is admin-only, guests are blocked
g = auction.app.test_client()
_guest_pages = b"".join(g.get(p).data for p in
                        ("/", "/auctions", "/players", "/all-players",
                         "/register-player", "/reports"))
check("guest pages have no create-room UI",
      b"Create Auction Room" not in _guest_pages
      and b">Create Room</button>" not in _guest_pages
      and b'action="/admin/rooms"' not in _guest_pages
      and b'href="/admin/rooms"' not in _guest_pages
      and b'href="/admin/manage-rooms"' not in _guest_pages
      and b">Auction Rooms</a>" not in _guest_pages)
r = g.get("/admin/manage-rooms", follow_redirects=True)
check("guest cannot open auction rooms page (login required)",
      b"Please log in first" in r.data and b"Create Auction Room" not in r.data)
r = post(g, "/admin/rooms", {"name": "Guest Forbidden Room", "purse": "10000",
                             "rules_text": "Guest rules"})
check("guest cannot create room (login required, no room created)",
      b"Please log in first" in r.data and b"Welcome back" in r.data
      and b"Guest Forbidden Room" not in g.get("/auctions").data
      and b"<b>0</b><span>AUCTION ROOMS</span>" in g.get("/").data)

# Admin creates room (only admin can)
r = post(c, "/admin/rooms", {"name": "Test Auction", "purse": "10000",
                             "rules_text": "Test rules: highest bid wins."})
check("admin creates room -> lobby", b"Test Auction" in r.data and b"Lobby" in r.data)
room_id = 1

# Branch login: cannot create room, joins lobby
b = auction.app.test_client()
r = login(b, "cse", "branch123")
check("branch cse login (one login per dept)", r.status_code == 200)
_nav = b.get("/").data.split(b'<nav class="main">')[1].split(b"</nav>")[0]
_dropdown = _nav.split(b'id="more-dropdown"')[1].split(b"</div>")[0]
check("branch More before joining: Players yes, no Pool/Reports/Register, Logout only in More",
      b'class="btn btn-small more-btn hamburger-btn"' in _nav
      and b'aria-label="More options"' in _nav and b'title="More options"' in _nav
      and b'class="hamburger-icon"' in _nav
      and b"More <span" not in _nav and b"more-caret" not in _nav
      and all(x in _dropdown for x in [b"Home", b"Auctions", b"My Squad"])
      and b'href="/all-players"' in _dropdown and b">Players</a>" in _dropdown
      and b"Players Pool" not in _dropdown
      and b"Reports &amp; History" not in _dropdown
      and b"Register as Player" not in _nav
      and b"Logout" not in _nav.split(b'id="more-dropdown"')[0]
      and b'class="more-logout-form" method="post" action="/logout"' in _dropdown
      and b'class="more-logout-btn"' in _dropdown
      and _dropdown.index(b"My Squad") < _dropdown.index(b"Logout")
      and _nav.index(b'class="user-pill"') < _nav.index(b'id="more-btn"')
          < _nav.index(b"Logout"))
_branch_pages = b"".join(b.get(p).data for p in
                         ("/", "/auctions", "/players", "/all-players",
                          "/my-squad", f"/rooms/{room_id}/lobby"))
check("department pages + More menu have no create-room UI",
      b"Create Auction Room" not in _branch_pages
      and b">Create Room</button>" not in _branch_pages
      and b'action="/admin/rooms"' not in _branch_pages
      and b'href="/admin/rooms"' not in _branch_pages
      and b'href="/admin/manage-rooms"' not in _branch_pages
      and b">Auction Rooms</a>" not in _branch_pages
      and b"Admin Dashboard" not in _branch_pages)
r = b.get("/admin", follow_redirects=False)
check("department cannot open admin dashboard (403)", r.status_code == 403)
r = b.get("/admin/manage-rooms", follow_redirects=False)
check("department cannot open auction rooms page (403)", r.status_code == 403)
r = post(b, "/admin/rooms", {"name": "Branch Forbidden Room", "purse": "100",
                             "rules_text": "Branch rules"})
check("non-admin cannot create room (403, no room created)",
      r.status_code == 403
      and b"Branch Forbidden Room" not in b.get("/auctions").data
      and b"<b>1</b><span>AUCTION ROOMS</span>" in b.get("/").data)
r = post(b, f"/rooms/{room_id}/join")
check("cse joins lobby", b"CSE joined" in r.data)
e = auction.app.test_client()
login(e, "ece", "branch123")
post(e, f"/rooms/{room_id}/join")

# Admin starts -> rules first; branch is sent to rules before live
r = post(c, f"/admin/rooms/{room_id}/start")
check("admin starts, rules step", b"Rules are shown first" in r.data)
r = b.get(f"/rooms/{room_id}/live")
check("branch redirected to rules before bidding", r.status_code == 302
      and "/rules" in r.headers["Location"])
r = b.get(f"/rooms/{room_id}/rules")
check("rules page shows room rules", b"Test rules: highest bid wins." in r.data)
post(b, f"/rooms/{room_id}/rules")
post(e, f"/rooms/{room_id}/rules")

# Bidding not open until admin opens it; admin cannot bid
r = post(b, f"/rooms/{room_id}/bid", {"amount": "500"})
check("bid blocked before bidding opens", b"not open" in r.data)
post(c, f"/admin/rooms/{room_id}/open-bidding")
r = post(c, f"/rooms/{room_id}/bid", {"amount": "600"})
check("admin cannot bid (403)", r.status_code == 403)
r = c.get(f"/rooms/{room_id}/live")
check("admin live screen has no Bid button", b">Bid</button>" not in r.data
      and b"Admin controls" in r.data)
_nav = r.data.split(b'<nav class="main">')[1].split(b"</nav>")[0]
_dropdown = _nav.split(b'id="more-dropdown"')[1].split(b"</div>")[0]
check("admin header: Admin pill + hamburger only, Logout at bottom of More, no Register",
      b'id="more-btn"' in _nav and b"hamburger-btn" in _nav
      and b'aria-label="More options"' in _nav and b'class="hamburger-icon"' in _nav
      and b"More <span" not in _nav and b"more-caret" not in _nav
      and b'class="user-pill">Admin</span>' in _nav
      and b"Logout" not in _nav.split(b'id="more-dropdown"')[0]
      and b'class="more-logout-form" method="post" action="/logout"' in _dropdown
      and b'class="more-logout-btn"' in _dropdown
      and _dropdown.index(b"Registered Players") < _dropdown.index(b"Logout")
      and all(x in _dropdown for x in
              [b"Home", b"Auctions", b"Players Pool", b"Reports &amp; History",
               b"Admin Dashboard", b"Auction Rooms", b"Registered Players"])
      and b'href="/admin/manage-rooms"' in _dropdown
      and b'href="/all-players"' in _dropdown and b">Players</a>" in _dropdown
      and b"Register as Player" not in _nav
      and _nav.index(b"Admin Dashboard") > _nav.index(b'id="more-dropdown"')
      and _nav.index(b'class="user-pill">Admin</span>') < _nav.index(b'id="more-btn"')
          < _nav.index(b"Logout"))
r = b.get("/")
_nav = r.data.split(b'<nav class="main">')[1].split(b"</nav>")[0]
_dropdown = _nav.split(b'id="more-dropdown"')[1].split(b"</div>")[0]
check("department header: pill + hamburger only, Logout in More, Pool/Reports now in More",
      b'id="more-btn"' in _nav and b"hamburger-btn" in _nav
      and b'aria-label="More options"' in _nav
      and b"More <span" not in _nav and b"more-caret" not in _nav
      and b"user-pill" in _nav
      and b"Logout" not in _nav.split(b'id="more-dropdown"')[0]
      and b'class="more-logout-form" method="post" action="/logout"' in _dropdown
      and _dropdown.index(b"My Squad") < _dropdown.index(b"Logout")
      and all(x in _dropdown for x in
              [b"Home", b"Auctions", b"Players Pool", b"Reports &amp; History",
               b"My Squad"])
      and b"Register as Player" not in _nav
      and _nav.index(b"My Squad") > _nav.index(b'id="more-dropdown"')
      and _nav.index(b'class="user-pill"') < _nav.index(b'id="more-btn"')
          < _nav.index(b"Logout"))
# Departments can never register as players — bidding only
r = b.get("/register-player", follow_redirects=True)
check("branch GET register blocked with bidding-only message",
      b"Department accounts cannot register as players" in r.data
      and b"Departments can only bid" in r.data
      and b"Join the Auction" not in r.data)
r = post(b, "/register-player",
         {"name": "Dept Fake", "usn": "1NC24CS099", "gmail": "deptfake@gmail.com",
          "role": "Batsman"})
check("branch POST register blocked, no player created",
      b"Department accounts cannot register as players" in r.data
      and b"Dept Fake" not in c.get("/admin/registered-players").data
      and b"<b>3</b><span>Total registered</span>" in c.get("/admin/registered-players").data)
r = b.get("/")
check("branch home has bidding CTA, no register CTA",
      b"Go to Auctions to Bid" in r.data and b"Register for Auction" not in r.data
      and b"Register as Player" not in r.data)
r = c.get("/register-player", follow_redirects=True)
check("admin GET register blocked (watches only)",
      b"Admin accounts cannot register as players" in r.data
      and b"Join the Auction" not in r.data)
r = b.get(f"/rooms/{room_id}/live")
check("live auction room design: stage, live badge, no quick bid, tabs, teams",
      b"auction-stage" in r.data and b"live-badge" in r.data
      and b"Now on the block" in r.data and b"Quick bid" not in r.data
      and b"quick-bid" not in r.data and b"PLACE BID" in r.data
      and b"Bid History" in r.data and b"teams-strip" in r.data
      and b"Upcoming" in r.data and b"Sold" in r.data and b"Unsold" in r.data)

# Bid validation + live lists
r = post(b, f"/rooms/{room_id}/bid", {"amount": "100"})
check("bid below base price rejected", b"base price" in r.data)
r = post(b, f"/rooms/{room_id}/bid", {"amount": "500"})
check("cse bids base price", b"Bid placed: 500" in r.data)
r = post(b, f"/rooms/{room_id}/bid", {"amount": "600"})
check("leading branch cannot outbid itself", b"already leading" in r.data)
r = post(e, f"/rooms/{room_id}/bid", {"amount": "500"})
check("equal bid rejected (must be higher)", b"more than the current bid" in r.data)
r = post(e, f"/rooms/{room_id}/bid", {"amount": "99999"})
check("bid over purse rejected", b"remaining purse" in r.data)
r = post(e, f"/rooms/{room_id}/bid", {"amount": "700"})
check("ece outbids", b"Bid placed: 700" in r.data)

state = b.get(f"/api/rooms/{room_id}/state").get_json()
check("api state: current/upcoming/sold/unsold + leading",
      state["current"]["name"] == "Test One" and len(state["upcoming"]) == 2
      and state["sold"] == [] and state["unsold"] == []
      and state["leading_branch"] == "ECE" and state["current_bid"] == 700)

# Re-auction option ALWAYS visible to admin (disabled + reason before finish)
for _path, _label in [(f"/rooms/{room_id}/live", "live"),
                      (f"/rooms/{room_id}/results", "results"),
                      (f"/rooms/{room_id}/lobby", "lobby"),
                      ("/admin/manage-rooms", "auction rooms")]:
    r = c.get(_path)
    check(f"admin sees re-auction option disabled+reason on {_label} before finish",
          b"Re-auction of Unsold Players" in r.data
          and b"Approve Re-auction of Unsold Players" in r.data
          and b"Auction not finished yet" in r.data
          and b"reauction-approve-btn\" type=\"submit\"" in r.data
          and b"disabled" in r.data)
r = b.get(f"/rooms/{room_id}/live")
check("branch live before finish: no re-auction button",
      b"Approve Re-auction" not in r.data)
r = b.get(f"/rooms/{room_id}/lobby")
check("branch lobby: no re-auction button",
      b"Approve Re-auction" not in r.data)

# Re-auction gate: cannot approve before main auction finishes
r = post(c, f"/admin/rooms/{room_id}/approve-reauction")
check("re-auction blocked before main auction ends", b"only be approved after" in r.data)

# Sold, then unsold x2 -> finished, team-size check, approved re-auction
r = post(c, f"/admin/rooms/{room_id}/sold")
check("admin hammers SOLD, next player up", b"Player SOLD" in r.data and b"Test Two" in r.data)
state = b.get(f"/api/rooms/{room_id}/state").get_json()
check("sold list shows team + amount", state["sold"][0]["branch"] == "ECE"
      and state["sold"][0]["amount"] == 700)
post(c, f"/admin/rooms/{room_id}/unsold")
r = post(c, f"/admin/rooms/{room_id}/unsold")
check("main auction finished + team-size check shown",
      b"Team-size check" in r.data and b"Approve Re-auction" in r.data)
r = c.get(f"/rooms/{room_id}/results")
check("results not final before re-auction check", b"Not final yet" in r.data
      and b"Test One" in r.data and b"700 pts" in r.data and b"Unsold" in r.data)
check("admin sees clear Approve Re-auction button on results page",
      b"Approve Re-auction of Unsold Players" in r.data
      and b"Only you (admin) decide" in r.data
      and b"is-eligible" in r.data
      and b'reauction-approve-btn" type="submit"\n            disabled' not in r.data)
r = b.get(f"/rooms/{room_id}/results")
check("branch results: no re-auction button, only admin decides",
      b"Approve Re-auction" not in r.data
      and b"only the admin decides" in r.data
      and b"Branches cannot start" in r.data)
r = b.get(f"/rooms/{room_id}/live")
check("branch live finished: no approve button, only admin decides",
      b"Approve Re-auction" not in r.data
      and b"only the admin decides" in r.data)
r = post(b, f"/admin/rooms/{room_id}/approve-reauction")
check("branch cannot approve re-auction (403, only admin decides)",
      r.status_code == 403)
_guest_re = auction.app.test_client()
r = post(_guest_re, f"/admin/rooms/{room_id}/approve-reauction")
check("guest cannot approve re-auction (login required)",
      b"Welcome back" in r.data or b"Please log in" in r.data)
state = b.get(f"/api/rooms/{room_id}/state").get_json()
check("blocked re-auction attempts changed nothing",
      state["status"] == "finished" and state["phase"] == "main")
r = post(c, f"/admin/rooms/{room_id}/approve-reauction")
check("admin approves re-auction of unsold", b"Re-auction of unsold players approved" in r.data)
state = b.get(f"/api/rooms/{room_id}/state").get_json()
check("re-auction: unsold player back with fresh 10s timer",
      state["phase"] == "reauction" and state["status"] == "live"
      and state["current"]["name"] == "Test Two"
      and state["timer"]["running"]
      and 9 < state["timer"]["remaining_seconds"] <= 10)
r = post(b, f"/rooms/{room_id}/bid", {"amount": "100"})
check("branch bids in re-auction", b"Bid placed: 100" in r.data)
state = b.get(f"/api/rooms/{room_id}/state").get_json()
check("re-auction bid resets timer to 10s",
      state["timer"]["running"]
      and 9 < state["timer"]["remaining_seconds"] <= 10)
# Timer expiry in re-auction: highest bidder SOLD, next unsold expires UNSOLD
import sqlite3 as _sq_re
import time as _time_re
_db_re = _sq_re.connect(os.environ["DATABASE_PATH"])
_db_re.execute("UPDATE rooms SET bidding_deadline=? WHERE id=?",
               (_time_re.time() - 1, room_id))
_db_re.commit(); _db_re.close()
state = b.get(f"/api/rooms/{room_id}/state").get_json()
check("re-auction timer expiry SOLD to highest bidder, next player up",
      any(p["name"] == "Test Two" and p["branch"] == "CSE"
          and p["amount"] == 100 for p in state["sold"])
      and state["current"] is not None
      and state["timer"]["running"])
_db_re = _sq_re.connect(os.environ["DATABASE_PATH"])
_db_re.execute("UPDATE rooms SET bidding_deadline=? WHERE id=?",
               (_time_re.time() - 1, room_id))
_db_re.commit(); _db_re.close()
state = b.get(f"/api/rooms/{room_id}/state").get_json()
check("re-auction last player expiry UNSOLD, auction finished",
      state["status"] == "finished" and state["current"] is None
      and len(state["unsold"]) == 1)
r = c.get(f"/rooms/{room_id}/results")
check("final results: sold rows + unsold listed, no leaderboard",
      b"Final results" in r.data and b"Test Two" in r.data and b"CSE" in r.data
      and b"leaderboard" not in r.data.lower())
check("admin results after re-auction: option visible, disabled, already done",
      b"Approve Re-auction of Unsold Players" in r.data
      and b"Re-auction already done" in r.data and b"is-disabled" in r.data)
r = c.get("/")
check("home room and sold counts match database",
      b"<b>1</b><span>AUCTION ROOMS</span>" in r.data
      and b"<b>2</b><span>PLAYERS SOLD</span>" in r.data)
r = b.get("/my-squad")
check("my squad shows bought player + purse", b"Test Two" in r.data and b"9900" in r.data)
r = c.get("/reports")
check("reports & history lists room", b"Test Auction" in r.data)

# Applicant pays the fee while registering (fee + college UPI set by admin)
r = post(c, "/admin/settings/fee",
         {"fee_amount": "200", "fee_upi_id": "testcollege@okbank",
          "fee_instructions": "Write your USN in the UPI payment note"})
check("admin sets fee amount + college UPI ID",
      b"Registration fee and UPI payment settings saved" in r.data)
guest = auction.app.test_client()
r = guest.get("/register-player")
check("guest register page shows fee, UPI ID and transaction field",
      "₹200".encode() in r.data and b"testcollege@okbank" in r.data
      and b"12-digit UTR" in r.data
      and b"I have paid" in r.data)
check("UPI QR scanner: exact admin amount fixed in payload, scan + copy UI",
      b"Pay exactly" in r.data and b"Scan with any UPI app" in r.data
      and b"cannot pay more or less" in r.data
      and b'data:image/svg+xml' in r.data
      and b"upi://pay?pa=testcollege%40okbank" in r.data
      and b"am=200.00" in r.data and b"cu=INR" in r.data
      and b"pn=Nagarjuna%20Premier%20League" in r.data
      and b'id="copyUpiId"' in r.data
      and b"Open UPI app to pay" in r.data
      and b'inputmode="numeric"' in r.data
      and b'pattern="[0-9]{12}"' in r.data and b'maxlength="12"' in r.data
      and b"Upload Payment Copy" in r.data
      and b"waiting admin approval" in r.data
      and b"auto-verifies instantly" not in r.data)
check("UPI QR helpers: payload exact, no QR when fee/UPI unset",
      auction.upi_payment_uri(200, "testcollege@okbank").startswith(
          "upi://pay?pa=testcollege%40okbank")
      and "am=200.00" in auction.upi_payment_uri(200, "testcollege@okbank")
      and auction.upi_payment_uri(0, "testcollege@okbank") == ""
      and auction.upi_payment_uri(200, "") == ""
      and auction.upi_qr_data_uri(200, "testcollege@okbank").startswith(
          "data:image/svg+xml")
      and auction.upi_qr_data_uri(0, "") == "")
check("UTR fixed format: exactly 12 digits only",
      auction.valid_utr("123456789012")
      and auction.valid_utr(" 1234 5678 9012 ")
      and not auction.valid_utr("12345678901")
      and not auction.valid_utr("1234567890123")
      and not auction.valid_utr("UTR123456789")
      and not auction.valid_utr(""))
r = post(guest, "/register-player",
         {"name": "Test Four", "usn": "1NC24CS004", "gmail": "test4@gmail.com",
          "role": "Bowler"})
check("registration without payment is rejected",
      b"not complete without payment" in r.data
      and b"<b>4</b><span>Total registered</span>" not in c.get("/admin/registered-players").data)
for _bad_utr in ("12345678901", "1234567890123", "UTR123456789", "12345abc9012"):
    r = post(guest, "/register-player",
             {"name": "Test Four", "usn": "1NC24CS004",
              "gmail": "test4@gmail.com", "role": "Bowler",
              "fee_txn_ref": _bad_utr, "fee_confirmed": "yes"})
    check(f"UTR not exactly 12 digits rejected ({_bad_utr})",
          b"exactly 12 numbers" in r.data)
r = post(guest, "/register-player",
         {"name": "Test Four", "usn": "1NC24CS004", "gmail": "test4@gmail.com",
          "role": "Bowler", "fee_txn_ref": "123456789012",
          "fee_confirmed": "yes", "payment_copy": ""})
check("no payment copy -> registration blocked",
      b"Upload your payment copy" in r.data
      and b"Test Four" not in c.get("/admin/registered-players").data)
r = post(guest, "/register-player",
         {"name": "Test Four", "usn": "1NC24CS004", "gmail": "test4@gmail.com",
          "role": "Bowler", "fee_txn_ref": "123456789012",
          "fee_confirmed": "yes",
          "payment_copy": (io.BytesIO(b"not an image"), "copy.txt")},
         content_type="multipart/form-data")
check("invalid payment copy file rejected",
      b"Payment copy must be a PNG" in r.data
      and b"Test Four" not in c.get("/admin/registered-players").data)
r = post(guest, "/register-player",
         {"name": "Test Four", "usn": "1NC24CS004", "gmail": "test4@gmail.com",
          "role": "Bowler", "fee_txn_ref": "1234 5678 9012",
          "fee_confirmed": "yes"})
check("payment copy + UTR -> waiting admin approval, not verified",
      b"waiting admin approval" in r.data
      and b"only after the admin approves" in r.data)
with auction.app.app_context():
    _snap = auction.get_db().execute(
        "SELECT id, fee_amount_snapshot, fee_txn_ref, fee_status, fee_paid,"
        " fee_paid_at, fee_verified_at, fee_verification_method,"
        " payment_copy FROM players"
        " WHERE usn='1NC24CS004'").fetchone()
check("amount snapshot, UTR cleaned, waiting approval, payment copy stored",
      _snap["fee_amount_snapshot"] == 200
      and _snap["fee_txn_ref"] == "123456789012"
      and _snap["fee_status"] == "paid_pending_verification"
      and _snap["fee_paid"] == 1
      and bool(_snap["fee_paid_at"]) and not _snap["fee_verified_at"]
      and _snap["fee_verification_method"] == ""
      and bool(_snap["payment_copy"])
      and os.path.exists(os.path.join(_tmp, "uploads",
                                      _snap["payment_copy"])))
r = post(guest, "/register-player",
         {"name": "Test Dup", "usn": "1NC24CS099", "gmail": "dup@gmail.com",
          "role": "Bowler", "fee_txn_ref": "123456789012",
          "fee_confirmed": "yes"})
check("duplicate UTR rejected", b"This UTR is already used" in r.data)
r = c.get("/admin/registered-players")
check("admin sees waiting player: payment copy, amount, UTR, Approve/Reject",
      b"Paid - waiting admin approval" in r.data
      and b"View payment copy" in r.data
      and b"payment-copy-thumb" in r.data
      and _snap["payment_copy"].encode() in r.data
      and b"123456789012" in r.data and "₹200".encode() in r.data
      and b"Paid at:" in r.data
      and b">Approve</button>" in r.data
      and b">Reject</button>" in r.data)
check("waiting player not in pool, home count excludes waiting",
      b"Test Four" not in c.get("/players").data
      and b"<b>3</b><span>REGISTERED PLAYERS</span>" in c.get("/").data)
r = c.get("/admin/registered-players?fee=paid")
check("admin waiting-approval filter shows waiting player",
      b"Test Four" in r.data)
r = c.get("/admin/registered-players?fee=verified")
check("admin verified filter excludes waiting player",
      b"Test Four" not in r.data)
# Admin search by USN: full, partial/lowercase, name, wrong USN, and
# combined with the fee-status filter (Test Four is waiting approval).
r = c.get("/admin/registered-players?q=1NC24CS004")
check("admin search by full USN finds player, search bar + count shown",
      b"Test Four" in r.data and b"Search by USN or name" in r.data
      and b"1 player found" in r.data
      and b'data-search="1nc24cs004 test four"' in r.data)
r = c.get("/admin/registered-players?q=cs004")
check("admin search by partial lowercase USN finds player",
      b"Test Four" in r.data and b"1 player found" in r.data)
r = c.get("/admin/registered-players?q=test%20four")
check("admin search by name finds player", b"Test Four" in r.data)
r = c.get("/admin/registered-players?q=1NC24CS999")
check("admin search wrong USN -> no player found message",
      b"No player found for this USN" in r.data
      and b"0 players found" in r.data and b"Test Four" not in r.data)
r = c.get("/admin/registered-players?fee=paid&q=1NC24CS004")
check("admin search + waiting filter together finds player",
      b"Test Four" in r.data)
r = c.get("/admin/registered-players?fee=verified&q=1NC24CS004")
check("admin search + verified filter excludes waiting player",
      b"No player found for this USN" in r.data
      and b"Test Four" not in r.data)
# Branch + guest cannot approve
_branch_appr = auction.app.test_client()
login(_branch_appr, "cse", "branch123")
r_branch = post(_branch_appr, f"/admin/players/{_snap['id']}/fee/verify")
_guest_appr = auction.app.test_client()
r_guest = post(_guest_appr, f"/admin/players/{_snap['id']}/fee/verify")
check("branch and guest cannot approve payment",
      r_branch.status_code == 403 and b"Please log in first" in r_guest.data
      and b"Test Four" not in c.get("/players").data)
r = post(c, f"/admin/players/{_snap['id']}/fee/verify")
check("admin approve -> verified and in Players Pool + home count",
      b"Payment approved and verified" in r.data
      and b"Admin approved" in r.data and b"admin-player-card" in r.data
      and b"Test Four" in c.get("/players").data
      and b"<b>4</b><span>REGISTERED PLAYERS</span>" in c.get("/").data)
post(guest, "/register-player",
     {"name": "Test Five", "usn": "1NC24CS005", "gmail": "test5@gmail.com",
      "role": "Batsman", "fee_txn_ref": "987654321098", "fee_confirmed": "yes"})
check("second payment-copy player waits, not in pool",
      b"Test Five" not in c.get("/players").data)
r = post(c, "/admin/players/5/fee/reject")
check("admin rejects waiting payment",
      b"Payment rejected" in r.data and b"Rejected" in r.data)
check("rejected player not in pool", b"Test Five" not in c.get("/players").data)
# Rejected player re-registers same USN with new payment copy + UTR
r = post(guest, "/register-player",
         {"name": "Test Five", "usn": "1NC24CS005",
          "gmail": "test5@gmail.com", "role": "Batsman",
          "fee_txn_ref": "987654321099", "fee_confirmed": "yes"})
check("rejected player re-registers same USN, waiting approval again",
      b"waiting admin approval" in r.data
      and b"<b>5</b><span>Total registered</span>" in c.get("/admin/registered-players").data
      and b"Test Five" not in c.get("/players").data)
r = post(c, "/admin/players/5/fee/reject")
check("admin rejects re-uploaded payment again",
      b"Payment rejected" in r.data)
# Legacy paid-pending row: admin Verify still works for it.
import sqlite3 as _legacy_sqlite3
_legacy_db = _legacy_sqlite3.connect(os.environ["DATABASE_PATH"])
_legacy_db.execute(
    "UPDATE players SET fee_status='paid_pending_verification', fee_paid=0,"
    " fee_verified_at=NULL, fee_verification_method='' WHERE id=5")
_legacy_db.commit(); _legacy_db.close()
r = c.get("/admin/registered-players")
check("legacy paid-pending row shows Approve button again",
      b"Paid - waiting admin approval" in r.data
      and b">Approve</button>" in r.data)
r = post(c, "/admin/players/5/fee/verify")
check("admin approves legacy pending payment",
      b"Payment approved and verified" in r.data
      and b"Test Five" in c.get("/players").data)
r = post(c, "/admin/players/5/fee/reject")
check("admin rejects again after legacy approve",
      b"Payment rejected" in r.data
      and b"Test Five" not in c.get("/players").data)

# Stop control on a fresh room; player pool contains only real registrations
r = c.get("/admin/registered-players")
check("registered players are only real registrations (no sample players)",
      b"<b>5</b><span>Total registered</span>" in r.data and b"Test One" in r.data)
post(c, "/admin/rooms", {"name": "Stop Test", "purse": "5000", "rules_text": ""})
post(c, "/admin/rooms/2/start")
post(c, "/admin/rooms/2/open-bidding")
r = post(c, "/admin/rooms/2/stop")
check("admin can stop auction", b"stopped by admin" in r.data)
check("404 page", c.get("/no-such-page").status_code == 404)

# Admin deletes players completely (clean start from the website itself)
r = post(b, "/admin/players/5/delete", {"confirm_delete": "1"})
check("branch cannot delete a player (403)", r.status_code == 403)
guest = auction.app.test_client()
r = post(guest, "/admin/players/delete-all", {"confirm_delete": "1"})
check("guest cannot delete all players (login required)",
      b"Please log in first" in r.data
      and b"<b>5</b><span>Total registered</span>" in c.get("/admin/registered-players").data)
r = post(c, "/admin/players/5/delete")
check("delete without confirmation does nothing",
      b"confirmation is required" in r.data
      and b"<b>5</b><span>Total registered</span>" in c.get("/admin/registered-players").data)
r = post(c, "/admin/players/5/delete", {"confirm_delete": "1"})
check("admin deletes one player completely",
      b"deleted completely from the database" in r.data
      and b"<b>4</b><span>Total registered</span>" in r.data
      and b"1NC24CS005" not in r.data)
import sqlite3 as _del_sqlite3
_del_db = _del_sqlite3.connect(os.environ["DATABASE_PATH"])
check("per-player delete removes the row from the database (not hidden)",
      _del_db.execute("SELECT COUNT(*) FROM players WHERE id=5"
                      " OR usn='1NC24CS005'").fetchone()[0] == 0
      and _del_db.execute("SELECT COUNT(*) FROM bids WHERE player_id=5")
      .fetchone()[0] == 0
      and _del_db.execute(
          "SELECT COUNT(*) FROM room_players WHERE player_id=5")
      .fetchone()[0] == 0)
_del_db.close()
r = c.get("/admin/registered-players")
check("delete buttons shown to admin",
      b"Delete All Players" in r.data and b">Delete</button>" in r.data)

# Delete is blocked while an auction is live; stop first, then it works
post(c, "/admin/rooms", {"name": "Delete Block Test", "purse": "5000",
                         "rules_text": ""})
post(c, "/admin/rooms/3/start")
post(c, "/admin/rooms/3/open-bidding")
r = post(c, "/admin/players/delete-all", {"confirm_delete": "1"})
check("delete all blocked during live auction",
      b"is live" in r.data and b"Stop or finish" in r.data
      and b"<b>4</b><span>Total registered</span>" in c.get("/admin/registered-players").data)
r = post(c, "/admin/players/1/delete", {"confirm_delete": "1"})
check("per-player delete blocked during live auction",
      b"is live" in r.data
      and b"<b>4</b><span>Total registered</span>" in c.get("/admin/registered-players").data)
post(c, "/admin/rooms/3/stop")
r = post(c, "/admin/players/delete-all", {"confirm_delete": "1"})
check("admin deletes all players after stopping auction",
      b"All 4 registered players deleted completely from the database"
      in r.data
      and b"<b>0</b><span>Total registered</span>" in r.data and b"Test One" not in r.data)
_del_db = _del_sqlite3.connect(os.environ["DATABASE_PATH"])
check("delete all empties players/bids/room_players tables in database",
      _del_db.execute("SELECT COUNT(*) FROM players").fetchone()[0] == 0
      and _del_db.execute("SELECT COUNT(*) FROM bids").fetchone()[0] == 0
      and _del_db.execute("SELECT COUNT(*) FROM room_players")
      .fetchone()[0] == 0)
check("delete all refunds sold amounts to branch purses in database",
      _del_db.execute(
          "SELECT MIN(purse_remaining) FROM room_branches WHERE room_id=1")
      .fetchone()[0] == 10000)
_del_db.close()
r = c.get("/")
check("home count back to 0 after delete all",
      b"<b>0</b><span>REGISTERED PLAYERS</span>" in r.data
      and b"<b>0</b><span>PLAYERS SOLD</span>" in r.data)
r = c.get("/players")
check("players pool empty after delete all",
      b"No fee-verified players yet" in r.data and b"Test One" not in r.data)
r = c.get("/rooms/1/results")
check("results/history rows removed with deleted players",
      b"Test One" not in r.data and b"Test Two" not in r.data)
r = b.get("/my-squad")
check("squad/bids removed with deleted players", b"Test Two" not in r.data)
check("uploaded photos deleted with players",
      os.listdir(os.path.join(_tmp, "uploads")) == [])
r = c.get("/auctions")
check("rooms survive delete all", b"Test Auction" in r.data)
r = guest.get("/register-player")
check("fee/UPI settings survive delete all (guest view)",
      "₹200".encode() in r.data and b"testcollege@okbank" in r.data)
fresh = auction.app.test_client()
r = login(fresh, "cse", "branch123")
check("branch logins survive delete all", r.status_code == 200)
r = login(fresh, "admin", "admin123")
check("admin login survives delete all", b"Admin Dashboard" in r.data)


# Confirmation email on registration (mocked sender; no real email)
_sent = []
_real_sender = auction.send_registration_confirmation
auction.send_registration_confirmation = lambda player: _sent.append(player) or True
mail_guest = auction.app.test_client()
r = post(mail_guest, "/register-player",
         {"name": "Mail Test", "usn": "1NC24CS006", "gmail": "mailtest@gmail.com",
          "role": "All-rounder", "fee_txn_ref": "555000111000",
          "fee_confirmed": "yes"})
check("registration sends payment-submitted mail to player Gmail",
      len(_sent) == 1 and _sent[0]["gmail"] == "mailtest@gmail.com"
      and _sent[0]["name"] == "Mail Test" and _sent[0]["usn"] == "1NC24CS006"
      and _sent[0]["role"] == "All-rounder"
      and b"registration and payment-copy email has been sent to mailtest@gmail.com" in r.data)
_subject, _text, _html = auction.build_registration_email(_sent[0])
check("submission mail content: waiting approval, amount + UTR, not verified",
      "Waiting" in _subject and "Admin Approval" in _subject
      and "Mail Test" in _text and "1NC24CS006" in _text
      and "All-rounder" in _html and "waiting admin approval" in _text
      and "not in the Players Pool yet" in _text
      and _sent[0]["fee_status"] == "paid_pending_verification"
      and "\u20b9200" in _text and "555000111000" in _text
      and "payment copy" in _text.lower())
check("attractive submission mail HTML: badge, payment box, card, footer",
      "WAITING ADMIN APPROVAL" in _html and "PAYMENT COPY" in _html
      and "PLAYER DETAILS" in _html and "WHAT NEXT" in _html
      and "Nagarjuna" in _html and "Premier League" in _html
      and "#0E2455" in _html and "#F6872A" in _html
      and "max-width:600px" in _html and "@media" in _html
      and "Mail Test" in _html and "1NC24CS006" in _html
      and "555000111000" in _html and "\u20b9200" in _html
      and "Waiting admin approval" in _html
      and "Devanahalli, Bengaluru" in _html)

_vsubject, _vtext, _vhtml = auction.build_registration_email(
    {**_sent[0], "fee_status": "verified",
     "fee_verification_method": "admin",
     "fee_verified_at": "2026-12-24 19:36:00"})
check("attractive verified mail: admin approved, badge, pool, amount+UTR",
      "Payment Verified" in _vsubject
      and "Admin approved your payment" in _vtext
      and "PAYMENT VERIFIED" in _vhtml and "Players Pool" in _vtext
      and "555000111000" in _vtext)

def _boom(player):
    raise RuntimeError("mail down")
auction.send_registration_confirmation = _boom
r = post(mail_guest, "/register-player",
         {"name": "Mail Fail", "usn": "1NC24CS007", "gmail": "mailfail@gmail.com",
          "role": "Bowler", "fee_txn_ref": "555000222000",
          "fee_confirmed": "yes"})
check("email failure does not break registration, no false sent claim",
      b"Registration submitted" in r.data
      and b"email has been sent" not in r.data
      and b"Mail Fail" in c.get("/admin/registered-players").data)
auction.send_registration_confirmation = _real_sender
for _k in ("BREVO_API_KEY", "MAIL_FROM", "BREVO_SENDER_EMAIL", "SMTP_HOST"):
    os.environ.pop(_k, None)
check("no email config: sender skips gracefully (False, no crash)",
      auction.send_registration_confirmation(
          {"name": "No Config", "usn": "1NC24CS008",
           "gmail": "noconfig@gmail.com", "role": "Batsman",
           "fee_status": "pending"}) is False)
r = post(mail_guest, "/register-player",
         {"name": "No Config", "usn": "1NC24CS008", "gmail": "noconfig@gmail.com",
          "role": "Batsman", "fee_txn_ref": "555000333000",
          "fee_confirmed": "yes"})
check("no email config: registration still succeeds, no false sent claim",
      b"Registration submitted" in r.data
      and b"email has been sent" not in r.data)

# Players page: registered-player cards, click-for-details, Gmail privacy
import sqlite3 as _sqlite3
_db = _sqlite3.connect(os.environ["DATABASE_PATH"])
_cse_id = _db.execute(
    "SELECT id FROM users WHERE username='cse'").fetchone()[0]
_cur = _db.execute(
    "INSERT INTO players(name,usn,gmail,role,base_price,fee_status,fee_paid)"
    " VALUES(?,?,?,?,?,?,1)",
    ("Sold Star", "1NC24CS010", "soldstar@gmail.com", "All-rounder", 300,
     "verified"))
_db.execute(
    "INSERT INTO room_players(room_id,player_id,order_no,status,"
    "sold_to_branch_id,sold_amount) VALUES(1,?,99,'sold',?,850)",
    (_cur.lastrowid, _cse_id))
_db.commit(); _db.close()
_gallery_guest = auction.app.test_client()
r = _gallery_guest.get("/all-players", follow_redirects=True)
check("guest cannot see registered player cards without login",
      b"Please log in first." in r.data and b"Mail Test" not in r.data
      and b"soldstar@gmail.com" not in r.data)
r = b.get("/all-players")
check("players page lists registered cards with details data + filters/modal",
      r.status_code == 200 and b'class="player-tile"' in r.data
      and b"Mail Test" in r.data and b"1NC24CS006" in r.data
      and b"Verified" in r.data
      and b"player-search" in r.data and b"player-role-filter" in r.data
      and b"player-status-filter" in r.data
      and b'id="player-modal-backdrop"' in r.data
      and b"Click for details" in r.data
      and b'data-base-price="300"' in r.data
      and b"Registered on" in r.data)
check("players page shows sold team and amount on card/detail",
      b"Sold Star" in r.data and b"Sold to CSE" in r.data
      and b'data-sold-amount="850"' in r.data)
check("players page hides Gmail/UTR from departments",
      b"mailtest@gmail.com" not in r.data
      and b"soldstar@gmail.com" not in r.data
      and b"555000111000" not in r.data and b"data-gmail" not in r.data)
r = b.get("/all-players")
check("players page hides Gmail from departments, Players in More",
      b"Mail Test" in r.data and b"mailtest@gmail.com" not in r.data
      and b"data-gmail" not in r.data
      and b'href="/all-players"' in r.data)
r = c.get("/all-players")
check("players page shows Gmail + manage link to admin only",
      b"mailtest@gmail.com" in r.data and b"Gmail (admin only)" in r.data
      and b"Manage in Registered Players" in r.data)
r = b.get("/players")
check("players pool excludes waiting-approval gallery player",
      b"Sold Star" in r.data and b"Mail Test" not in r.data)

# Global base price: admin updates -> EVERY player changes
def _base_prices():
    _d = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _rows = dict(_d.execute("SELECT usn, base_price FROM players").fetchall())
    _sold = _d.execute(
        "SELECT sold_amount FROM room_players WHERE status='sold'").fetchone()[0]
    _d.close()
    return _rows, _sold

r = c.get("/admin")
check("admin dashboard shows global base price control + every-player warning",
      b"Player Base Price" in r.data
      and b"Updating will change base price for EVERY player" in r.data
      and b"Current base price:" in r.data and b"100 points" in r.data
      and b"Update Base Price for Every Player" in r.data)
_before, _sold_before = _base_prices()
check("pre-global-update prices differ (Sold Star individual 300)",
      _before["1NC24CS010"] == 300 and _sold_before == 850)
r = post(b, "/admin/settings/base-price", {"base_price": "999"})
check("department cannot update global base price (403)", r.status_code == 403)
_guest_bp = auction.app.test_client()
r = post(_guest_bp, "/admin/settings/base-price", {"base_price": "999"})
check("guest cannot update global base price (login redirect)",
      b"Please log in first" in r.data)
for _bad in ("0", "-5", "abc", "10.5", ""):
    r = post(c, "/admin/settings/base-price", {"base_price": _bad})
    assert b"positive whole number" in r.data, _bad
_after_bad, _ = _base_prices()
check("invalid global base prices rejected, players unchanged",
      _after_bad == _before)
r = post(c, "/admin/settings/base-price", {"base_price": "250"})
_prices, _sold_after = _base_prices()
check("admin global update changes EVERY player + success count",
      b"Base price updated to 250 points for every player" in r.data
      and f"({len(_prices)} players updated)".encode() in r.data
      and all(v == 250 for v in _prices.values()) and len(_prices) >= 4)
check("global update does not change sold amount/results",
      _sold_after == 850)
r = c.get("/admin")
check("dashboard shows new current global base price 250",
      b"Current base price:" in r.data and b"250 points" in r.data)
r = post(_guest_bp, "/register-player",
         {"name": "Base Price New", "usn": "1NC24CS011",
          "gmail": "basepricenew@gmail.com", "role": "Bowler",
          "fee_txn_ref": "555000444000", "fee_confirmed": "yes"})
_prices, _ = _base_prices()
check("new registration gets current global base price",
      b"Registration submitted" in r.data and _prices["1NC24CS011"] == 250)
_d = _sqlite3.connect(os.environ["DATABASE_PATH"])
_sold_id = _d.execute(
    "SELECT id FROM players WHERE usn='1NC24CS010'").fetchone()[0]
_d.close()
r = post(c, f"/admin/players/{_sold_id}/base-price", {"base_price": "400"})
_prices, _ = _base_prices()
check("per-player base price edit still works after global update",
      b"Base price updated" in r.data and _prices["1NC24CS010"] == 400
      and _prices["1NC24CS011"] == 250)
r = post(c, "/admin/settings/base-price", {"base_price": "200"})
_prices, _ = _base_prices()
check("next global update overwrites individual prices again",
      all(v == 200 for v in _prices.values())
      and b"Base price updated to 200 points for every player" in r.data)

# Mobile responsive polish: edges, safe-area, breakpoints, header set
_resp_css = c.get("/static/css/style.css").data
check("responsive: safe-area edges + viewport-fit cover",
      b"viewport-fit=cover" in c.get("/").data
      and b"env(safe-area-inset-left)" in _resp_css
      and b"env(safe-area-inset-bottom)" in _resp_css
      and b"overflow-x:clip" in _resp_css)
check("responsive: 16px mobile edges, 12px at <=360, tablet/phone breakpoints",
      b"@media(max-width:768px)" in _resp_css
      and b"@media(max-width:640px)" in _resp_css
      and b"@media(max-width:480px)" in _resp_css
      and b"@media(max-width:360px)" in _resp_css
      and b"@media(max-width:340px)" in _resp_css
      and b"padding-left:max(12px,env(safe-area-inset-left))" in _resp_css)
check("responsive: 16px inputs (no iOS zoom), 44px touch targets",
      b"input,select,textarea{font-size:16px}" in _resp_css
      and b".btn-small{min-height:44px}" in _resp_css
      and b".fee-filters a{display:inline-flex;align-items:center;min-height:44px}" in _resp_css)
check("responsive: tables scroll in card, sticky first column, actions reachable",
      b".table-wrap table{min-width:560px}" in _resp_css
      and b"th:first-child,td:first-child{position:sticky;left:0" in _resp_css
      and b"-webkit-overflow-scrolling:touch" in _resp_css)
check("responsive: players 2-col grid + modal fits, live sticky bid safe-area",
      b".players-grid{grid-template-columns:repeat(2,minmax(0,1fr))" in _resp_css
      and b".player-modal{max-height:calc(100svh - 24px)" in _resp_css
      and b".bid-controls{bottom:max(10px,env(safe-area-inset-bottom))}" in _resp_css)
check("header controls premium set: badge dot + hamburger, Logout menu item 44px",
      b"nav.main .user-pill::before" in _resp_css
      and b"nav.main .more-dropdown .more-logout-form{" in _resp_css
      and b"border-top:1px solid var(--line)" in _resp_css
      and b"nav.main .more-dropdown .more-logout-btn{" in _resp_css
      and b"min-height:44px" in _resp_css
      and b"header.site nav.main .logout-btn{" not in _resp_css
      and b'class="btn btn-small logout-btn"' not in c.get("/").data
      and b'class="more-logout-btn"' in c.get("/").data)

# Logout from inside More menu still clears the session
_lo = auction.app.test_client()
_lo_login = login(_lo, "cse", "branch123")
check("no trivial Welcome banner after login",
      b"Welcome, " not in _lo_login.data)
_bad = auction.app.test_client()
check("login error flash still works",
      b"Wrong username or password." in
      post(_bad, "/login", {"username": "cse", "password": "wrong-pass"}).data)
_lo_nav = _lo.get("/").data.split(b'<nav class="main">')[1].split(b"</nav>")[0]
check("logout only in More menu (branch), session clears on logout",
      b"Logout" not in _lo_nav.split(b'id="more-dropdown"')[0]
      and b"Logout" in _lo_nav.split(b'id="more-dropdown"')[1])
r = post(_lo, "/logout")
_lo_after = _lo.get("/").data
check("after logout: no Logged out banner, guest nav with Login, no Logout/pill",
      b"Logged out" not in r.data and b"Logged out" not in _lo_after
      and b'href="/login"' in _lo_after
      and b"Logout" not in _lo_after and b"user-pill" not in _lo_after)


# PostgreSQL (Neon) compatibility: translation layer unit checks.
# These need no real Neon database; live PG is used only via DATABASE_URL.
check("postgres: placeholder + INSERT OR IGNORE translation",
      auction.translate_sql(
          "INSERT OR IGNORE INTO settings(key,value) VALUES(?, '')")
      == "INSERT INTO settings(key,value) VALUES(%s, '') ON CONFLICT DO NOTHING")
check("postgres: datetime('now') + COLLATE NOCASE translation",
      "to_char(now()" in auction.translate_sql(
          "UPDATE players SET fee_paid_at=datetime('now') WHERE id=?")
      and auction.translate_sql("ORDER BY p.name COLLATE NOCASE, p.id")
      == "ORDER BY LOWER(p.name), p.id")
_pg_schema = auction.pg_schema(auction.SCHEMA)
check("postgres: schema uses IDENTITY, no AUTOINCREMENT/datetime('now')",
      "GENERATED BY DEFAULT AS IDENTITY" in _pg_schema
      and "AUTOINCREMENT" not in _pg_schema
      and "datetime('now')" not in _pg_schema
      and "DOUBLE PRECISION" in _pg_schema)
check("postgres: DATABASE_URL parsing (scheme + Neon sslmode)",
      auction.normalize_database_url(
          "postgres://u:p@ep-x-pooler.aws.neon.tech/db")
      == "postgresql://u:p@ep-x-pooler.aws.neon.tech/db?sslmode=require"
      and auction.normalize_database_url(
          "postgresql://u:p@host/db?sslmode=require")
      == "postgresql://u:p@host/db?sslmode=require")
check("postgres: sqlite fallback when DATABASE_URL unset",
      auction.USE_POSTGRES is False)


# Cloudinary photo storage: config detection, display URL, mocked upload.
# No real Cloudinary account is touched; the HTTP opener is faked.
check("cloudinary: unconfigured by default (local photos)",
      auction.cloudinary_config({}) is None
      and auction.cloudinary_config() is None)
check("cloudinary: CLOUDINARY_URL parsed",
      auction.cloudinary_config(
          {"CLOUDINARY_URL": "cloudinary://mykey:mysecret@mycloud"})
      == {"cloud_name": "mycloud", "api_key": "mykey",
          "api_secret": "mysecret"})
check("cloudinary: separate env vars parsed, partial config rejected",
      auction.cloudinary_config({"CLOUDINARY_CLOUD_NAME": "c",
                                 "CLOUDINARY_API_KEY": "k",
                                 "CLOUDINARY_API_SECRET": "s"})
      == {"cloud_name": "c", "api_key": "k", "api_secret": "s"}
      and auction.cloudinary_config({"CLOUDINARY_CLOUD_NAME": "c"}) is None
      and auction.cloudinary_config(
          {"CLOUDINARY_URL": "https://example.com"}) is None)
with auction.app.test_request_context():
    check("cloudinary: photo_url http as-is, local filename, empty",
          auction.photo_url("https://res.cloudinary.com/c/image/upload/v1/"
                            "npl-players/abc.jpg")
          == "https://res.cloudinary.com/c/image/upload/v1/npl-players/abc.jpg"
          and auction.photo_url("abc123.png") == "/uploads/abc123.png"
          and auction.photo_url("") == "")
check("cloudinary: public_id derived from delivery URL",
      auction.cloudinary_public_id_from_url(
          "https://res.cloudinary.com/c/image/upload/v123/npl-players/abc.jpg")
      == "npl-players/abc"
      and auction.cloudinary_public_id_from_url("abc123.png") == "")


class _FakeCloudResp:
    def __init__(self, payload):
        self._payload = payload
    def read(self):
        return self._payload
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


_cloud_calls = []
def _fake_cloud_opener(req, timeout=None):
    _cloud_calls.append((req.full_url, req.data))
    if req.full_url.endswith("/image/destroy"):
        return _FakeCloudResp(b'{"result": "ok"}')
    return _FakeCloudResp(
        b'{"secure_url": "https://res.cloudinary.com/mycloud/image/upload/'
        b'v1/npl-players/xyz.jpg", "public_id": "npl-players/xyz"}')


_cfg = {"cloud_name": "mycloud", "api_key": "mykey", "api_secret": "mysecret"}
_url, _pid = auction.cloudinary_upload(PNG, "p.png", "image/png",
                                      config=_cfg, opener=_fake_cloud_opener)
check("cloudinary: mocked signed upload returns secure_url + public_id",
      _url.endswith("/npl-players/xyz.jpg") and _pid == "npl-players/xyz"
      and _cloud_calls[-1][0]
      == "https://api.cloudinary.com/v1_1/mycloud/image/upload"
      and b"npl-players/" in _cloud_calls[-1][1]
      and b'name="signature"' in _cloud_calls[-1][1]
      and b'name="api_key"' in _cloud_calls[-1][1]
      and PNG in _cloud_calls[-1][1])
_url2, _pid2 = auction.cloudinary_upload(
    PNG, "pay.png", "image/png", config=_cfg, opener=_fake_cloud_opener,
    folder="npl-payment-copies")
check("cloudinary: payment copy upload uses npl-payment-copies folder",
      b"npl-payment-copies/" in _cloud_calls[-1][1])
check("cloudinary: mocked destroy ok, unconfigured destroy is no-op",
      auction.cloudinary_destroy("npl-players/xyz", config=_cfg,
                                 opener=_fake_cloud_opener) is True
      and _cloud_calls[-1][0].endswith("/image/destroy")
      and auction.cloudinary_destroy("npl-players/xyz", config=None) is False)

# Registration with Cloudinary configured (upload mocked): DB stores the
# secure_url + public_id, pages display the URL, delete destroys the asset.
_real_cfg, _real_up, _real_destroy = (auction.cloudinary_config,
                                      auction.cloudinary_upload,
                                      auction.cloudinary_destroy)
_destroyed = []
auction.cloudinary_config = lambda env=None: _cfg
auction.cloudinary_upload = lambda data, fn, ct="image/jpeg", **kw: (
    ("https://res.cloudinary.com/mycloud/image/upload/v1/"
     "npl-payment-copies/pay1.jpg", "npl-payment-copies/pay1")
    if kw.get("folder") == "npl-payment-copies" else
    ("https://res.cloudinary.com/mycloud/image/upload/v1/npl-players/reg1.jpg",
     "npl-players/reg1"))
auction.cloudinary_destroy = lambda pid, **kw: _destroyed.append(pid) or True
try:
    _cg = auction.app.test_client()
    r = post(_cg, "/register-player",
             {"name": "Cloud Test", "usn": "1NC24CS777",
              "gmail": "cloudtest@gmail.com", "role": "Bowler",
              "fee_txn_ref": "777000111000", "fee_confirmed": "yes",
              "photo": (io.BytesIO(PNG), "cloud.png")},
             content_type="multipart/form-data")
    check("cloudinary: registration with photo succeeds via Cloudinary",
          b"Registration submitted" in r.data)
    with auction.app.app_context():
        _row = auction.get_db().execute(
            "SELECT id, photo, photo_public_id, payment_copy,"
            " payment_copy_public_id, fee_status FROM players WHERE usn=?",
            ("1NC24CS777",)).fetchone()
    check("cloudinary: DB stores photo + payment copy URLs/public_ids",
          _row["photo"].startswith("https://res.cloudinary.com/")
          and _row["photo_public_id"] == "npl-players/reg1"
          and _row["payment_copy"].endswith("/npl-payment-copies/pay1.jpg")
          and _row["payment_copy_public_id"] == "npl-payment-copies/pay1"
          and _row["fee_status"] == "paid_pending_verification")
    _ca = auction.app.test_client()
    login(_ca, "admin", "admin123")
    r = _ca.get("/admin/registered-players")
    check("cloudinary: admin page displays photo + payment copy URLs",
          b"res.cloudinary.com/mycloud/image/upload/v1/npl-players/reg1.jpg"
          in r.data
          and b"npl-payment-copies/pay1.jpg" in r.data
          and b"View payment copy" in r.data)
    r = post(_ca, f"/admin/players/{_row['id']}/delete",
             {"confirm_delete": "1"})
    check("cloudinary: deleting player destroys photo + payment copy",
          sorted(_destroyed) == ["npl-payment-copies/pay1",
                                 "npl-players/reg1"]
          and b"Cloud Test" not in _ca.get("/admin/registered-players").data)
finally:
    auction.cloudinary_config = _real_cfg
    auction.cloudinary_upload = _real_up
    auction.cloudinary_destroy = _real_destroy

# Admin delete = permanent database delete: sold player with a bid is
# removed from players/bids/room_players, purse refunded, USN freed.
_del_db = _sqlite3.connect(os.environ["DATABASE_PATH"])
_cse_id = _del_db.execute(
    "SELECT id FROM users WHERE username='cse'").fetchone()[0]
_cur = _del_db.execute(
    "INSERT INTO players(name,usn,gmail,role,base_price,fee_status,fee_paid)"
    " VALUES(?,?,?,?,?,?,1)",
    ("Delete Me", "1NC24CS900", "deleteme@gmail.com", "Batsman", 100,
     "verified"))
_del_pid = _cur.lastrowid
_del_db.execute(
    "INSERT INTO room_players(room_id,player_id,order_no,status,"
    "sold_to_branch_id,sold_amount) VALUES(1,?,98,'sold',?,400)",
    (_del_pid, _cse_id))
_del_db.execute(
    "INSERT INTO bids(room_id,player_id,branch_id,amount) VALUES(1,?,?,400)",
    (_del_pid, _cse_id))
_del_db.execute(
    "UPDATE room_branches SET purse_remaining=purse_remaining-400"
    " WHERE room_id=1 AND branch_id=?", (_cse_id,))
_purse_before = _del_db.execute(
    "SELECT purse_remaining FROM room_branches WHERE room_id=1"
    " AND branch_id=?", (_cse_id,)).fetchone()[0]
_del_db.commit(); _del_db.close()
_da = auction.app.test_client()
login(_da, "admin", "admin123")
r = post(_da, f"/admin/players/{_del_pid}/delete", {"confirm_delete": "1"})
_del_db = _sqlite3.connect(os.environ["DATABASE_PATH"])
check("sold player delete: row+bids+room entry gone from database, refund",
      b"deleted completely from the database" in r.data
      and _del_db.execute("SELECT COUNT(*) FROM players WHERE id=?",
                          (_del_pid,)).fetchone()[0] == 0
      and _del_db.execute("SELECT COUNT(*) FROM bids WHERE player_id=?",
                          (_del_pid,)).fetchone()[0] == 0
      and _del_db.execute(
          "SELECT COUNT(*) FROM room_players WHERE player_id=?",
          (_del_pid,)).fetchone()[0] == 0
      and _del_db.execute(
          "SELECT purse_remaining FROM room_branches WHERE room_id=1"
          " AND branch_id=?", (_cse_id,)).fetchone()[0] == _purse_before + 400)
_del_db.close()
check("deleted player gone from Players page and Players Pool",
      b"Delete Me" not in _da.get("/all-players").data
      and b"Delete Me" not in _da.get("/players").data)
_rg = auction.app.test_client()
r = post(_rg, "/register-player",
         {"name": "Delete Me Again", "usn": "1NC24CS900",
          "gmail": "deleteme2@gmail.com", "role": "Bowler",
          "fee_txn_ref": "900000111000", "fee_confirmed": "yes"})
check("same USN can register again fresh after database delete",
      b"Registration submitted" in r.data
      and b"Delete Me Again" in _da.get("/admin/registered-players").data)


# Player emails via Brevo HTTPS API (mocked HTTP; no real email sent):
# registration payment copy only after payment, verify/reject, removal.
import json as _json
_brevo_calls = []


class _FakeResp:
    status = 201

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake_urlopen(req, timeout=None):
    _brevo_calls.append(_json.loads(req.data.decode()))
    return _FakeResp()


_real_urlopen = auction.urllib.request.urlopen
auction.urllib.request.urlopen = _fake_urlopen
os.environ["BREVO_API_KEY"] = "test-key-not-real"
os.environ["MAIL_FROM"] = "npl-test@example.com"
try:
    _mg = auction.app.test_client()
    r = post(_mg, "/register-player",
             {"name": "Pay Copy", "usn": "1NC24CS901",
              "gmail": "paycopy@gmail.com", "role": "Batsman",
              "fee_txn_ref": "901000111000", "fee_confirmed": "yes"})
    _mail = _brevo_calls[-1] if _brevo_calls else {}
    check("after payment copy+UTR: submission mail waiting admin approval",
          len(_brevo_calls) == 1
          and _mail["to"][0]["email"] == "paycopy@gmail.com"
          and "Waiting" in _mail["subject"]
          and "Admin Approval" in _mail["subject"]
          and "Pay Copy" in _mail["textContent"]
          and "1NC24CS901" in _mail["textContent"]
          and "₹200" in _mail["textContent"]
          and "901000111000" in _mail["textContent"]
          and "waiting admin approval" in _mail["textContent"]
          and "WAITING ADMIN APPROVAL" in _mail["htmlContent"]
          and "PAYMENT COPY" in _mail["htmlContent"]
          and "901000111000" in _mail["htmlContent"]
          and b"registration and payment-copy email has been sent" in r.data
          and b"Pay Copy" not in auction.app.test_client().get(
              "/players", follow_redirects=True).data)

    check("no payment submitted: no registered confirmation mail",
          auction.send_registration_confirmation(
              {"name": "No Pay", "usn": "1NC24CS902",
               "gmail": "nopay@gmail.com", "role": "Bowler",
               "fee_status": "pending", "fee_txn_ref": ""}) is False
          and len(_brevo_calls) == 1)

    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _pay_id = _edb.execute(
        "SELECT id FROM players WHERE usn='1NC24CS901'").fetchone()[0]
    _edb.close()
    _ma = auction.app.test_client()
    login(_ma, "admin", "admin123")
    check("waiting player: no confirmation mail flag, not in pool",
          b"Pay Copy" not in _ma.get("/players").data
          and b"Paid - waiting admin approval"
          in _ma.get("/admin/registered-players").data)
    r = post(_ma, f"/admin/players/{_pay_id}/fee/verify", {})
    _mail = _brevo_calls[-1]
    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _flag = _edb.execute(
        "SELECT confirmation_mail_sent, confirmation_mail_sent_at,"
        " confirmation_mail_attempts FROM players WHERE id=?",
        (_pay_id,)).fetchone()
    _edb.close()
    check("admin approve: verified mail sent, flag recorded, in pool",
          len(_brevo_calls) == 2
          and "Payment Verified" in _mail["subject"]
          and "Admin approved your payment" in _mail["textContent"]
          and "901000111000" in _mail["textContent"]
          and _flag[0] == 1 and bool(_flag[1]) and _flag[2] >= 1
          and b"Mail sent" in _ma.get("/admin/registered-players").data
          and b"Resend confirmation mail"
          in _ma.get("/admin/registered-players").data
          and b"Pay Copy" in _ma.get("/players").data)
    r = post(_ma, f"/admin/players/{_pay_id}/fee/verify", {})
    check("admin re-verify already verified: no duplicate mail",
          len(_brevo_calls) == 2
          and b"already verified" in r.data
          and b"no duplicate" in r.data)
    # Legacy paid-pending row: admin manual Verify must send mail.
    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _cur = _edb.execute(
        "INSERT INTO players(name,usn,gmail,role,base_price,fee_status,"
        "fee_paid,fee_amount_snapshot,fee_txn_ref,fee_paid_at) VALUES"
        "(?,?,?,?,?,'paid_pending_verification',1,200,'905000111000',"
        "datetime('now'))",
        ("Legacy Verify", "1NC24CS905", "legacyverify@gmail.com",
         "Bowler", 100))
    _legacy_id = _cur.lastrowid
    _edb.commit(); _edb.close()
    r = post(_ma, f"/admin/players/{_legacy_id}/fee/verify", {})
    _mail = _brevo_calls[-1]
    check("admin manual verify legacy: verified confirmation mail sent",
          len(_brevo_calls) == 3
          and _mail["to"][0]["email"] == "legacyverify@gmail.com"
          and "Payment Verified" in _mail["subject"]
          and "₹200" in _mail["textContent"]
          and "905000111000" in _mail["textContent"]
          and "Players Pool" in _mail["textContent"]
          and b"confirmation email has been sent" in r.data)
    r = post(_ma, f"/admin/players/{_legacy_id}/fee/verify", {})
    check("admin manual re-verify: still no duplicate mail",
          len(_brevo_calls) == 3 and b"no duplicate" in r.data)
    # Brevo failure at verification: verified, flag unsent, resend works.
    def _fail_urlopen(req, timeout=None):
        raise RuntimeError("brevo down")
    auction.urllib.request.urlopen = _fail_urlopen
    r = post(_mg, "/register-player",
             {"name": "Mail Retry", "usn": "1NC24CS906",
              "gmail": "mailretry@gmail.com", "role": "Batsman",
              "fee_txn_ref": "906000111000", "fee_confirmed": "yes"})
    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _retry_id = _edb.execute(
        "SELECT id FROM players WHERE usn='1NC24CS906'").fetchone()[0]
    _edb.close()
    # Admin approves while Brevo is down: verified, mail flag unsent.
    r = post(_ma, f"/admin/players/{_retry_id}/fee/verify", {})
    auction.urllib.request.urlopen = _fake_urlopen
    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _retry_row = _edb.execute(
        "SELECT id, fee_status, confirmation_mail_sent FROM players"
        " WHERE usn='1NC24CS906'").fetchone()
    _edb.close()
    check("mail fails at admin approval: player verified, flag unsent",
          b"Payment approved and verified" in r.data
          and b"email has been sent" not in r.data
          and _retry_row[1] == "verified" and _retry_row[2] == 0
          and len(_brevo_calls) == 3
          and b"Mail not sent" in _ma.get("/admin/registered-players").data)
    r = post(_ma,
             f"/admin/players/{_retry_row[0]}/resend-confirmation-mail", {})
    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _flag = _edb.execute(
        "SELECT confirmation_mail_sent FROM players WHERE id=?",
        (_retry_row[0],)).fetchone()[0]
    _edb.close()
    # MAIL_FROM in display format must be parsed to a bare sender email.
    os.environ["MAIL_FROM"] = "Nagarjuna Premier League <npl-test@example.com>"
    r = post(_ma,
             f"/admin/players/{_retry_row[0]}/resend-confirmation-mail", {})
    check("MAIL_FROM display format: sender email parsed for Brevo",
          _brevo_calls[-1]["sender"]["email"] == "npl-test@example.com"
          and _brevo_calls[-1]["sender"]["name"]
          == "Nagarjuna Premier League")
    os.environ["MAIL_FROM"] = "npl-test@example.com"
    _brevo_calls.pop()
    # Brevo HTTP error: safe reason category shown, no key leaked.
    import io as _io
    def _http_fail_urlopen(req, timeout=None):
        raise auction.urllib.error.HTTPError(
            req.full_url, 401, "Unauthorized", {},
            _io.BytesIO(b'{"code":"unauthorized",'
                        b'"message":"Key not found"}'))
    auction.urllib.request.urlopen = _http_fail_urlopen
    r = post(_ma,
             f"/admin/players/{_retry_row[0]}/resend-confirmation-mail", {})
    auction.urllib.request.urlopen = _fake_urlopen
    check("Brevo 401 resend: safe reason in flash, key not leaked",
          b"could not be sent" in r.data
          and b"Brevo API key invalid" in r.data
          and b"test-key-not-real" not in r.data)
    r = post(_ma,
             f"/admin/players/{_retry_row[0]}/resend-confirmation-mail", {})
    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _flag = _edb.execute(
        "SELECT confirmation_mail_sent FROM players WHERE id=?",
        (_retry_row[0],)).fetchone()[0]
    _edb.close()
    check("admin resend confirmation mail: verified player gets mail",
          len(_brevo_calls) == 5
          and _brevo_calls[-1]["to"][0]["email"] == "mailretry@gmail.com"
          and "Payment Verified" in _brevo_calls[-1]["subject"]
          and "906000111000" in _brevo_calls[-1]["textContent"]
          and _flag == 1
          and b"confirmation email has been sent" in r.data)
    # Admin can resend ANYTIME, even when mail was already sent.
    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _attempts_before = _edb.execute(
        "SELECT confirmation_mail_attempts FROM players WHERE id=?",
        (_pay_id,)).fetchone()[0]
    _edb.close()
    _admin_page = _ma.get("/admin/registered-players").data
    r = post(_ma, f"/admin/players/{_pay_id}/resend-confirmation-mail", {})
    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _flag = _edb.execute(
        "SELECT confirmation_mail_sent, confirmation_mail_sent_at,"
        " confirmation_mail_attempts FROM players WHERE id=?",
        (_pay_id,)).fetchone()
    _edb.close()
    check("admin resend anytime: already-sent verified player gets mail again",
          b"resend the confirmation mail anytime" in _admin_page
          and _admin_page.count(b"Resend confirmation mail") >= 3
          and len(_brevo_calls) == 6
          and _brevo_calls[-1]["to"][0]["email"] == "paycopy@gmail.com"
          and "Payment Verified" in _brevo_calls[-1]["subject"]
          and "₹200" in _brevo_calls[-1]["textContent"]
          and "901000111000" in _brevo_calls[-1]["textContent"]
          and _flag[0] == 1 and bool(_flag[1])
          and _flag[2] == _attempts_before + 1
          and b"confirmation email has been sent" in r.data)
    # Unverified player: resend blocked, no mail.
    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _cur = _edb.execute(
        "INSERT INTO players(name,usn,gmail,role,base_price,fee_status)"
        " VALUES(?,?,?,?,?,'pending')",
        ("Not Verified", "1NC24CS907", "notverified@gmail.com",
         "Bowler", 100))
    _pending_id = _cur.lastrowid
    _edb.commit(); _edb.close()
    r = post(_ma,
             f"/admin/players/{_pending_id}/resend-confirmation-mail", {})
    check("admin resend unverified: blocked, no confirmation mail",
          len(_brevo_calls) == 6
          and b"is not verified yet" in r.data
          and b"no confirmation" in r.data
          and b"Player is not verified yet"
          in _ma.get("/admin/registered-players").data)
    # Non-admin (branch + guest) cannot resend.
    _branch = auction.app.test_client()
    login(_branch, "cse", "branch123")
    r_branch = post(
        _branch, f"/admin/players/{_pay_id}/resend-confirmation-mail", {})
    _guest = auction.app.test_client()
    r_guest = post(
        _guest, f"/admin/players/{_pay_id}/resend-confirmation-mail", {})
    check("resend confirmation mail: branch and guest blocked",
          len(_brevo_calls) == 6
          and r_branch.status_code == 403
          and b"Please log in first" in r_guest.data)

    r = post(_mg, "/register-player",
             {"name": "Reject Me", "usn": "1NC24CS903",
              "gmail": "rejectme@gmail.com", "role": "Bowler",
              "fee_txn_ref": "903000111000", "fee_confirmed": "yes"})
    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _rej_id = _edb.execute(
        "SELECT id FROM players WHERE usn='1NC24CS903'").fetchone()[0]
    _edb.close()
    r = post(_ma, f"/admin/players/{_rej_id}/fee/reject", {})
    _mail = _brevo_calls[-1]
    check("admin reject: payment not verified mail with next step",
          _mail["to"][0]["email"] == "rejectme@gmail.com"
          and "Payment Not Verified" in _mail["subject"]
          and "903000111000" in _mail["textContent"]
          and "contact the admin" in _mail["textContent"]
          and "Do not pay again" in _mail["textContent"]
          and "PAYMENT NOT VERIFIED" in _mail["htmlContent"]
          and "PLAYER DETAILS" in _mail["htmlContent"])

    _before = len(_brevo_calls)
    r = post(_ma, f"/admin/players/{_rej_id}/delete",
             {"confirm_delete": "1"})
    _mail = _brevo_calls[-1]
    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _gone = _edb.execute("SELECT COUNT(*) FROM players WHERE id=?",
                         (_rej_id,)).fetchone()[0] == 0
    _edb.close()
    check("admin delete: removal mail to player, row deleted from DB",
          len(_brevo_calls) == _before + 1 and _gone
          and _mail["to"][0]["email"] == "rejectme@gmail.com"
          and "Removed from Nagarjuna Premier League" in _mail["subject"]
          and "you have been removed" in _mail["textContent"].lower()
          and "Reject Me" in _mail["textContent"]
          and "1NC24CS903" in _mail["textContent"]
          and "deleted from the database" in _mail["textContent"]
          and "REMOVED BY ADMIN" in _mail["htmlContent"]
          and "WHAT NEXT" in _mail["htmlContent"]
          and b"removal email has been sent to rejectme@gmail.com" in r.data)

    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _remaining = _edb.execute(
        "SELECT gmail FROM players ORDER BY id").fetchall()
    _edb.close()
    _before = len(_brevo_calls)
    r = post(_ma, "/admin/players/delete-all", {"confirm_delete": "1"})
    _removal = _brevo_calls[_before:]
    _edb = _sqlite3.connect(os.environ["DATABASE_PATH"])
    _empty = _edb.execute("SELECT COUNT(*) FROM players").fetchone()[0] == 0
    _edb.close()
    check("delete all: removal mail to every deleted player",
          _empty and len(_removal) == len(_remaining) > 0
          and [m["to"][0]["email"] for m in _removal]
          == [row[0] for row in _remaining]
          and all("Removed from Nagarjuna Premier League" in m["subject"]
                  for m in _removal)
          and b"Removal emails sent to all" in r.data)
finally:
    auction.urllib.request.urlopen = _real_urlopen
    os.environ.pop("BREVO_API_KEY", None)
    os.environ.pop("MAIL_FROM", None)

# No fee configured -> registration saved pending, NO confirmation mail.
_ma2 = auction.app.test_client()
login(_ma2, "admin", "admin123")
post(_ma2, "/admin/settings/fee",
     {"fee_amount": "", "fee_upi_id": "", "fee_instructions": ""})
_sent2 = []
_real_sender2 = auction.send_registration_confirmation
auction.send_registration_confirmation = lambda p: _sent2.append(p) or True
try:
    _ng = auction.app.test_client()
    r = post(_ng, "/register-player",
             {"name": "Pending Pay", "usn": "1NC24CS904",
              "gmail": "pendingpay@gmail.com", "role": "Other"})
    check("fee not configured: registered pending, no confirmation mail",
          b"Registration saved" in r.data and _sent2 == []
          and b"confirmation email will be sent after you complete" in r.data
          and b"email has been sent" not in r.data)
finally:
    auction.send_registration_confirmation = _real_sender2

# --- Permanent database logins: admin + every branch, never invalid ---
import sqlite3 as _sq3


def _users_snapshot():
    _db = _sq3.connect(os.environ["DATABASE_PATH"])
    _db.row_factory = _sq3.Row
    rows = [dict(r) for r in _db.execute(
        "SELECT username,password_hash,role,branch_name,display_name,"
        "is_active,created_at,updated_at FROM users ORDER BY username")]
    _db.close()
    return rows


_expected_logins = ["admin"] + [d[0] for d in auction.DEPARTMENTS]
_users = _users_snapshot()
check("all 12 admin/branch logins stored in database, hashed + active",
      [u["username"] for u in _users] == sorted(_expected_logins)
      and len(_users) == 12
      and all(u["is_active"] == 1 and u["created_at"] and u["updated_at"]
              for u in _users)
      and all(u["password_hash"] not in ("admin123", "branch123")
              and ":" in u["password_hash"] and "$" in u["password_hash"]
              for u in _users)
      and {u["username"]: u["role"] for u in _users}["admin"] == "admin"
      and all(u["role"] == "branch" and u["branch_name"]
              for u in _users if u["username"] != "admin"))

_all_login_ok = True
for _uname in _expected_logins:
    _lc = auction.app.test_client()
    _lr = login(_lc, _uname,
                "admin123" if _uname == "admin" else "branch123")
    _all_login_ok = _all_login_ok and _lr.status_code == 200 \
        and b"Wrong username or password" not in _lr.data
check("admin + every branch login works from database", _all_login_ok)

_wrong = auction.app.test_client()
check("wrong admin/branch passwords rejected",
      b"Wrong username or password" in
      login(_wrong, "admin", "not-the-password").data
      and b"Wrong username or password" in
      login(_wrong, "cse", "not-the-password").data)

_hashes_before = {u["username"]: u["password_hash"]
                  for u in _users_snapshot()}
auction.init_db()
auction.init_db()
check("re-init/redeploy never resets stored login hashes",
      {u["username"]: u["password_hash"] for u in _users_snapshot()}
      == _hashes_before)

# Inactive login is blocked, and its live session stops working.
_ic = auction.app.test_client()
login(_ic, "ise", "branch123")
_idb = _sq3.connect(os.environ["DATABASE_PATH"])
_idb.execute("UPDATE users SET is_active=0 WHERE username='ise'")
_idb.commit()
_idb.close()
_inactive_session = _ic.get("/my-squad")
_ic2 = auction.app.test_client()
_inactive_login = login(_ic2, "ise", "branch123")
_idb = _sq3.connect(os.environ["DATABASE_PATH"])
_idb.execute("UPDATE users SET is_active=1 WHERE username='ise'")
_idb.commit()
_idb.close()
check("inactive login blocked + session invalid, works when reactivated",
      _inactive_session.status_code == 302
      and b"Wrong username or password" in _inactive_login.data
      and b"Wrong username or password" not in
      login(auction.app.test_client(), "ise", "branch123").data)

# Delete All Players must never touch the logins table.
_da = auction.app.test_client()
login(_da, "admin", "admin123")
post(_da, "/admin/players/delete-all", {"confirm_delete": "1"})
check("delete all players never touches database logins",
      {u["username"]: u["password_hash"] for u in _users_snapshot()}
      == _hashes_before
      and b"Admin Dashboard" in
      login(auction.app.test_client(), "admin", "admin123").data
      and b"Wrong username or password" not in
      login(auction.app.test_client(), "ece", "branch123").data)

# Env password change after seeding must not invalidate existing logins.
os.environ["ADMIN_PASSWORD"] = "changed-admin-env-pass"
os.environ["BRANCH_PASSWORD"] = "changed-branch-env-pass"
try:
    auction.init_db()
    check("env password change does not invalidate database logins",
          {u["username"]: u["password_hash"] for u in _users_snapshot()}
          == _hashes_before
          and b"Admin Dashboard" in
          login(auction.app.test_client(), "admin", "admin123").data
          and b"Wrong username or password" not in
          login(auction.app.test_client(), "cse", "branch123").data
          and b"Wrong username or password" in
          login(auction.app.test_client(), "admin",
                "changed-admin-env-pass").data)

    # A missing login row is re-seeded on next init (from current env);
    # every other login stays exactly as stored.
    _mdb = _sq3.connect(os.environ["DATABASE_PATH"])
    _mdb.execute("DELETE FROM users WHERE username='mba'")
    _mdb.commit()
    _mdb.close()
    auction.init_db()
    _after = {u["username"]: u for u in _users_snapshot()}
    check("missing branch login re-seeded, others unchanged",
          len(_after) == 12 and _after["mba"]["is_active"] == 1
          and _after["mba"]["role"] == "branch"
          and all(_after[u]["password_hash"] == h
                  for u, h in _hashes_before.items() if u != "mba")
          and b"Wrong username or password" not in
          login(auction.app.test_client(), "mba",
                "changed-branch-env-pass").data)
finally:
    os.environ.pop("ADMIN_PASSWORD", None)
    os.environ.pop("BRANCH_PASSWORD", None)
auction.init_db()
check("database stays authoritative after env restored",
      b"Wrong username or password" not in
      login(auction.app.test_client(), "mba",
            "changed-branch-env-pass").data
      and b"Admin Dashboard" in
      login(auction.app.test_client(), "admin", "admin123").data)

# Razorpay automatic verification (mocked order creation + Brevo mail;
# test-mode keys only, no real payment).
import hashlib as _hashlib
import hmac as _hmac
_rzp_admin = auction.app.test_client()
login(_rzp_admin, "admin", "admin123")
post(_rzp_admin, "/admin/settings/fee",
     {"fee_amount": "200", "fee_upi_id": "testcollege@okbank",
      "fee_instructions": ""})
_rzp_guest = auction.app.test_client()
r = _rzp_guest.get("/register-player")
check("razorpay not configured: QR+UTR fallback only, no Razorpay button",
      b"Pay with Razorpay" not in r.data and b"upi-qr" in r.data)
os.environ["RAZORPAY_KEY_ID"] = "rzp_test_notreal"
os.environ["RAZORPAY_KEY_SECRET"] = "test-secret-not-real"
os.environ["RAZORPAY_WEBHOOK_SECRET"] = "webhook-secret-not-real"
os.environ["BREVO_API_KEY"] = "test-key-not-real"
os.environ["MAIL_FROM"] = "npl-test@example.com"
_rzp_orders = []
_rzp_mails = []


def _fake_create_order(amount, receipt, notes=None):
    _rzp_orders.append({"amount": amount, "receipt": receipt,
                        "notes": notes})
    return {"id": f"order_test{len(_rzp_orders)}", "amount": 20000,
            "currency": "INR", "status": "created"}


_real_create_order = auction.razorpay_create_order
auction.razorpay_create_order = _fake_create_order
auction.urllib.request.urlopen = lambda req, timeout=None: (
    _rzp_mails.append(_json.loads(req.data.decode())), _FakeResp())[1]
try:
    r = _rzp_guest.get("/register-player")
    check("razorpay configured: Pay button, exact amount, test mode labelled",
          b"Pay \xe2\x82\xb9200 with Razorpay" in r.data
          and b"automatic verification" in r.data
          and b"Test mode" in r.data and b"upi-qr" in r.data)
    r = post(_rzp_guest, "/register-player",
             {"name": "Razor Pay", "usn": "1NC24CS910",
              "gmail": "razorpay@gmail.com", "role": "Batsman",
              "payment_method": "razorpay"})
    check("razorpay: pending registration + checkout with locked order",
          b"checkout.razorpay.com" in r.data
          and b"order_test1" in r.data and b"20000" in r.data
          and b"rzp_test_notreal" in r.data
          and _rzp_orders[-1]["amount"] == 200)
    with auction.app.app_context():
        _rp = auction.get_db().execute(
            "SELECT * FROM players WHERE usn='1NC24CS910'").fetchone()
    check("razorpay: not verified before payment success",
          _rp["fee_status"] == "pending"
          and _rp["razorpay_order_id"] == "order_test1"
          and b"Razor Pay" not in _rzp_admin.get("/players").data)
    r = post(_rzp_guest, "/razorpay/verify",
             {"razorpay_order_id": "order_test1",
              "razorpay_payment_id": "pay_test910",
              "razorpay_signature": "bad-signature"})
    with auction.app.app_context():
        _rp = auction.get_db().execute(
            "SELECT fee_status FROM players WHERE usn='1NC24CS910'"
        ).fetchone()
    check("razorpay: bad signature never verifies",
          b"could not be verified" in r.data
          and _rp["fee_status"] == "pending" and not _rzp_mails)
    _sig = _hmac.new(b"test-secret-not-real",
                     b"order_test1|pay_test910",
                     _hashlib.sha256).hexdigest()
    r = post(_rzp_guest, "/razorpay/verify",
             {"razorpay_order_id": "order_test1",
              "razorpay_payment_id": "pay_test910",
              "razorpay_signature": _sig})
    with auction.app.app_context():
        _rp = auction.get_db().execute(
            "SELECT * FROM players WHERE usn='1NC24CS910'").fetchone()
    _mail = _rzp_mails[-1] if _rzp_mails else {}
    check("razorpay: signature success auto-verifies + pool + mail",
          b"verified automatically" in r.data
          and _rp["fee_status"] == "verified" and _rp["fee_paid"] == 1
          and _rp["razorpay_payment_id"] == "pay_test910"
          and b"Razor Pay" in _rzp_admin.get("/players").data
          and len(_rzp_mails) == 1
          and "Payment Verified" in _mail["subject"]
          and "₹200" in _mail["textContent"]
          and "pay_test910" in _mail["textContent"])
    # Webhook backup for a second player; callback never happens.
    r = post(_rzp_guest, "/register-player",
             {"name": "Webhook Pay", "usn": "1NC24CS911",
              "gmail": "webhookpay@gmail.com", "role": "Bowler",
              "payment_method": "razorpay"})
    check("razorpay webhook player pending with new order",
          b"order_test2" in r.data)
    _wh_body = _json.dumps({
        "event": "payment.captured",
        "payload": {"payment": {"entity": {
            "id": "pay_test911", "order_id": "order_test2",
            "amount": 20000, "currency": "INR", "status": "captured"}}}}
    ).encode()
    _wh_sig = _hmac.new(b"webhook-secret-not-real", _wh_body,
                        _hashlib.sha256).hexdigest()
    r = _rzp_guest.post("/razorpay/webhook", data=_wh_body,
                        content_type="application/json",
                        headers={"X-Razorpay-Signature": "bad"})
    check("razorpay webhook: bad signature rejected",
          r.status_code == 400)
    r = _rzp_guest.post("/razorpay/webhook", data=_wh_body,
                        content_type="application/json",
                        headers={"X-Razorpay-Signature": _wh_sig})
    with auction.app.app_context():
        _wp = auction.get_db().execute(
            "SELECT fee_status, razorpay_payment_id FROM players"
            " WHERE usn='1NC24CS911'").fetchone()
    check("razorpay webhook: captured auto-verifies + mail",
          r.status_code == 200 and _wp["fee_status"] == "verified"
          and _wp["razorpay_payment_id"] == "pay_test911"
          and len(_rzp_mails) == 2
          and "pay_test911" in _rzp_mails[-1]["textContent"])
    r = _rzp_guest.post("/razorpay/webhook", data=_wh_body,
                        content_type="application/json",
                        headers={"X-Razorpay-Signature": _wh_sig})
    _sig2 = _hmac.new(b"test-secret-not-real",
                      b"order_test2|pay_test911",
                      _hashlib.sha256).hexdigest()
    post(_rzp_guest, "/razorpay/verify",
         {"razorpay_order_id": "order_test2",
          "razorpay_payment_id": "pay_test911",
          "razorpay_signature": _sig2})
    check("razorpay webhook+callback idempotent: mail sent once",
          r.status_code == 200 and len(_rzp_mails) == 2)
    # Mail fails on Razorpay callback: verified, unsent; webhook retry
    # delivers it once, further retries do not duplicate.
    post(_rzp_guest, "/register-player",
         {"name": "Razor Mail Retry", "usn": "1NC24CS913",
          "gmail": "razormailretry@gmail.com", "role": "Other",
          "payment_method": "razorpay"})
    def _rzp_fail_urlopen(req, timeout=None):
        raise RuntimeError("brevo down")
    auction.urllib.request.urlopen = _rzp_fail_urlopen
    _sig3 = _hmac.new(b"test-secret-not-real",
                      b"order_test3|pay_test913",
                      _hashlib.sha256).hexdigest()
    post(_rzp_guest, "/razorpay/verify",
         {"razorpay_order_id": "order_test3",
          "razorpay_payment_id": "pay_test913",
          "razorpay_signature": _sig3})
    auction.urllib.request.urlopen = lambda req, timeout=None: (
        _rzp_mails.append(_json.loads(req.data.decode())), _FakeResp())[1]
    with auction.app.app_context():
        _mr = auction.get_db().execute(
            "SELECT fee_status, confirmation_mail_sent FROM players"
            " WHERE usn='1NC24CS913'").fetchone()
    check("razorpay mail fails: verified, confirmation flag unsent",
          _mr["fee_status"] == "verified"
          and _mr["confirmation_mail_sent"] == 0
          and len(_rzp_mails) == 2)
    _wh3_body = _json.dumps({
        "event": "payment.captured",
        "payload": {"payment": {"entity": {
            "id": "pay_test913", "order_id": "order_test3",
            "amount": 20000, "currency": "INR", "status": "captured"}}}}
    ).encode()
    _wh3_sig = _hmac.new(b"webhook-secret-not-real", _wh3_body,
                         _hashlib.sha256).hexdigest()
    _rzp_guest.post("/razorpay/webhook", data=_wh3_body,
                    content_type="application/json",
                    headers={"X-Razorpay-Signature": _wh3_sig})
    _rzp_guest.post("/razorpay/webhook", data=_wh3_body,
                    content_type="application/json",
                    headers={"X-Razorpay-Signature": _wh3_sig})
    with auction.app.app_context():
        _mr = auction.get_db().execute(
            "SELECT confirmation_mail_sent FROM players"
            " WHERE usn='1NC24CS913'").fetchone()
    check("razorpay webhook retry: unsent mail delivered exactly once",
          len(_rzp_mails) == 3
          and _rzp_mails[-1]["to"][0]["email"]
          == "razormailretry@gmail.com"
          and "pay_test913" in _rzp_mails[-1]["textContent"]
          and _mr["confirmation_mail_sent"] == 1)
    # Retry payment: pending player registers again with same USN.
    post(_rzp_guest, "/register-player",
         {"name": "Retry Pay", "usn": "1NC24CS912",
          "gmail": "retrypay@gmail.com", "role": "Other",
          "payment_method": "razorpay"})
    r = post(_rzp_guest, "/register-player",
             {"name": "Retry Pay", "usn": "1NC24CS912",
              "gmail": "retrypay@gmail.com", "role": "Other",
              "payment_method": "razorpay"})
    with auction.app.app_context():
        _rows = auction.get_db().execute(
            "SELECT COUNT(*) AS n FROM players WHERE usn='1NC24CS912'"
        ).fetchone()["n"]
        _retry = auction.get_db().execute(
            "SELECT razorpay_order_id, fee_status FROM players"
            " WHERE usn='1NC24CS912'").fetchone()
    check("razorpay retry: same USN reuses pending row, fresh order",
          b"order_test5" in r.data and _rows == 1
          and _retry["razorpay_order_id"] == "order_test5"
          and _retry["fee_status"] == "pending")
    r = post(_rzp_guest, "/register-player",
             {"name": "Razor Pay", "usn": "1NC24CS910",
              "gmail": "razorpay@gmail.com", "role": "Batsman",
              "payment_method": "razorpay"})
    check("razorpay verified USN cannot register again",
          b"already registered" in r.data)
finally:
    auction.razorpay_create_order = _real_create_order
    auction.urllib.request.urlopen = _real_urlopen
    for _k in ("RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET",
               "RAZORPAY_WEBHOOK_SECRET", "BREVO_API_KEY", "MAIL_FROM"):
        os.environ.pop(_k, None)


# ---- 10-second bidding timer + PLACE BID button behaviour ----
import time as _time

_tc = auction.app.test_client(); login(_tc, "admin", "admin123")
_tb = auction.app.test_client(); login(_tb, "cse", "branch123")
_te = auction.app.test_client(); login(_te, "ece", "branch123")

def _timer_db(sql, params=()):
    with auction.app.app_context():
        _d = auction.get_db()
        _cur = _d.execute(sql, params)
        _row = _cur.fetchone()
        _d.commit()
        return _row

def _bid_json(client, room_id, amount):
    return client.post(f"/rooms/{room_id}/bid",
                       data={"amount": str(amount),
                             "csrf_token": csrf(client)},
                       headers={"X-Requested-With": "fetch",
                                "Accept": "application/json"})

_timer_player_ids = []
for _i, _name in enumerate(
        ["Timer One", "Timer Two", "Timer Three", "Timer Four", "Timer Five"],
        start=1):
    _timer_db("INSERT INTO players(name,usn,gmail,role,base_price,fee_status)"
              " VALUES(?,?,?,'Batsman',100,'verified')",
              (_name, f"TIMER00{_i}", f"timer{_i}@gmail.com"))
    _timer_player_ids.append(_timer_db(
        "SELECT id FROM players WHERE usn=?", (f"TIMER00{_i}",))["id"])
_timer_db("INSERT INTO rooms(name,purse,rules_text) VALUES('Timer Room',10000,"
          "'Timer rules')")
_timer_room = _timer_db("SELECT id FROM rooms WHERE name='Timer Room'")["id"]
for _i, _pid in enumerate(_timer_player_ids, start=1):
    _timer_db("INSERT INTO room_players(room_id,player_id,order_no)"
              " VALUES(?,?,?)", (_timer_room, _pid, _i))
check("timer columns migrated into rooms table",
      _timer_db("SELECT bidding_deadline, bidding_paused_remaining"
                " FROM rooms WHERE id=?", (_timer_room,)) is not None)
post(_tb, f"/rooms/{_timer_room}/join")
post(_te, f"/rooms/{_timer_room}/join")
post(_tc, f"/admin/rooms/{_timer_room}/start")
post(_tb, f"/rooms/{_timer_room}/rules")
post(_te, f"/rooms/{_timer_room}/rules")
r = post(_tc, f"/admin/rooms/{_timer_room}/open-bidding")
check("open bidding starts 10-second timer",
      b"10-second timer started" in r.data)
_state = _tb.get(f"/api/rooms/{_timer_room}/state").get_json()
check("timer starts at 10s on open (server deadline in poll state)",
      _state["timer"]["running"] and not _state["timer"]["paused"]
      and 9 < _state["timer"]["remaining_seconds"] <= 10
      and abs(_state["timer"]["deadline"] - _state["timer"]["server_now"]
              - _state["timer"]["remaining_seconds"]) < 0.1)
r = _tb.get(f"/rooms/{_timer_room}/live")
check("branch live page: timer + proper PLACE BID button",
      b'id="bidding-timer"' in r.data and b"Bidding closes in" in r.data
      and b'id="timer-number"' in r.data and b'id="bid-feedback"' in r.data
      and b'id="bid-form"' in r.data and b"novalidate" in r.data
      and b"PLACE BID" in r.data
      and b"every new bid resets it to 10s" in r.data)
r = _tc.get(f"/rooms/{_timer_room}/live")
check("admin live page shows same timer", b'id="bidding-timer"' in r.data
      and b"Bidding closes in" in r.data)
_js = _tb.get("/static/js/auction.js").data
_css_timer = _tb.get("/static/css/style.css").data
check("bid button JS: Placing bid, double-submit guard, validation, Enter form",
      b"Placing bid..." in _js and b"if (placingBid) return" in _js
      and b"minimum next bid" in _js and b"remaining purse" in _js
      and b"Time up" in _js and b"syncTimer" in _js)
check("bid button CSS: press feedback, disabled, 56px mobile tap target",
      b".bid-btn:not(:disabled):active{transform:scale(.96)" in _css_timer
      and b".bid-btn:disabled" in _css_timer
      and b".bid-btn{min-height:56px" in _css_timer
      and b".bidding-timer.is-danger" in _css_timer)

# Bid resets the timer to a full 10 seconds (JSON instant feedback)
_timer_db("UPDATE rooms SET bidding_deadline=? WHERE id=?",
          (_time.time() + 4, _timer_room))
r = _bid_json(_tb, _timer_room, 500)
_d = r.get_json()
check("bid JSON success + timer reset to 10s",
      r.status_code == 200 and _d["ok"] and _d["current_bid"] == 500
      and _d["timer"]["remaining_seconds"] > 9
      and "Timer reset to 10 seconds" in _d["message"])
# Double submit / invalid amounts are rejected with clear errors
r = _bid_json(_tb, _timer_room, 600)
check("double submit rejected (already leading)",
      r.status_code == 400 and not r.get_json()["ok"]
      and "already leading" in r.get_json()["message"])
r = _bid_json(_te, _timer_room, 500)
check("equal/low bid rejected with clear error",
      r.status_code == 400 and "more than the current bid" in r.get_json()["message"])
r = _bid_json(_te, _timer_room, "abc")
check("invalid amount rejected", r.status_code == 400
      and "Enter a bid amount" in r.get_json()["message"])
r = _bid_json(_te, _timer_room, 99999)
check("over-purse bid rejected", r.status_code == 400
      and "remaining purse" in r.get_json()["message"])

# Stop pauses the timer, Resume continues with the seconds left
_timer_db("UPDATE rooms SET bidding_deadline=? WHERE id=?",
          (_time.time() + 6, _timer_room))
r = post(_tc, f"/admin/rooms/{_timer_room}/stop")
_state = _tb.get(f"/api/rooms/{_timer_room}/state").get_json()
check("stop pauses timer with remaining seconds kept",
      b"Timer paused" in r.data and _state["timer"]["paused"]
      and 5 < _state["timer"]["remaining_seconds"] <= 6)
r = _bid_json(_te, _timer_room, 700)
check("bid while paused/stopped rejected", r.status_code == 400
      and "not open" in r.get_json()["message"])
_timer_db("UPDATE rooms SET bidding_paused_remaining=6 WHERE id=?",
          (_timer_room,))
r = post(_tc, f"/admin/rooms/{_timer_room}/resume")
_state = _tb.get(f"/api/rooms/{_timer_room}/state").get_json()
check("resume continues timer from paused seconds",
      b"timer continues" in r.data and _state["timer"]["running"]
      and 5 < _state["timer"]["remaining_seconds"] <= 6)

# Manual hammer before time ends still works; next player fresh timer
r = post(_tc, f"/admin/rooms/{_timer_room}/sold")
_state = _tb.get(f"/api/rooms/{_timer_room}/state").get_json()
check("manual hammer SOLD before timer ends, next player fresh 10s",
      b"Player SOLD" in r.data
      and _state["current"]["name"] == "Timer Two"
      and _state["sold"][-1]["branch"] == "CSE"
      and _state["sold"][-1]["amount"] == 500
      and _state["timer"]["remaining_seconds"] > 9)

# Expiry with a bid: highest bidder gets the player SOLD automatically
r = _bid_json(_te, _timer_room, 300)
check("ece bids on Timer Two", r.status_code == 200 and r.get_json()["ok"])
_timer_db("UPDATE rooms SET bidding_deadline=? WHERE id=?",
          (_time.time() - 1, _timer_room))
_state = _tb.get(f"/api/rooms/{_timer_room}/state").get_json()
check("timer expiry auto-SOLD to highest bidder, next player fresh timer",
      _state["current"]["name"] == "Timer Three"
      and any(x["name"] == "Timer Two" and x["branch"] == "ECE"
              and x["amount"] == 300 for x in _state["sold"])
      and _state["timer"]["remaining_seconds"] > 9)
_ece_purse = _timer_db(
    "SELECT rb.purse_remaining AS p FROM room_branches rb"
    " JOIN users u ON u.id=rb.branch_id"
    " WHERE rb.room_id=? AND u.username='ece'", (_timer_room,))["p"]
check("expiry sold deducts purse", _ece_purse == 9700)

# Bid exactly at/after expiry: rejected, player UNSOLD, bid not recorded
_timer_db("UPDATE rooms SET bidding_deadline=? WHERE id=?",
          (_time.time() - 1, _timer_room))
r = _bid_json(_tb, _timer_room, 500)
_d = r.get_json()
_state = _tb.get(f"/api/rooms/{_timer_room}/state").get_json()
check("bid after deadline rejected, expiry UNSOLD with no bids",
      r.status_code == 409 and not _d["ok"] and "Time up" in _d["message"]
      and any(x["name"] == "Timer Three" for x in _state["unsold"])
      and _state["current"]["name"] == "Timer Four"
      and _state["current_bid"] == 0)
check("late bid not recorded in bids table",
      _timer_db("SELECT COUNT(*) AS n FROM bids WHERE room_id=?"
                " AND player_id=?",
                (_timer_room, _timer_player_ids[2]))["n"] == 0)

# Expiry unsold via poll, then late admin hammer cannot touch next player
_timer_db("UPDATE rooms SET bidding_deadline=? WHERE id=?",
          (_time.time() - 1, _timer_room))
_state = _tb.get(f"/api/rooms/{_timer_room}/state").get_json()
check("timer expiry no bids -> UNSOLD, next player up",
      any(x["name"] == "Timer Four" for x in _state["unsold"])
      and _state["current"]["name"] == "Timer Five")
r = _bid_json(_tb, _timer_room, 200)
check("cse bids on Timer Five", r.status_code == 200 and r.get_json()["ok"])
_timer_db("UPDATE rooms SET bidding_deadline=? WHERE id=?",
          (_time.time() - 1, _timer_room))
r = post(_tc, f"/admin/rooms/{_timer_room}/unsold")
_state = _tb.get(f"/api/rooms/{_timer_room}/state").get_json()
check("late hammer after expiry: already SOLD by timer, room finished",
      b"Time up" in r.data and b"already closed" in r.data
      and _state["status"] == "finished" and _state["current"] is None
      and any(x["name"] == "Timer Five" and x["branch"] == "CSE"
              and x["amount"] == 200 for x in _state["sold"])
      and _state["timer"]["remaining_seconds"] is None)


# ---- Concurrency: 15 users polling + bidding at the same time ----
# (test-day simulation: 11 branch logins + admin + extra sessions)
import threading as _threading

_conc_ids = []
for _i in range(1, 4):
    _timer_db("INSERT INTO players(name,usn,gmail,role,base_price,fee_status)"
              " VALUES(?,?,?,'Bowler',100,'verified')",
              (f"Conc Player {_i}", f"CONC00{_i}", f"conc{_i}@gmail.com"))
    _conc_ids.append(_timer_db("SELECT id FROM players WHERE usn=?",
                               (f"CONC00{_i}",))["id"])
_timer_db("INSERT INTO rooms(name,purse,rules_text)"
          " VALUES('Concurrency Room',10000,'Conc rules')")
_conc_room = _timer_db(
    "SELECT id FROM rooms WHERE name='Concurrency Room'")["id"]
for _i, _pid in enumerate(_conc_ids, 1):
    _timer_db("INSERT INTO room_players(room_id,player_id,order_no)"
              " VALUES(?,?,?)", (_conc_room, _pid, _i))
_branch_users = [u for u, _s, _f in auction.DEPARTMENTS]
_branch_pw = {u: ("changed-branch-env-pass" if u == "mba" else "branch123")
              for u in _branch_users}
_conc_clients = {}
for _u in _branch_users:
    _cl = auction.app.test_client(); login(_cl, _u, _branch_pw[_u])
    _conc_clients[_u] = _cl
    post(_cl, f"/rooms/{_conc_room}/join")
post(_tc, f"/admin/rooms/{_conc_room}/start")
for _cl in _conc_clients.values():
    post(_cl, f"/rooms/{_conc_room}/rules")
post(_tc, f"/admin/rooms/{_conc_room}/open-bidding")

def _race_bids(amount, player_id):
    _barrier = _threading.Barrier(len(_branch_users))
    _results = []
    def _worker(username):
        _cl = auction.app.test_client()
        login(_cl, username, _branch_pw[username])
        _barrier.wait(timeout=30)
        _r = _cl.post(f"/rooms/{_conc_room}/bid",
                      data={"amount": str(amount),
                            "player_id": str(player_id),
                            "csrf_token": csrf(_cl)},
                      headers={"X-Requested-With": "fetch",
                               "Accept": "application/json"})
        _results.append((_r.status_code, _r.get_json()))
    _threads = [_threading.Thread(target=_worker, args=(_u,))
                for _u in _branch_users]
    for _t in _threads: _t.start()
    for _t in _threads: _t.join(timeout=60)
    return _results

_res = _race_bids(500, _conc_ids[0])
check("concurrency: 11 branches bid same amount, exactly 1 wins",
      len(_res) == 11
      and sum(1 for _code, _d in _res if _code == 200 and _d["ok"]) == 1
      and sum(1 for _code, _d in _res if _code == 400) == 10)
check("concurrency: one bid recorded, current bid + leader consistent",
      _timer_db("SELECT COUNT(*) AS n FROM bids WHERE room_id=?",
                (_conc_room,))["n"] == 1
      and _timer_db("SELECT current_bid FROM rooms WHERE id=?",
                    (_conc_room,))["current_bid"] == 500)
_res = _race_bids(600, _conc_ids[0])
check("concurrency: second race at 600, exactly 1 wins (leader cannot re-bid)",
      sum(1 for _code, _d in _res if _code == 200 and _d["ok"]) == 1
      and _timer_db("SELECT current_bid FROM rooms WHERE id=?",
                    (_conc_room,))["current_bid"] == 600)

# 15 users poll at expiry: player sold exactly once, purse deducted once
_timer_db("UPDATE rooms SET bidding_deadline=? WHERE id=?",
          (_time.time() - 1, _conc_room))
_poll_users = _branch_users + ["admin", "cse", "ece", "ise"]
_poll_barrier = _threading.Barrier(len(_poll_users))
_poll_states = []
def _poller(username):
    _cl = auction.app.test_client()
    login(_cl, username,
          "admin123" if username == "admin" else _branch_pw[username])
    _poll_barrier.wait(timeout=30)
    _poll_states.append(
        _cl.get(f"/api/rooms/{_conc_room}/state").get_json())
_threads = [_threading.Thread(target=_poller, args=(_u,))
            for _u in _poll_users]
for _t in _threads: _t.start()
for _t in _threads: _t.join(timeout=60)
check("concurrency: 15 users polling at expiry see one consistent state",
      len(_poll_states) == 15
      and all(_st["current"]["name"] == "Conc Player 2"
              and len(_st["sold"]) == 1
              and _st["sold"][0]["amount"] == 600
              for _st in _poll_states))
_winner_purse = _timer_db(
    "SELECT MIN(purse_remaining) AS p FROM room_branches WHERE room_id=?",
    (_conc_room,))["p"]
check("concurrency: no double-sold, winner purse deducted exactly once",
      _timer_db("SELECT COUNT(*) AS n FROM room_players WHERE room_id=?"
                " AND status='sold'", (_conc_room,))["n"] == 1
      and _winner_purse == 9400)

# Expiry race with bids for the closing player: none lands on next player
_res = _race_bids(300, _conc_ids[1])
check("concurrency: race bid on player 2, exactly 1 wins",
      sum(1 for _code, _d in _res if _code == 200 and _d["ok"]) == 1)
_timer_db("UPDATE rooms SET bidding_deadline=? WHERE id=?",
          (_time.time() - 1, _conc_room))
_res = _race_bids(400, _conc_ids[1])
_state = _tb.get(f"/api/rooms/{_conc_room}/state").get_json()
check("concurrency: bids racing expiry all rejected, sold once at 300",
      all(_code in (400, 409) and not _d["ok"] for _code, _d in _res)
      and _state["current"]["name"] == "Conc Player 3"
      and _state["current_bid"] == 0
      and any(x["name"] == "Conc Player 2" and x["amount"] == 300
              for x in _state["sold"])
      and _timer_db("SELECT COUNT(*) AS n FROM bids WHERE room_id=?"
                    " AND amount=400", (_conc_room,))["n"] == 0)
check("concurrency: squads correct after races (2 sold, 2 squads of 1)",
      _timer_db("SELECT COUNT(*) AS n FROM room_players WHERE room_id=?"
                " AND status='sold'", (_conc_room,))["n"] == 2
      and sum(1 for _b in _state["branches"] if _b["squad"] == 1) == 2
      and all(_b["squad"] <= 1 for _b in _state["branches"]))

# Mobile alignment pass (register-first) + re-auction box CSS
_css_mobile = _tb.get("/static/css/style.css").data
check("mobile register: payment upload wraps full-width, UPI copy full-width",
      b".payment-box .upload-actions{width:100%}" in _css_mobile
      and b".payment-box .upi-copy{width:100%" in _css_mobile
      and b".upi-open-app{width:100%" in _css_mobile)
check("mobile home/login/header: stacked CTA, guest nav row, 44px links",
      b".hero-cta{flex-direction:column" in _css_mobile
      and b"nav.main:has(>a){width:100%" in _css_mobile
      and b"main p>a:not(.btn)" in _css_mobile)
check("mobile live stage name below navy band + re-auction box styles",
      b".auction-stage::before,.auction-stage::after{height:184px}"
      in _css_mobile and b".reauction-box{" in _css_mobile
      and b".reauction-approve-btn{width:100%" in _css_mobile)

# Developer details in footer on all pages (shared _footer.html)
_guest = auction.app.test_client()
for _path in ("/", "/login", "/register-player", "/auctions"):
    _r = _guest.get(_path)
    check(f"developer footer on {_path}: name, CSE/NCET, 3 links",
          _r.status_code == 200
          and b"Developed by" in _r.data and b"Nitinkumar H" in _r.data
          and b"CSE, NCET Bengaluru" in _r.data
          and b'href="https://nitinkumar.me"' in _r.data
          and b'href="https://github.com/NITINKUMAR-H"' in _r.data
          and b'href="https://www.linkedin.com/in/nitinkumar-h-701157381/"' in _r.data
          and b"info@ncet.co.in" in _r.data)
check("developer footer CSS: plain normal text links, no pill buttons",
      b"footer.site .footer-developer a{" in _css_mobile
      and b"text-decoration:underline" in _css_mobile
      and b"footer-developer-links" not in _css_mobile)

# Home page must not list any room; Auctions page still lists rooms
_home = _guest.get("/")
check("home shows no room list (no Live/Upcoming section, no room name)",
      _home.status_code == 200
      and b"Live / Upcoming Auctions" not in _home.data
      and b"Test Auction" not in _home.data
      and b"No auction rooms yet" not in _home.data
      and b"AUCTION ROOMS</span>" in _home.data)  # count stat stays
_auctions = _guest.get("/auctions")
check("auctions page still lists rooms",
      _auctions.status_code == 200 and b"Test Auction" in _auctions.data)

# ---- Admin can delete older auction rooms ----
_dr_admin = auction.app.test_client(); login(_dr_admin, "admin", "admin123")
_dr_branch = auction.app.test_client(); login(_dr_branch, "cse", "branch123")
_dr_guest = auction.app.test_client()
_timer_db("INSERT INTO players(name,usn,gmail,role,base_price,fee_status)"
          " VALUES('Delete Room Player','DELROOM01','delroom@gmail.com',"
          "'Batsman',100,'verified')")
_dr_player = _timer_db("SELECT id FROM players WHERE usn='DELROOM01'")["id"]
_dr_cse = _timer_db("SELECT id FROM users WHERE username='cse'")["id"]
_timer_db("INSERT INTO rooms(name,purse,status,rules_text)"
          " VALUES('Old Finished Room',10000,'finished','Old rules')")
_dr_room = _timer_db("SELECT id FROM rooms WHERE name='Old Finished Room'")["id"]
_timer_db("INSERT INTO room_branches(room_id,branch_id,purse_remaining)"
          " VALUES(?,?,9500)", (_dr_room, _dr_cse))
_timer_db("INSERT INTO room_players(room_id,player_id,order_no,status,"
          "sold_to_branch_id,sold_amount) VALUES(?,?,1,'sold',?,500)",
          (_dr_room, _dr_player, _dr_cse))
_timer_db("INSERT INTO bids(room_id,player_id,branch_id,amount)"
          " VALUES(?,?,?,500)", (_dr_room, _dr_player, _dr_cse))
_r = _dr_admin.get("/admin/manage-rooms")
check("delete room: admin Auction Rooms shows Delete Room button + confirm",
      b"Delete Room" in _r.data
      and f'action="/admin/rooms/{_dr_room}/delete"'.encode() in _r.data
      and b"permanently from the database" in _r.data
      and b"Players stay registered" in _r.data)
_r = _dr_admin.get("/auctions")
check("delete room: admin Auctions page also shows Delete Room button",
      b"Delete Room" in _r.data
      and f'action="/admin/rooms/{_dr_room}/delete"'.encode() in _r.data)
check("delete room: branch and guest never see the button",
      b"Delete Room" not in _dr_branch.get("/auctions").data
      and b"Delete Room" not in _dr_guest.get("/auctions").data)
_r = post(_dr_branch, f"/admin/rooms/{_dr_room}/delete",
          {"confirm_delete": "1"})
check("delete room: branch POST blocked 403, room kept",
      _r.status_code == 403
      and _timer_db("SELECT COUNT(*) AS n FROM rooms WHERE id=?",
                    (_dr_room,))["n"] == 1)
_r = _dr_guest.post(f"/admin/rooms/{_dr_room}/delete",
                    data={"confirm_delete": "1",
                          "csrf_token": csrf(_dr_guest)},
                    follow_redirects=False)
check("delete room: guest POST redirects to login, room kept",
      _r.status_code == 302 and "/login" in _r.headers.get("Location", "")
      and _timer_db("SELECT COUNT(*) AS n FROM rooms WHERE id=?",
                    (_dr_room,))["n"] == 1)
_r = _dr_admin.post(f"/admin/rooms/{_dr_room}/delete",
                    data={"confirm_delete": "1"}, follow_redirects=False)
check("delete room: missing CSRF token rejected 400, room kept",
      _r.status_code == 400
      and _timer_db("SELECT COUNT(*) AS n FROM rooms WHERE id=?",
                    (_dr_room,))["n"] == 1)
_r = post(_dr_admin, f"/admin/rooms/{_dr_room}/delete", {})
check("delete room: no confirmation keeps the room",
      b"confirmation is required" in _r.data
      and _timer_db("SELECT COUNT(*) AS n FROM rooms WHERE id=?",
                    (_dr_room,))["n"] == 1)
_r = post(_dr_admin, f"/admin/rooms/{_dr_room}/delete",
          {"confirm_delete": "1"})
check("delete room: finished room + results/bids/branches deleted, "
      "player stays verified",
      b"deleted completely from the database" in _r.data
      and _timer_db("SELECT COUNT(*) AS n FROM rooms WHERE id=?",
                    (_dr_room,))["n"] == 0
      and _timer_db("SELECT COUNT(*) AS n FROM bids WHERE room_id=?",
                    (_dr_room,))["n"] == 0
      and _timer_db("SELECT COUNT(*) AS n FROM room_players WHERE room_id=?",
                    (_dr_room,))["n"] == 0
      and _timer_db("SELECT COUNT(*) AS n FROM room_branches WHERE room_id=?",
                    (_dr_room,))["n"] == 0
      and _timer_db("SELECT fee_status FROM players WHERE id=?",
                    (_dr_player,))["fee_status"] == "verified")
_timer_db("INSERT INTO rooms(name,purse,status,rules_text)"
          " VALUES('Running Room',10000,'live','Live rules')")
_dr_live = _timer_db("SELECT id FROM rooms WHERE name='Running Room'")["id"]
_r = _dr_admin.get("/admin/manage-rooms")
check("delete room: running room button disabled with reason for admin",
      b"stop or finish it before" in _r.data
      and b"deleting this room" in _r.data)
_r = post(_dr_admin, f"/admin/rooms/{_dr_live}/delete",
          {"confirm_delete": "1"})
check("delete room: live room delete blocked server-side, room kept",
      b"while its auction is running" in _r.data
      and _timer_db("SELECT COUNT(*) AS n FROM rooms WHERE id=?",
                    (_dr_live,))["n"] == 1)
_timer_db("UPDATE rooms SET status='finished' WHERE id=?", (_dr_live,))
_r = post(_dr_admin, f"/admin/rooms/{_dr_live}/delete",
          {"confirm_delete": "1", "return_to": "auctions"})
check("delete room: after finishing, delete works and returns to Auctions",
      b"deleted completely from the database" in _r.data
      and _timer_db("SELECT COUNT(*) AS n FROM rooms WHERE id=?",
                    (_dr_live,))["n"] == 0)

print(f"\nALL {len(passed)} CHECKS PASSED")
