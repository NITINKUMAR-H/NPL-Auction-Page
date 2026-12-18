// Live auction room: polling updates every 2 seconds without reloading.
// Updates stage player, current bid, leading branch, teams strip,
// Upcoming / Sold / Unsold lists and bid history. If the auction status
// or the player on the block changes, the page reloads once so the
// server-rendered controls (bid / admin) always match the real state.
(function () {
  var box = document.getElementById("live-state");
  if (!box) return;
  var roomId = box.getAttribute("data-room-id");
  var myBranch = box.getAttribute("data-my-branch") || "";
  var teamMax = box.getAttribute("data-team-max") || "15";
  var lastStatus = box.getAttribute("data-status") || "";
  var lastCurrentId = box.getAttribute("data-current-id") || "";

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function initials(name) {
    var parts = String(name || "").trim().split(/\s+/);
    return ((parts[0] || "?")[0] + (parts[1] ? parts[1][0] : "")).toUpperCase();
  }
  function thumb(r) {
    return r.photo
      ? '<img class="auction-thumb" src="' + esc(r.photo) + '" alt="">'
      : '<span class="auction-thumb auction-thumb-initials" aria-hidden="true">' +
        esc(initials(r.name)) + "</span>";
  }
  function playerItem(r, rightHtml, queueNo, showBase) {
    return '<li class="auction-list-item">' +
      (queueNo ? '<span class="queue-no">' + queueNo + "</span>" : "") +
      thumb(r) +
      '<span class="auction-list-main"><strong>' + esc(r.name) + "</strong>" +
      "<small>" + esc(r.usn) + " · " + esc(r.role) +
      (showBase ? " · base " + esc(r.base_price) + " pts" : "") + "</small></span>" +
      rightHtml + "</li>";
  }
  function setList(id, html) {
    var el = document.getElementById(id);
    if (el) el.innerHTML = html;
  }
  function setText(id, text) {
    var el = document.getElementById(id);
    if (el) el.textContent = text;
  }

  // Sold / Unsold / Bid History tabs
  var tabs = box.querySelectorAll(".auction-tab");
  tabs.forEach(function (tab) {
    tab.addEventListener("click", function () {
      tabs.forEach(function (t) {
        t.classList.toggle("is-active", t === tab);
        t.setAttribute("aria-selected", t === tab ? "true" : "false");
      });
      box.querySelectorAll("[data-panel]").forEach(function (panel) {
        panel.hidden = panel.getAttribute("data-panel") !== tab.getAttribute("data-tab");
      });
    });
  });

  function render(d) {
    // Status / player changed: reload for correct server-rendered controls.
    var currentId = d.current ? String(d.current.id) : "";
    if (d.status !== lastStatus || currentId !== lastCurrentId) {
      window.location.reload();
      return;
    }

    setText("room-status", d.status + (d.phase === "reauction" ? " · re-auction" : ""));
    var badge = document.getElementById("live-badge");
    if (badge) badge.classList.toggle("is-live", d.status === "live");
    setText("live-badge-text", d.status === "live" ? "LIVE" : d.status.toUpperCase());

    if (d.current) {
      setText("current-player", d.current.name);
      setText("current-meta", d.current.usn + " · " + d.current.role);
      setText("current-role", d.current.role);
      setText("current-base", d.current.base_price + " pts");
    }

    var bidEl = document.getElementById("current-bid");
    if (bidEl) {
      bidEl.innerHTML = d.current_bid
        ? esc(d.current_bid) + "<small> pts</small>"
        : (d.current ? "No bid yet" : "—");
    }
    var leadWrap = document.getElementById("leading-wrap");
    if (leadWrap) {
      leadWrap.innerHTML = d.leading_branch
        ? '<span class="leading-tag">Leading</span> <strong id="leading-branch">' +
          esc(d.leading_branch) + "</strong>"
        : '<span id="leading-branch">' + (d.current
            ? "Base price " + esc(d.current.base_price) + " pts — first bid takes the lead"
            : "—") + "</span>";
    }

    // Teams strip + my purse / squad chips
    var strip = document.getElementById("teams-strip");
    if (strip) {
      strip.innerHTML = d.branches.length ? d.branches.map(function (b) {
        return '<div class="team-chip' + (b.leading ? " is-leading" : "") + '">' +
          "<strong>" + esc(b.branch) + "</strong>" +
          (b.leading ? '<span class="leading-tag">Leading</span>' : "") +
          "<span>" + esc(b.purse_remaining) + " pts left</span>" +
          "<span>Squad " + esc(b.squad) + "/" + esc(teamMax) + "</span></div>";
      }).join("") : '<p class="muted">No branch has joined this room yet.</p>';
    }
    var mine = null;
    d.branches.forEach(function (b) { if (b.branch === myBranch) mine = b; });
    if (mine) {
      setText("my-purse", mine.purse_remaining);
      setText("my-squad", mine.squad);
    }

    // Lists + counts
    setText("upcoming-count", d.upcoming.length);
    setText("sold-count", d.sold.length);
    setText("unsold-count", d.unsold.length);
    setList("upcoming-list", d.upcoming.length ? d.upcoming.map(function (r, i) {
      return playerItem(r, "", i + 1, true);
    }).join("") : '<li class="auction-empty">No players waiting</li>');
    setList("sold-list", d.sold.length ? d.sold.map(function (r) {
      return playerItem(r, '<span class="auction-list-amount sold-amount">' +
        esc(r.branch || "") + "<small>" + esc(r.amount) + " pts</small></span>");
    }).join("") : '<li class="auction-empty">No player sold yet</li>');
    setList("unsold-list", d.unsold.length ? d.unsold.map(function (r) {
      return playerItem(r, "", 0, true);
    }).join("") : '<li class="auction-empty">No unsold player</li>');
    setList("bid-history", d.recent_bids && d.recent_bids.length
      ? d.recent_bids.map(function (b) {
          return '<li class="auction-list-item"><span class="auction-list-main">' +
            "<strong>" + esc(b.branch) + " · " + esc(b.amount) + " pts</strong>" +
            "<small>for " + esc(b.player) + " · " + esc(b.time) + "</small></span></li>";
        }).join("")
      : '<li class="auction-empty">No bids placed yet</li>');

    // Bid controls: quick amounts, disabled states, reason line.
    var controls = document.getElementById("bid-controls");
    if (controls && d.current && mine) {
      var base = d.current_bid || d.current.base_price;
      var nextMin = d.current_bid ? d.current_bid + 50 : d.current.base_price;
      var iLead = d.leading_branch === myBranch;
      var squadFull = mine.squad >= Number(teamMax);
      var purseLow = nextMin > mine.purse_remaining;
      var canBid = d.status === "live" && !iLead && !squadFull && !purseLow;
      [50, 100, 200, 500].forEach(function (inc) {
        var amount = base + inc;
        var input = controls.querySelector('[data-quick-amount="' + inc + '"]');
        var btn = controls.querySelector('[data-quick-btn="' + inc + '"]');
        var label = controls.querySelector('[data-quick-label="' + inc + '"]');
        if (input) input.value = amount;
        if (label) label.textContent = amount + " pts";
        if (btn) {
          btn.disabled = !canBid || amount > mine.purse_remaining;
          btn.setAttribute("aria-label", "Bid " + amount + " points");
        }
      });
      var amountInput = document.getElementById("amount");
      var bidBtn = document.getElementById("bid-btn");
      if (amountInput) {
        amountInput.min = nextMin;
        amountInput.disabled = !canBid;
        if (document.activeElement !== amountInput) amountInput.value = nextMin;
      }
      if (bidBtn) bidBtn.disabled = !canBid;
      setText("bid-reason", iLead
        ? "Your branch is leading — wait for another branch to bid."
        : squadFull ? "Your squad is full (" + teamMax + "/" + teamMax + "). You cannot bid."
        : purseLow ? "Next bid is more than your remaining purse (" +
                     mine.purse_remaining + " pts)."
        : "Minimum next bid: " + nextMin + " pts · Purse left: " +
          mine.purse_remaining + " pts");
    }
  }

  function tick() {
    fetch("/api/rooms/" + roomId + "/state", { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d) render(d); })
      .catch(function () { /* keep last shown state; next tick retries */ });
  }
  tick();
  setInterval(tick, 2000);
})();
