"""Smoke tests: python test_app.py  (uses a throwaway temp database)"""
import io
import os
import re
import tempfile

_tmp = tempfile.mkdtemp(prefix="college-auction-test-")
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
check("auctions page 200", c.get("/auctions").status_code == 200)
check("players pool 200", c.get("/players").status_code == 200)
check("reports page 200", c.get("/reports").status_code == 200)

# Separate register webpage, with a real photo upload
r = c.get("/register-player")
check("register page shows fee amount to be confirmed",
      b"amount to be confirmed" in r.data)
for i, (name, usn) in enumerate([("Test One", "1NC24CS001"), ("Test Two", "1NC24CS002"),
                                 ("Test Three", "1NC24CS003")], start=1):
    data = {"name": name, "usn": usn, "gmail": f"test{i}@gmail.com", "role": "Batsman",
            "csrf_token": csrf(c, "/register-player"),
            "photo": (io.BytesIO(PNG), f"p{i}.png")}
    r = c.post("/register-player", data=data, content_type="multipart/form-data",
               follow_redirects=True)
    check(f"register player {i} with photo", b"Registration saved" in r.data)
r = post(c, "/register-player", {"name": "Dup", "usn": "1NC24CS001",
                                 "gmail": "dup@gmail.com", "role": "Bowler"})
check("duplicate USN rejected", b"already registered" in r.data)
r = c.get("/")
check("home registered players count matches database",
      b"<b>3</b><span>REGISTERED PLAYERS</span>" in r.data)

# Admin login, sees registered players, fee toggle + fee setting
r = login(c, "admin", "admin123")
check("admin login", b"Admin Dashboard" in r.data)
r = c.get("/admin/registered-players")
check("admin sees registered players + total + photo",
      b"Total registered: 3" in r.data and b"Test One" in r.data and b"/uploads/" in r.data)
r = post(c, "/admin/players/1/fee")
check("admin fee-paid toggle", b"Paid" in r.data)
r = post(c, "/admin/settings/fee", {"fee_amount": ""})
check("fee setting saved (blank = to be confirmed)", b"amount to be confirmed" in r.data)
r = post(c, "/admin/players/1/base-price", {"base_price": "500"})
check("admin edits base price in pool", b"Base price updated" in r.data)

# Admin creates room (only admin can)
r = post(c, "/admin/rooms", {"name": "Test Auction", "purse": "10000",
                             "rules_text": "Test rules: highest bid wins."})
check("admin creates room -> lobby", b"Test Auction" in r.data and b"Lobby" in r.data)
room_id = 1

# Branch login: cannot create room, joins lobby
b = auction.app.test_client()
r = login(b, "cse", "branch123")
check("branch cse login (one login per dept)", r.status_code == 200)
r = post(b, "/admin/rooms", {"name": "Nope", "purse": "100"})
check("non-admin cannot create room (403)", r.status_code == 403)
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
r = post(c, f"/admin/rooms/{room_id}/approve-reauction")
check("admin approves re-auction of unsold", b"Re-auction of unsold players approved" in r.data)
post(b, f"/rooms/{room_id}/bid", {"amount": "100"})
post(c, f"/admin/rooms/{room_id}/sold")
post(c, f"/admin/rooms/{room_id}/unsold")
r = c.get(f"/rooms/{room_id}/results")
check("final results: sold rows + unsold listed, no leaderboard",
      b"Final results" in r.data and b"Test Two" in r.data and b"CSE" in r.data
      and b"leaderboard" not in r.data.lower())
r = c.get("/")
check("home room and sold counts match database",
      b"<b>1</b><span>AUCTION ROOMS</span>" in r.data
      and b"<b>2</b><span>PLAYERS SOLD</span>" in r.data)
r = b.get("/my-squad")
check("my squad shows bought player + purse", b"Test Two" in r.data and b"9900" in r.data)
r = c.get("/reports")
check("reports & history lists room", b"Test Auction" in r.data)

# Stop control on a fresh room; player pool contains only real registrations
r = c.get("/admin/registered-players")
check("registered players are only real registrations (no sample players)",
      b"Total registered: 3" in r.data and b"Test One" in r.data)
post(c, "/admin/rooms", {"name": "Stop Test", "purse": "5000", "rules_text": ""})
post(c, "/admin/rooms/2/start")
post(c, "/admin/rooms/2/open-bidding")
r = post(c, "/admin/rooms/2/stop")
check("admin can stop auction", b"stopped by admin" in r.data)
check("404 page", c.get("/no-such-page").status_code == 404)

print(f"\nALL {len(passed)} CHECKS PASSED")
