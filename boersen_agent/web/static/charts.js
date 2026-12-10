/* Interactive price charts for the web view (issue #11). Plotly must load first (/static/plotly.min.js).
 * Each chart div carries its series as JSON in data-series: {dates, closes, stops, today}.
 * Hover shows the values of the day, drag zooms, double-click resets. Older runs have no dates; they plot by
 * observation number instead. */
(function () {
  "use strict";
  if (typeof Plotly === "undefined") { return; }

  // Colours of the daily brief (brief.py): navy price line, grey stop line, paper background, rules.
  var PAPER = "#F6F4EE", BODY = "#2A2F37", MUTED = "#5B616B", RULE = "#CFCABB";
  var NAVY = "#1F3A5F", STOP_GREY = "#8A8F98";

  function parse(el) {
    try { return JSON.parse(el.getAttribute("data-series")); } catch (e) { return null; }
  }

  function xAxis(series) {
    var n = (series.closes || []).length;
    var dates = series.dates || [];
    var complete = dates.length === n && dates.every(function (d) { return !!d; });
    if (complete) { return { x: dates, title: "Date" }; }
    return { x: Array.from({ length: n }, function (_, i) { return i + 1; }), title: "Observation" };
  }

  function draw(el) {
    var s = parse(el);
    if (!s || !s.closes || !s.closes.length) { return; }
    var axis = xAxis(s);
    var traces = [{
      x: axis.x, y: s.closes, mode: "lines", name: "Close", line: { color: NAVY, width: 2 },
      hovertemplate: "%{y:.2f}<extra>Close</extra>"
    }];
    if (s.stops && s.stops.length === s.closes.length) {
      traces.push({
        x: axis.x, y: s.stops, mode: "lines", name: "Stop", line: { color: STOP_GREY, width: 1.5, dash: "dash" },
        hovertemplate: "%{y:.2f}<extra>Stop</extra>"
      });
    }
    if (typeof s.today === "number") {
      traces.push({
        x: [axis.x[axis.x.length - 1]], y: [s.today], mode: "markers", name: "Today",
        marker: { color: PAPER, size: 10, line: { color: NAVY, width: 2 } }, hovertemplate: "%{y:.2f}<extra>Today</extra>"
      });
    }
    Plotly.newPlot(el, traces, {
      height: 300, margin: { l: 56, r: 20, t: 10, b: 44 }, hovermode: "x unified",
      paper_bgcolor: PAPER, plot_bgcolor: PAPER,
      font: { family: "'Inter', system-ui, sans-serif", color: MUTED, size: 12 },
      xaxis: { title: axis.title, gridcolor: RULE, zerolinecolor: RULE, linecolor: RULE, color: MUTED },
      yaxis: { title: "Price", gridcolor: RULE, zerolinecolor: RULE, linecolor: RULE, color: MUTED },
      legend: { orientation: "h", y: 1.12, font: { color: BODY } }
    }, { responsive: true, displaylogo: false });
  }

  document.querySelectorAll("div.chart[data-series]").forEach(draw);
})();
