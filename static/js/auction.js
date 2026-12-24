// Live auction room: polling updates every 2 seconds without reloading.
// 10-second bidding timer: the deadline is server-authoritative (stored
// in the database, sent with every poll); this script only displays it,
// counting smoothly between polls from the last server sync. PLACE BID
// submits with fetch (instant feedback, double-submit guard) and falls
// back to the plain form post when fetch is unavailable.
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

  // ---- 10-second timer (server deadline, smooth local display) ----
  var TIMER_TOTAL = 10;
  var timerDeadline = parseFloat(box.getAttribute("data-timer-deadline")) || null;
  var timerServerNow = parseFloat(box.getAttribute("data-timer-server-now")) || null;
  var timerRemaining = box.getAttribute("data-timer-remaining") === ""
    ? null : parseFloat(box.getAttribute("data-timer-remaining"));
  var timerPaused = box.getAttribute("data-timer-paused") === "1";
  var timerSyncPerf = performance.now();
  var expiryPollSent = false;
  var pollInFlight = false;

  function syncTimer(timer) {
    if (!timer) return;
    timerDeadline = timer.deadline || null;
    timerServerNow = timer.server_now || null;
    timerRemaining = timer.remaining_seconds;
    timerPaused = !!timer.paused;
    timerSyncPerf = performance.now();
    if (timerRemaining === null || timerRemaining > 0) expiryPollSent = false;
    paintTimer();
  }
  function currentRemaining() {
    if (timerRemaining === null) return null;
    if (timerPaused || !timerDeadline || !timerServerNow) return timerRemaining;
    var serverNow = timerServerNow + (performance.now() - timerSyncPerf) / 1000;
    return Math.max(0, timerDeadline - serverNow);
  }
  function paintTimer() {
    var wrap = document.getElementById("bidding-timer");
    var remaining = currentRemaining();
    if (!wrap || remaining === null) return;
    var shown = Math.ceil(remaining);
    var danger = !timerPaused && remaining <= 3;
    wrap.classList.toggle("is-danger", danger);
    wrap.classList.toggle("is-paused", timerPaused);
    setText("timer-number", shown);
    setText("timer-text", timerPaused
      ? "Timer paused — " + shown + "s left"
      : remaining <= 0 ? "Time up! Bidding closed"
      : "Bidding closes in " + shown + "s");
    setText("timer-sub", timerPaused
      ? "Admin stopped the auction. Resume continues the timer."
      : "10-second timer · every new bid resets it to 10s");
    var frac = Math.max(0, Math.min(1, remaining / TIMER_TOTAL));
    var ring = document.getElementById("timer-ring-progress");
    if (ring) ring.style.strokeDashoffset = String(226.2 * (1 - frac));
    var bar = document.getElementById("timer-bar-fill");
    if (bar) bar.style.width = (frac * 100) + "%";
    if (!timerPaused && remaining <= 0 && !expiryPollSent) {
      // Ask the server right now: it closes the player (sold/unsold)
      // and the poll reloads with the next player + fresh timer.
      expiryPollSent = true;
      tick();
    }
  }
  setInterval(paintTimer, 100);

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

    syncTimer(d.timer);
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
      myPurse = mine.purse_remaining;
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

    // Bid controls: disabled states and reason line.
    var controls = document.getElementById("bid-controls");
    if (controls && d.current && mine) {
      var nextMin = d.current_bid ? d.current_bid + 50 : d.current.base_price;
      var iLead = d.leading_branch === myBranch;
      var squadFull = mine.squad >= Number(teamMax);
      var purseLow = nextMin > mine.purse_remaining;
      var timeLeft = currentRemaining();
      var timeUp = timeLeft !== null && timeLeft <= 0 && !timerPaused;
      var canBid = d.status === "live" && !iLead && !squadFull && !purseLow
        && !timeUp && !placingBid;
      var amountInput = document.getElementById("amount");
      var bidBtn = document.getElementById("bid-btn");
      if (amountInput) {
        amountInput.min = nextMin;
        amountInput.disabled = !canBid;
        if (document.activeElement !== amountInput) amountInput.value = nextMin;
      }
      if (bidBtn) bidBtn.disabled = !canBid;
      setText("bid-reason", timeUp
        ? "Time up — the 10-second timer ended. Bidding is closed."
        : iLead
        ? "Your branch is leading — wait for another branch to bid."
        : squadFull ? "Your squad is full (" + teamMax + "/" + teamMax + "). You cannot bid."
        : purseLow ? "Next bid is more than your remaining purse (" +
                     mine.purse_remaining + " pts)."
        : "Minimum next bid: " + nextMin + " pts · Purse left: " +
          mine.purse_remaining + " pts");
    }
  }

  function tick() {
    if (pollInFlight) return;
    pollInFlight = true;
    fetch("/api/rooms/" + roomId + "/state", { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d) render(d); })
      .catch(function () { /* keep last shown state; next tick retries */ })
      .then(function () { pollInFlight = false; });
  }

  // ---- PLACE BID: press feedback, double-submit guard, instant result ----
  var placingBid = false;
  var myPurse = parseFloat(box.getAttribute("data-my-purse"));
  if (isNaN(myPurse)) myPurse = null;
  var bidForm = document.getElementById("bid-form");
  function bidFeedback(message, ok) {
    var el = document.getElementById("bid-feedback");
    if (!el) return;
    el.hidden = !message;
    el.textContent = message || "";
    el.className = "bid-feedback " + (ok ? "is-success" : "is-error");
  }
  if (bidForm) {
    bidForm.addEventListener("submit", function (event) {
      var amountInput = document.getElementById("amount");
      var bidBtn = document.getElementById("bid-btn");
      var amount = amountInput ? Number(amountInput.value) : NaN;
      var minBid = amountInput ? Number(amountInput.min) : NaN;
      // Client validation first: clear error near the button, no submit.
      if (!amount || amount % 1 !== 0 || amount <= 0) {
        event.preventDefault();
        bidFeedback("Enter a bid amount in points.", false);
        if (amountInput) amountInput.focus();
        return;
      }
      if (minBid && amount < minBid) {
        event.preventDefault();
        bidFeedback("Bid must be at least " + minBid +
          " points (minimum next bid).", false);
        if (amountInput) { amountInput.value = minBid; amountInput.focus(); }
        return;
      }
      if (myPurse !== null && amount > myPurse) {
        event.preventDefault();
        bidFeedback("Bid is more than your remaining purse (" + myPurse +
          " points).", false);
        if (amountInput) amountInput.focus();
        return;
      }
      var left = currentRemaining();
      if (left !== null && left <= 0 && !timerPaused) {
        event.preventDefault();
        bidFeedback("Time up — the 10-second timer ended. Bidding is closed.",
          false);
        tick();
        return;
      }
      if (!window.fetch || !window.FormData) return;  // plain form post
      event.preventDefault();
      if (placingBid) return;  // double-click / double Enter guard
      placingBid = true;
      var formData = new FormData(bidForm);
      bidFeedback("", true);
      if (bidBtn) {
        bidBtn.disabled = true;
        bidBtn.classList.add("is-placing");
        bidBtn.textContent = "Placing bid...";
      }
      if (amountInput) amountInput.disabled = true;
      fetch(bidForm.action, {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-Requested-With": "fetch", "Accept": "application/json" },
        body: formData
      }).then(function (r) {
        return r.json().catch(function () { return null; })
          .then(function (d) { return { status: r.status, data: d }; });
      }).then(function (res) {
        var d = res.data;
        if (d && d.timer) syncTimer(d.timer);
        if (d && d.ok) {
          bidFeedback(d.message, true);
          // Current bid / leading / timer refresh instantly from server.
          tick();
        } else {
          bidFeedback((d && d.message) ||
            "Bid could not be placed. Please try again.", false);
          tick();
        }
      }).catch(function () {
        bidFeedback("Network problem — bid not placed. Check and try again.",
          false);
      }).then(function () {
        placingBid = false;
        if (bidBtn) {
          bidBtn.classList.remove("is-placing");
          bidBtn.textContent = "PLACE BID";
        }
        // Re-enable via the next poll render (correct disabled reason);
        // poll now so the button state matches the real state at once.
        // Fallback: never leave the button stuck disabled if polling fails.
        setTimeout(function () {
          if (!placingBid && bidBtn && bidBtn.textContent === "PLACE BID") {
            bidBtn.disabled = false;
            if (amountInput) amountInput.disabled = false;
          }
        }, 3000);
        tick();
      });
    });
  }

  paintTimer();
  tick();
  setInterval(tick, 2000);
})();
