// Live auction polling: refresh current player, bid and
// Upcoming / Sold / Unsold lists every 2 seconds without reloading.
(function () {
  var box = document.getElementById("live-state");
  if (!box) return;
  var roomId = box.getAttribute("data-room-id");
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function list(el, rows, sold) {
    if (!el) return;
    el.innerHTML = rows.length ? rows.map(function (r) {
      var extra = sold ? " — " + esc(r.branch || "") + " · " + esc(r.amount) + " pts"
                       : " — base " + esc(r.base_price) + " pts";
      return "<li><strong>" + esc(r.name) + "</strong> (" + esc(r.usn) + ", " +
             esc(r.role) + ")" + extra + "</li>";
    }).join("") : "<li class='muted'>None yet</li>";
  }
  function tick() {
    fetch("/api/rooms/" + roomId + "/state", { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) return;
        var set = function (id, text) {
          var el = document.getElementById(id); if (el) el.textContent = text;
        };
        set("room-status", d.status + (d.phase === "reauction" ? " · re-auction" : ""));
        set("current-player", d.current ? d.current.name : "—");
        set("current-meta", d.current
          ? d.current.usn + " · " + d.current.role + " · base " + d.current.base_price + " pts" : "");
        set("current-bid", d.current_bid ? d.current_bid + " pts" : "No bid yet");
        set("leading-branch", d.leading_branch || "—");
        list(document.getElementById("upcoming-list"), d.upcoming, false);
        list(document.getElementById("sold-list"), d.sold, true);
        list(document.getElementById("unsold-list"), d.unsold, false);
        var bt = document.getElementById("branches-body");
        if (bt) bt.innerHTML = d.branches.map(function (b) {
          return "<tr><td>" + esc(b.branch) + "</td><td>" + esc(b.purse_remaining) +
                 "</td><td>" + esc(b.squad) + "</td></tr>";
        }).join("");
      })
      .catch(function () { /* keep last shown state; next tick retries */ });
  }
  tick();
  setInterval(tick, 2000);
})();
