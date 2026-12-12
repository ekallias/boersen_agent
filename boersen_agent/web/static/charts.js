/* Interactive price charts for the web view (issue #11). Plotly must load first (/static/plotly.min.js).
 * Each chart div carries its series as JSON in data-series: {dates, closes, stops, today, averages}.
 * averages is {ma10, ma39} as stored (null points are gaps) or null; the averages are only drawn, never computed.
 * Hover shows the values of the day, drag zooms, double-click resets. Older runs have no dates; they plot by
 * observation number instead. */
(function () {
  "use strict";

  // The page's words in the report language (window.BA_I18N, set in the page head, keyed by the English text).
  // A word the page does not list is shown as written, so English needs no list.
  function t(text) {
    var words = window.BA_I18N || {};
    return Object.prototype.hasOwnProperty.call(words, text) ? words[text] : text;
  }

  // German pages (window.BA_LANG, set in the page head): a decimal comma, and day.month.year on date axes, as the
  // reports print them (#148). English keeps Plotly's own formats.
  var GERMAN = window.BA_LANG === "de";
  function localiseLayout(layout) {
    if (GERMAN) { layout.separators = ",."; }  // decimal comma, dot for thousands
    return layout;
  }
  function localiseDateAxis(isDate, axis) {
    if (isDate && GERMAN) { axis.tickformat = "%d.%m.%Y"; axis.hoverformat = "%d.%m.%Y"; }
    return axis;
  }

  // A chart box that cannot be drawn says so; the caption beside it (price, stop) stays readable (#82).
  function unavailable(el) {
    el.textContent = "";
    var p = document.createElement("p");
    p.className = "chart-state";
    p.textContent = t("Chart unavailable.");
    el.appendChild(p);
  }

  // A touch screen (its main pointer is a finger, pointer: coarse, #147). Over a chart there the page must swipe
  // and pinch, so the chart takes no drag (no zoom box, no range change) and shows no toolbar. Hover and tap values
  // stay. A mouse keeps the drag zoom, the double-click reset and the toolbar.
  var TOUCH = !!(window.matchMedia && window.matchMedia("(pointer: coarse)").matches);

  function touchOnly(layout, config) {
    layout.dragmode = false;
    Object.keys(layout).forEach(function (key) {
      if (/^[xy]axis/.test(key) && layout[key]) { layout[key].fixedrange = true; }
    });
    config.displayModeBar = false;
  }

  // Draws into the box: the loading text goes, Plotly fills the box. A failed draw becomes "Chart unavailable.".
  function plot(el, traces, layout, config) {
    el.textContent = "";
    if (TOUCH) { touchOnly(layout, config); }
    try {
      var done = Plotly.newPlot(el, traces, layout, config);
      if (done && done.catch) { done.catch(function () { unavailable(el); }); }
    } catch (e) { unavailable(el); }
  }

  // Any error while building one chart leaves that box saying "Chart unavailable.", not "Loading chart…".
  function safely(fn) {
    return function (el) {
      try { fn(el); } catch (e) { unavailable(el); }
    };
  }

  if (typeof Plotly === "undefined") {
    document.querySelectorAll("div.chart").forEach(unavailable);
    return;
  }

  // Colours of the daily brief (brief.py): navy price line, grey stop line, paper background, rules.
  var PAPER = "#F6F4EE", BODY = "#2A2F37", MUTED = "#5B616B", RULE = "#CFCABB";
  var NAVY = "#1F3A5F", STOP_GREY = "#8A8F98";
  // The moving averages in the same colours as the weekly report's price cards (pricechart.py).
  var AMBER = "#B97A00", TEAL = "#2F7A6E";
  var AVERAGE_LINES = [
    { key: "ma10", name: "10 W avg", colour: AMBER, dash: "solid" },
    { key: "ma39", name: "39 W avg", colour: TEAL, dash: "dot" }
  ];

  function parse(el) {
    try { return JSON.parse(el.getAttribute("data-series")); } catch (e) { return null; }
  }

  function xAxis(series) {
    var n = (series.closes || []).length;
    var dates = series.dates || [];
    var complete = dates.length === n && dates.every(function (d) { return !!d; });
    if (complete) { return { x: dates, title: t("Date"), isDate: true }; }
    return { x: Array.from({ length: n }, function (_, i) { return i + 1; }), title: t("Observation") };
  }

  function draw(el) {
    var s = parse(el);
    if (!s || !s.closes || !s.closes.length) { unavailable(el); return; }
    var xs = xAxis(s);
    var traces = [{
      x: xs.x, y: s.closes, mode: "lines", name: t("Close"), line: { color: NAVY, width: 2 },
      hovertemplate: "%{y:.2f}<extra>" + t("Close") + "</extra>"
    }];
    if (s.stops && s.stops.length === s.closes.length) {
      traces.push({
        x: xs.x, y: s.stops, mode: "lines", name: t("Stop"), line: { color: STOP_GREY, width: 1.5, dash: "dash" },
        hovertemplate: "%{y:.2f}<extra>" + t("Stop") + "</extra>"
      });
    }
    if (s.averages) {
      AVERAGE_LINES.forEach(function (line) {
        var values = s.averages[line.key];
        if (!values || values.length !== s.closes.length) { return; }
        if (values.every(function (v) { return v === null; })) { return; }  // no value yet: no line, no legend entry
        traces.push({
          x: xs.x, y: values, mode: "lines", name: t(line.name), connectgaps: false,
          line: { color: line.colour, width: 1.4, dash: line.dash },
          hovertemplate: "%{y:.2f}<extra>" + t(line.name) + "</extra>"
        });
      });
    }
    if (typeof s.today === "number") {
      traces.push({
        x: [xs.x[xs.x.length - 1]], y: [s.today], mode: "markers", name: t("Today"),
        marker: { color: PAPER, size: 10, line: { color: NAVY, width: 2 } },
        hovertemplate: "%{y:.2f}<extra>" + t("Today") + "</extra>"
      });
    }
    // The legend sits above the plot (anchored at its bottom edge, so Plotly makes room for it): at phone width
    // it wraps to several rows and must not cover the data (#67 review).
    plot(el, traces, localiseLayout({
      height: 320, margin: { l: 56, r: 20, t: 10, b: 44 }, hovermode: "x unified",
      paper_bgcolor: PAPER, plot_bgcolor: PAPER,
      font: { family: "'Inter', system-ui, sans-serif", color: MUTED, size: 12 },
      // Titles in the object form (Plotly 3 drops a bare string, #100); automargin keeps them clear of the tick
      // labels, which at 390 px would otherwise run into them.
      xaxis: localiseDateAxis(xs.isDate, { title: { text: xs.title }, automargin: true, gridcolor: RULE, zerolinecolor: RULE, linecolor: RULE, color: MUTED }),
      yaxis: { title: { text: t("Price") }, automargin: true, gridcolor: RULE, zerolinecolor: RULE, linecolor: RULE, color: MUTED },
      legend: { orientation: "h", x: 0, xanchor: "left", y: 1.02, yanchor: "bottom", font: { color: BODY } }
    }), { responsive: true, displaylogo: false, showSendToCloud: false });
  }

  // ---- The weekly report's charts of an issue (issue #66). The data is the stored chart input, unchanged; the
  // colours and thresholds are the report's (svgcharts.py): green when positive votes beat negative, the 1.5 line,
  // the warning line at 0, the top-N and KUV lines, and the same group colours in the same order.
  var GREEN = "#1E6B4A", RED = "#B3261E", ORANGE = "#C2622D", DOT = "#B8B3A6";
  // By label, not by position: the JSON keys arrive sorted (Jinja tojson), so the order is not the report's.
  var GROUP_COLOURS = { "newsletter buy (K)": NAVY, "your holdings": ORANGE, "new candidates": GREEN };

  function baseLayout(height, extra) {
    var layout = {
      height: height, margin: { l: 56, r: 20, t: 10, b: 44 }, hovermode: "closest",
      paper_bgcolor: PAPER, plot_bgcolor: PAPER,
      font: { family: "'Inter', system-ui, sans-serif", color: MUTED, size: 12 },
      legend: { orientation: "h", y: 1.12, font: { color: BODY } }
    };
    Object.keys(extra).forEach(function (k) { layout[k] = extra[k]; });
    return localiseLayout(layout);
  }

  function axis(title, extra) {
    // Plotly 3 drops a bare string title; the object form renders it. The price charts in draw() use it too (#100).
    var a = { title: { text: title }, gridcolor: RULE, zerolinecolor: RULE, linecolor: RULE, color: MUTED };
    Object.keys(extra || {}).forEach(function (k) { a[k] = extra[k]; });
    return localiseDateAxis(!!(extra && extra.type === "date"), a);
  }

  function hline(y, color, dash) {
    return { type: "line", xref: "paper", x0: 0, x1: 1, y0: y, y1: y, line: { color: color, width: 1.2, dash: dash } };
  }

  function gesamtChart(rows) {
    var x = rows.map(function (r) { return String(r.date); });
    var pos = rows.map(function (r) { return r.score[0]; });
    return {
      traces: [{
        type: "bar", x: x, y: pos, text: rows.map(function (r) { return r.score[0] + ":" + r.score[1]; }),
        textposition: "outside", cliponaxis: false, name: t("positive votes"),
        marker: { color: rows.map(function (r) { return r.score[0] > r.score[1] ? GREEN : RED; }) },
        hovertemplate: "%{x}<br>" + t("positive:negative") + " %{text}<extra></extra>"
      }],
      layout: baseLayout(260, {
        xaxis: axis(t("Issue"), { type: "category" }),
        yaxis: axis(t("Positive votes"), { range: [0, 3.5], tick0: 0, dtick: 1 }),
        shapes: [hline(1.5, MUTED, "dash")],
        annotations: [{ xref: "paper", x: 1, xanchor: "right", y: 1.5, yanchor: "bottom", text: t("positive above"),
                        showarrow: false, font: { color: MUTED } }],
        showlegend: false
      })
    };
  }

  function zinsChart(rows) {
    var dates = rows.map(function (r) { return r.date; });
    return {
      traces: [
        { x: dates, y: rows.map(function (r) { return r.published; }), mode: "lines+markers", name: t("newsletter"),
          line: { color: NAVY, width: 2.4 }, connectgaps: false,
          hovertemplate: "%{y:.2f}<extra>" + t("newsletter") + "</extra>" },
        { x: dates, y: rows.map(function (r) { return r.computed; }), mode: "lines+markers", name: t("computed"),
          line: { color: ORANGE, width: 2.4 }, connectgaps: false,
          hovertemplate: "%{y:.2f}<extra>" + t("computed") + "</extra>" }
      ],
      layout: baseLayout(280, {
        xaxis: axis(t("Issue date"), { type: "date" }),
        yaxis: axis(t("Zinsstruktur value")),
        shapes: [{ type: "line", xref: "paper", x0: 0, x1: 1, y0: 0, y1: 0, line: { color: RED, width: 1.2 } }],
        annotations: [{ xref: "paper", x: 1, xanchor: "right", y: 0, yanchor: "bottom", text: t("warning below 0"),
                        showarrow: false, font: { color: RED } }]
      })
    };
  }

  function scatterChart(s) {
    var universe = (s.universe || []).filter(function (u) { return u.rs && u.kuv; });
    var ranked = (s.universe || []).map(function (u) { return u.rs; }).filter(function (v) { return !!v; })
      .sort(function (a, b) { return b - a; });
    // The top-N line sits at the RS of the N-th strongest stock, as in the report; null when there are fewer.
    var cut = ranked.length >= s.top_n ? ranked[s.top_n - 1] : null;
    var shapes = [];
    if (cut !== null) {
      shapes.push({ type: "line", xref: "x", x0: cut, x1: cut, yref: "paper", y0: 0, y1: 1,
                    line: { color: MUTED, width: 1.2, dash: "dash" } });
    }
    var kuvMax = s.kuv_max;
    shapes.push({ type: "line", xref: "paper", x0: 0, x1: 1, yref: "y", y0: kuvMax, y1: kuvMax,
                  line: { color: MUTED, width: 1.2, dash: "dash" } });
    var all = universe.map(function (u) { return u.kuv; }).concat([kuvMax]);
    var yTop = Math.max.apply(null, all) * 1.3;
    var traces = [{
      x: universe.map(function (u) { return u.rs; }), y: universe.map(function (u) { return u.kuv; }),
      mode: "markers", name: t("stock list"), text: universe.map(function (u) { return u.name; }),
      marker: { color: DOT, size: 5 },
      hovertemplate: "%{text}<br>RS %{x:.1f}<br>KUV %{y:.2f}<extra></extra>"
    }];
    Object.keys(s.highlights || {}).forEach(function (label) {
      var items = (s.highlights[label] || []).filter(function (u) { return u.rs && u.kuv; });
      if (!items.length) { return; }
      traces.push({
        x: items.map(function (u) { return u.rs; }), y: items.map(function (u) { return u.kuv; }),
        mode: "markers", name: label, text: items.map(function (u) { return u.name; }),
        marker: { color: GROUP_COLOURS[label] || MUTED, size: 9, line: { color: PAPER, width: 1.2 } },
        hovertemplate: "%{text}<br>RS %{x:.1f}<br>KUV %{y:.2f}<extra></extra>"
      });
    });
    return {
      traces: traces,
      layout: baseLayout(440, {
        margin: { l: 56, r: 20, t: 40, b: 56 }, hovermode: "closest",
        xaxis: axis(t("relative strength (price ÷ 15-month median × 100)")),
        yaxis: axis(t("KUV (price / sales, log)"), { type: "log", range: [Math.log10(0.03), Math.log10(yTop)] }),
        shapes: shapes,
        annotations: cut === null ? [] : [{ xref: "x", x: cut, xanchor: "left", yref: "paper", y: 1, yanchor: "top",
                        text: t("top ") + s.top_n + t(" by RS"), showarrow: false, font: { color: MUTED } }]
      })
    };
  }

  var ISSUE_CHARTS = { gesamt: gesamtChart, zins: zinsChart, scatter: scatterChart };

  function drawIssue(el) {
    var build = ISSUE_CHARTS[el.getAttribute("data-chart-kind")];
    var data = null;
    try { data = JSON.parse(el.getAttribute("data-chart")); } catch (e) { data = null; }
    if (!build || !data) { unavailable(el); return; }
    var chart = build(data);
    plot(el, chart.traces, chart.layout, { responsive: true, displaylogo: false, showSendToCloud: false });
  }

  document.querySelectorAll("div.chart[data-series]").forEach(safely(draw));
  document.querySelectorAll("div.chart[data-chart]").forEach(safely(drawIssue));
})();
