/* The notice pop-ups (#269): "Got it" is a form that works without this script. With it, the post goes in the
   background and only that notice is removed: no reload, the scroll position and the other notices stay.
   Focus then goes to the "Got it" button of the next notice, or to the main area when none is left. Only the
   button dismisses a notice: no timer, no key handler. */
(function () {
  "use strict";
  var region = document.getElementById("notices");
  if (!region || !window.fetch || !window.FormData) { return; }

  function focusOn(next) {
    var button = next && next.querySelector("button");
    if (button) { button.focus(); return; }
    var main = document.querySelector("main");
    if (main) { main.setAttribute("tabindex", "-1"); main.focus(); }
  }

  function showError(item, button) {
    button.disabled = false;
    if (item.querySelector(".notice-error")) { return; }
    var p = document.createElement("p");
    p.className = "notice-error";
    p.setAttribute("role", "alert");
    p.textContent = region.getAttribute("data-error") || "";
    item.appendChild(p);
  }

  // The answer is the new region: add the notices that were beyond the limit and refresh the "N more" line.
  function merge(html) {
    var doc = new DOMParser().parseFromString(html, "text/html");
    var list = region.querySelector("ul");
    var have = {};
    Array.prototype.forEach.call(list.children, function (li) { have[li.getAttribute("data-id")] = true; });
    Array.prototype.forEach.call(doc.querySelectorAll("#notices li"), function (li) {
      if (!have[li.getAttribute("data-id")]) { list.appendChild(document.importNode(li, true)); }
    });
    var old = region.querySelector(".notices-more");
    var fresh = doc.querySelector("#notices .notices-more");
    if (old && fresh) { old.textContent = fresh.textContent; }
    else if (old) { old.remove(); }
    else if (fresh) { region.appendChild(document.importNode(fresh, true)); }
  }

  region.addEventListener("submit", function (event) {
    var form = event.target;
    var item = form.closest("li");
    if (!item) { return; }
    event.preventDefault();
    var button = form.querySelector("button");
    button.disabled = true;
    fetch(form.action, {method: "POST", body: new FormData(form), credentials: "same-origin", redirect: "manual",
                        headers: {"X-Notice-Fetch": "1"}})
      .then(function (response) {
        if (response.status !== 200) { throw new Error("not saved"); }
        return response.text();
      })
      .then(function (html) {
        var target = item.nextElementSibling || item.previousElementSibling;
        item.remove();
        merge(html);
        if (!region.querySelector("li")) { region.remove(); }
        focusOn(target);
      })
      .catch(function () { showError(item, button); });
  });
})();
