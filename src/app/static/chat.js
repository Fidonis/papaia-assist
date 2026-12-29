// Chat window of the assistant (ADR 0020, ADR 0045). Without this script the
// form posts itself and the page reloads; with it, the lines are redrawn in
// place and asked for again at the interval the server names.
(function () {
  "use strict";
  var form = document.getElementById("as-send");
  var field = document.getElementById("as-text");
  var expired = document.getElementById("as-session-expired");
  if (!form || !field) { return; }
  var timer = null;

  function current() { return document.getElementById("lines"); }

  // The newest line stays in view.
  function toEnd(box) { if (box) { box.scrollTop = box.scrollHeight; } }

  // The newest line that ends a form card, when this place was drawn.
  function closed(place) { return parseInt(place.getAttribute("data-as-closed"), 10) || 0; }

  // A redraw brings the lines and the place of a form card below them. The answer
  // to a message of this window decides about the card. An answer to the window's
  // own asking never has one: it removes a card only when a line came after the
  // card that ends it (a message or a saved card, from here or from another tab).
  function swap(html, sent) {
    var box = current();
    var scratch = document.createElement("div");
    scratch.innerHTML = html;
    var next = scratch.querySelector("#lines");
    var cards = document.getElementById("as-cards");
    var nextCards = scratch.querySelector("#as-cards");
    if (box && next) { box.replaceWith(next); toEnd(next); }
    if (cards && nextCards &&
        (sent || !cards.firstElementChild || closed(nextCards) > closed(cards))) {
      cards.replaceWith(nextCards);
    }
    schedule();
  }

  // The session ended: say so with the kit's text and keep what was typed.
  function sessionEnded(response) {
    var url = response.url || "";
    return response.status === 401 || (response.redirected && url.indexOf("/signin") !== -1);
  }

  function showExpired() {
    var box = current();
    if (!expired || !box || box.querySelector("[data-as-code='PK-SESSION-EXPIRED']")) { return; }
    box.appendChild(expired.content.cloneNode(true));
  }

  function poll() {
    var box = current();
    if (!box) { return; }
    fetch(box.getAttribute("data-as-poll"), {
      headers: { "X-Assist-Fragment": "lines" }, credentials: "same-origin"
    }).then(function (r) {
      if (sessionEnded(r)) { showExpired(); return null; }
      if (r.status === 204) { schedule(); return null; }
      return r.ok ? r.text() : null;
    }).then(function (html) { if (html) { swap(html, false); } })
      .catch(function () { schedule(); });
  }

  function schedule() {
    if (timer) { window.clearTimeout(timer); }
    var box = current();
    var every = box ? parseInt(box.getAttribute("data-as-every"), 10) || 20 : 20;
    timer = window.setTimeout(poll, every * 1000);
  }

  function send(target, clear) {
    var text = field.value;
    fetch(target.action, {
      method: "POST", body: new FormData(target),
      headers: { "X-Assist-Fragment": "lines" }, credentials: "same-origin"
    }).then(function (r) {
      if (sessionEnded(r)) { showExpired(); return null; }
      return r.ok ? r.text() : null;
    }).then(function (html) {
      if (html) { swap(html, true); if (clear && field.value === text) { field.value = ""; } }
    }).catch(function () { schedule(); });
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    send(form, true);
  });

  // A button of a card sends its fixed answer; what is typed stays (ADR 0049).
  document.addEventListener("submit", function (event) {
    var target = event.target;
    if (!target || !target.hasAttribute || !target.hasAttribute("data-as-reply")) { return; }
    event.preventDefault();
    send(target, false);
  });

  // Enter sends, Shift+Enter starts a new line.
  field.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  // An example sentence goes into the field; nothing is sent (F-ASS-05).
  document.addEventListener("click", function (event) {
    var button = event.target.closest ? event.target.closest("[data-as-example]") : null;
    if (!button) { return; }
    field.value = button.getAttribute("data-as-example");
    field.focus();
  });

  // New lines come at once over the window's event stream (ASS-42-A2): it names
  // the number of a new line and the window redraws. A stream ends after a
  // while or with the sign-in; the next one starts after the newest line shown.
  // Without the stream the window still asks at its interval.
  var chat = document.querySelector("[data-as-live]");
  function listen() {
    if (!chat || !window.EventSource) { return; }
    var box = current();
    var after = box ? box.getAttribute("data-as-last") || "0" : "0";
    var live = new EventSource(chat.getAttribute("data-as-live") + "?after=" + encodeURIComponent(after));
    live.addEventListener("line", function () { poll(); });
    live.addEventListener("end", function (event) {
      live.close();
      // A sign-in that ended shows itself at the next redraw; the stream waits for it.
      window.setTimeout(listen, event.data === "session" ? 20000 : 500);
    });
  }

  toEnd(current());
  schedule();
  listen();
}());
