/* Abutron Research OS panel. Read-only: fetches /research-os/market-trend.json and renders tables.
   No forms, no actions, no orders. Mode comes from data-ros-mode on the script tag: apex | admin | client.
   The JSON carries no account numbers, server names or secrets (demo accounts appear as "FP demo A", "IC demo A"). */
(function () {
  "use strict";
  var me = document.currentScript;
  var mode = (me && me.getAttribute("data-ros-mode")) || "client";
  var SRC = "/research-os/market-trend.json";
  var TFS = ["H4", "H1", "M15", "M5"];
  var ARROW = { UP: "\u25B2 up", DOWN: "\u25BC down", FLAT: "\u25AC flat", NO_DATA: "\u2013" };
  var BROKER = { fp_markets: "FP Markets", ic_markets: "IC Markets" };
  var full = mode !== "client";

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
    if (s < 172800) return Math.round(s / 3600) + " h ago";
    return Math.round(s / 86400) + " d ago";
  }
  function ageS(s) { if (s === null || s === undefined) return "n/a"; return s < 90 ? s + " s" : s < 5400 ? Math.round(s / 60) + " min" : Math.round(s / 3600) + " h"; }
  function num(x) { return x === null || x === undefined ? "\u2013" : String(x); }
  function pct(x) { return x === null || x === undefined ? "n/a" : x + "%"; }
  function rr(x) { return x === null || x === undefined ? "n/a" : (x > 0 ? "+" : "") + x + "R"; }
  function table(headers, rows, cls) {
    var t = el("table", "ros-table" + (cls ? " " + cls : ""));
    var hr = el("tr");
    headers.forEach(function (h) { hr.appendChild(el("th", null, h)); });
    var th = el("thead"); th.appendChild(hr); t.appendChild(th);
    var tb = el("tbody");
    rows.forEach(function (r) { tb.appendChild(r); });
    t.appendChild(tb);
    var w = el("div", "ros-scroll"); w.appendChild(t);
    return w;
  }
  function row(cells) {
    var tr = el("tr");
    cells.forEach(function (c) {
      var td = el("td", c.cls || null, c.text);
      if (c.title) td.title = c.title;
      tr.appendChild(td);
    });
    return tr;
  }
  function planText(p) {
    if (!p) return { text: "\u2013" };
    if (p.status === "PLAN" || p.status === "WATCH") {
      return { text: (p.direction === "BUY" ? "\u25B2 Buy" : "\u25BC Sell") + (p.status === "WATCH" ? " (watch)" : ""),
               cls: p.direction === "BUY" ? "ros-up" : "ros-down", title: (p.reasons || []).join(", ") };
    }
    var label = p.status === "STALE" ? "stale data" : p.status === "NO_DATA" ? "no data" : "no trade";
    return { text: label, cls: p.status === "NO_TRADE" ? "ros-flat" : "ros-stale", title: (p.reasons || []).join(", ") };
  }
  function sizeText(p) {
    if (!p || !p.sizing || !p.sizing.length || !p.entry) return "\u2013";
    return p.sizing.map(function (z) {
      return z.account + ": " + (z.lots > 0 ? z.lots + " lot" : "< min lot" + (z.min_lot_risk_pct ? " (" + z.min_lot_risk_pct + "%)" : "")) + (z.flags && z.flags.indexOf("SPEC_PROXY_FP") >= 0 ? "*" : "");
    }).join(" \u00B7 ");
  }
  function runnerText(s) {
    return (s.runners || []).map(function (r) { return r.runner + ": " + (r.signal || r.decision || "\u2013"); }).join(" \u00B7 ") || "\u2013";
  }

  function brokerSection(box, m, data) {
    var name = BROKER[m.broker] || m.broker;
    var h = m.health || {};
    var c = h.counts || {};
    var sub = name + (full ? " \u00B7 feed " + m.status + " \u00B7 feed age " + ageS(m.feed_age_s) : "");
    box.appendChild(el("h3", "ros-sub", sub));
    if (h.counts) {
      var line = el("p", "ros-meta");
      line.appendChild(el("span", "ros-ok", "Data " + (c.OK || 0) + " ok"));
      line.appendChild(document.createTextNode(" \u00B7 "));
      line.appendChild(el("span", c.STALE ? "ros-stale" : "ros-flat", (c.STALE || 0) + " stale"));
      line.appendChild(document.createTextNode(" \u00B7 "));
      line.appendChild(el("span", c.MISSING ? "ros-stale" : "ros-flat", (c.MISSING || 0) + " missing"));
      box.appendChild(line);
    }
    var healthBy = {};
    ((h.symbols) || []).forEach(function (x) { healthBy[x.symbol] = x; });
    var heads = ["Symbol"].concat(TFS).concat(["Bias", "Confidence", "Plan", "Entry", "Stop", "Target (3R)"]);
    if (full) heads = heads.concat(["Size @0.5% risk", "Runner now", "Data"]);
    var rows = (m.symbols || []).map(function (s) {
      var p = s.plan || null;
      var cells = [{ text: s.symbol, cls: "ros-sym" }];
      TFS.forEach(function (tf) {
        var d = (s.trend || {})[tf] || "NO_DATA";
        cells.push({ text: ARROW[d] || d, cls: "ros-" + d.toLowerCase() });
      });
      var bias = s.signal === "BUY_BIAS" ? "Buy bias" : s.signal === "SELL_BIAS" ? "Sell bias" : "Neutral";
      cells.push({ text: bias, cls: "ros-sig-" + String(s.signal).toLowerCase() });
      cells.push({ text: Math.round((s.confidence || 0) * 100) + "%" });
      cells.push(planText(p));
      var live = p && (p.status === "PLAN" || p.status === "WATCH");
      cells.push({ text: live && p.entry_zone ? num(p.entry_zone.pullback) + " \u2013 " + num(p.entry_zone.market) : "\u2013", title: "pullback zone to market" });
      cells.push({ text: live ? num(p.stop) : "\u2013" });
      cells.push({ text: live ? num(p.target) : "\u2013" });
      if (full) {
        cells.push({ text: sizeText(p), title: "* = spec proxied from FP (IC spec not exported for this symbol)" });
        cells.push({ text: runnerText(s) });
        var hs = healthBy[s.symbol] || {};
        var bad = hs.status && hs.status !== "OK";
        cells.push({ text: (hs.status || (s.quote_fresh ? "OK" : "STALE")) + " \u00B7 " + ageS(hs.quote_age_s),
                     cls: bad ? "ros-stale" : "ros-ok",
                     title: bad ? "stale tf: " + (hs.stale_timeframes || []).join(",") + " missing tf: " + (hs.missing_timeframes || []).join(",") : "quote and bars fresh" });
      }
      return row(cells);
    });
    box.appendChild(table(heads, rows));
  }

  function crossSection(box, data) {
    var fp = null, ic = null;
    (data.markets || []).forEach(function (m) { if (m.broker === "fp_markets") fp = m; if (m.broker === "ic_markets") ic = m; });
    if (!fp || !ic) return;
    var icBy = {};
    (ic.symbols || []).forEach(function (s) { icBy[s.symbol] = s; });
    var rows = (fp.symbols || []).map(function (s) {
      var o = icBy[s.symbol] || {};
      var a = planText(s.plan), b = planText(o.plan);
      var same = s.plan && o.plan && s.plan.direction === o.plan.direction && s.plan.direction !== "NONE";
      var diff = s.plan && o.plan && s.plan.direction !== o.plan.direction && s.plan.direction !== "NONE" && o.plan.direction !== "NONE";
      return row([{ text: s.symbol, cls: "ros-sym" }, a, b,
                  { text: same ? "same" : diff ? "conflict" : "\u2013", cls: same ? "ros-ok" : diff ? "ros-stale" : "ros-flat" }]);
    });
    box.appendChild(el("h3", "ros-sub", "FP vs IC plans, same symbol"));
    box.appendChild(table(["Symbol", "FP Markets", "IC Markets", "Agree"], rows));
  }

  function trackSection(box, data) {
    var t = data.track_record;
    if (!t) return;
    box.appendChild(el("h3", "ros-sub", "Track record \u00B7 real bars, scored automatically"));
    var rows = Object.keys(t.brokers || {}).map(function (b) {
      var x = t.brokers[b];
      return row([{ text: BROKER[b] || b, cls: "ros-sym" }, { text: x.actionable_episodes }, { text: x.resolved }, { text: x.open },
                  { text: x.tp + " / " + x.sl + " / " + x.expired }, { text: pct(x.win_rate === null ? null : Math.round(x.win_rate * 100)) },
                  { text: rr(x.sum_r), cls: x.sum_r > 0 ? "ros-up" : x.sum_r < 0 ? "ros-down" : "" },
                  { text: x.enough_data ? "enough data" : "building" + (x.est_days_to_enough ? " (~" + x.est_days_to_enough + " d)" : "") }]);
    });
    box.appendChild(table(["Broker", "Plans", "Resolved", "Open", "TP / SL / expired", "Win rate", "Total R", "Stats"], rows));
    box.appendChild(el("p", "ros-meta", "Since " + (t.since || "first scan") + " \u00B7 " + t.scans + " scans \u00B7 needs " + t.min_resolved_for_stats + " resolved plans per broker before win rate / R are meaningful. " + t.scoring + "."));
  }

  function compareSection(box, data) {
    var c = data.comparison;
    if (!c) return;
    box.appendChild(el("h3", "ros-sub", "Research OS vs the automatic runners"));
    var rows = (c.runners || []).map(function (r) {
      var rs = r.runner_shadow_r || {};
      var ac = r.actual_closed || {};
      return row([{ text: r.runner, cls: "ros-sym" }, { text: r.runner_signals }, { text: r.agree }, { text: r.conflict }, { text: r.research_neutral },
                  { text: pct(r.agreement_pct) }, { text: rs.resolved + " (" + rr(rs.sum_r) + ")" + (rs.no_fill ? " \u00B7 " + rs.no_fill + " unfilled" : "") },
                  { text: r.research_r_on_agreed ? r.research_r_on_agreed.resolved + " (" + rr(r.research_r_on_agreed.sum_r) + ")" : "n/a" },
                  { text: (ac.opened_7d !== undefined ? ac.opened_7d + " opened (7d) \u00B7 " : "") + ac.trades + " closed \u00B7 $" + ac.pnl_usd + (ac.r_sum !== null && ac.r_sum !== undefined ? " \u00B7 " + rr(ac.r_sum) : "") }]);
    });
    box.appendChild(table(["Runner", "Signals", "Agree", "Conflict", "Res. neutral", "Agreement", "Runner R (resolved)", "Research R on agreed", "Actual trades"], rows));
    box.appendChild(el("p", "ros-meta", c.note));
  }

  function render(box, data) {
    box.textContent = "";
    var head = el("div", "ros-head");
    head.appendChild(el("h2", "ros-title", "Research OS \u00B7 market trend & trade plans"));
    head.appendChild(el("span", "ros-badge", "Research only \u00B7 no orders"));
    box.appendChild(head);
    box.appendChild(el("p", "ros-meta", "Updated " + ageText(data.generated_at) + " (" + data.generated_at + ") \u00B7 " + data.provider + " model \u00B7 plans sized at " + (data.risk_per_plan_pct || 0.5) + "% risk"));
    (data.markets || []).forEach(function (m) { brokerSection(box, m, data); });
    if (full) crossSection(box, data);
    trackSection(box, data);
    if (full || (data.comparison && data.comparison.by_broker)) compareSection(box, data);
    if (full && (data.pending_brokers || []).length) {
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
