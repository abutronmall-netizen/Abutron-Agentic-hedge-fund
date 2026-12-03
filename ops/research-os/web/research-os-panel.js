/* Abutron Research OS Phase A panel. Read-only: fetches /research-os/market-trend.json
   (general market trend only, no account data) and renders a table. No forms, no actions.
   Mode comes from data-ros-mode on the script tag: apex | admin | client. */
(function () {
  "use strict";
  var me = document.currentScript;
  var mode = (me && me.getAttribute("data-ros-mode")) || "client";
  var SRC = "/research-os/market-trend.json";
  var TFS = ["H4", "H1", "M15", "M5"];
  var ARROW = { UP: "\u25B2 up", DOWN: "\u25BC down", FLAT: "\u25AC flat", NO_DATA: "\u2013" };

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined && text !== null) e.textContent = String(text);
    return e;
  }

  function ageText(iso) {
    var s = Math.round((Date.now() - Date.parse(iso)) / 1000);
    if (!isFinite(s)) return "unknown";
    if (s < 90) return s + " s ago";
    if (s < 5400) return Math.round(s / 60) + " min ago";
    return Math.round(s / 3600) + " h ago";
  }

  function render(box, data) {
    box.textContent = "";
    var head = el("div", "ros-head");
    head.appendChild(el("h2", "ros-title", "Research OS \u00B7 market trend"));
    head.appendChild(el("span", "ros-badge", "Research only \u00B7 no orders"));
    box.appendChild(head);
    var meta = "Updated " + ageText(data.generated_at) + " (" + data.generated_at + ") \u00B7 " + data.provider + " model";
    box.appendChild(el("p", "ros-meta", meta));
    (data.markets || []).forEach(function (m) {
      var name = m.broker === "fp_markets" ? "FP Markets" : m.broker === "ic_markets" ? "IC Markets" : m.broker;
      var sub = name + (mode === "client" ? "" : " \u00B7 feed " + m.status + " \u00B7 feed age " + m.feed_age_s + " s");
      box.appendChild(el("h3", "ros-sub", sub));
      var t = el("table", "ros-table");
      var hr = el("tr");
      ["Symbol"].concat(TFS).concat(["Bias", "Confidence"]).forEach(function (h) { hr.appendChild(el("th", null, h)); });
      if (mode !== "client") hr.appendChild(el("th", null, "Quote"));
      var thead = el("thead"); thead.appendChild(hr); t.appendChild(thead);
      var tb = el("tbody");
      (m.symbols || []).forEach(function (s) {
        var tr = el("tr");
        tr.appendChild(el("td", "ros-sym", s.symbol));
        TFS.forEach(function (tf) {
          var d = (s.trend || {})[tf] || "NO_DATA";
          tr.appendChild(el("td", "ros-" + d.toLowerCase(), ARROW[d] || d));
        });
        var bias = s.signal === "BUY_BIAS" ? "Buy bias" : s.signal === "SELL_BIAS" ? "Sell bias" : "Neutral";
        tr.appendChild(el("td", "ros-sig-" + String(s.signal).toLowerCase(), bias));
        tr.appendChild(el("td", null, Math.round((s.confidence || 0) * 100) + "%"));
        if (mode !== "client") tr.appendChild(el("td", s.quote_fresh ? "ros-ok" : "ros-stale", s.quote_fresh ? "fresh" : "stale"));
        tb.appendChild(tr);
      });
      t.appendChild(tb);
      var wrap = el("div", "ros-scroll"); wrap.appendChild(t); box.appendChild(wrap);
    });
    if (mode !== "client" && (data.pending_brokers || []).length) {
      box.appendChild(el("p", "ros-meta", "Pending: " + data.pending_brokers.join(", ") + " (waiting for an IC Markets demo feed)"));
    }
    box.appendChild(el("p", "ros-note", data.disclaimer));
  }

  function load(box) {
    fetch(SRC, { cache: "no-store", credentials: "omit" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (d) { render(box, d); })
      .catch(function () { box.textContent = ""; box.appendChild(el("p", "ros-meta", "Research OS data is not available right now.")); });
  }

  function start() {
    var box = document.getElementById("research-os-panel");
    if (!box) {
      box = el("section", "ros-panel ros-" + mode);
      box.id = "research-os-panel";
      (document.querySelector("main") || document.body).appendChild(box);
    }
    box.setAttribute("data-ros-mode", mode);
    load(box);
    setInterval(function () { load(box); }, 5 * 60 * 1000);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
