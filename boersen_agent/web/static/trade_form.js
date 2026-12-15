/* Live reading under the trade form's number fields (issue 202). The text comes from the server
   (GET /trades/read-number), which uses the rule the form applies on submit; nothing is parsed here.
   Without this script the form works as before: no reading, the same review and refusal on submit. */
(function () {
  "use strict";
  var DELAY_MS = 250;
  ["quantity", "price", "fee"].forEach(function (name) {
    var input = document.getElementById(name);
    var echo = document.getElementById(name + "-echo");
    if (!input || !echo) { return; }
    var timer = null;
    var latest = 0;   // only the answer to the newest text is shown

    function show(state, text) {
      echo.textContent = text || "";
      if (text) { echo.setAttribute("data-state", state); } else { echo.removeAttribute("data-state"); }
    }

    function read() {
      var value = input.value.trim();
      var mine = ++latest;
      if (!value) { show("", ""); return; }
      fetch("/trades/read-number?value=" + encodeURIComponent(value),
            { credentials: "same-origin", headers: { "Accept": "application/json" } })
        .then(function (response) { return response.ok ? response.json() : null; })
        .then(function (answer) {
          if (mine !== latest) { return; }
          if (answer && answer.text) { show(answer.state, answer.text); } else { show("", ""); }
        })
        .catch(function () { if (mine === latest) { show("", ""); } });
    }

    input.addEventListener("input", function () {
      window.clearTimeout(timer);
      latest += 1;   // an answer still on its way is for older text
      if (!input.value.trim()) { show("", ""); return; }
      timer = window.setTimeout(read, DELAY_MS);
    });
    // #311: the New-trade form's untouched Fee default stays quiet until the person types in it.
    if (!input.hasAttribute("data-quiet-until-typed")) { read(); }
  });
}());
