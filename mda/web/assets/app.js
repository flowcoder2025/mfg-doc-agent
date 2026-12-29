// Without this script every page is shown below the other and all forms work.

// Page images: one page at a time, and zoom.
(function () {
  "use strict";
  const viewer = document.querySelector("[data-viewer]");
  if (!viewer) { return; }
  const pages = Array.from(viewer.querySelectorAll("[data-page]"));
  const box = viewer.querySelector(".pages");
  const position = viewer.querySelector("[data-position]");
  if (pages.length === 0) { return; }
  let shown = 0;
  let zoom = 1;

  function show(index) {
    shown = Math.min(Math.max(index, 0), pages.length - 1);
    pages.forEach(function (page, at) { page.hidden = at !== shown; });
    position.textContent = (shown + 1) + " / " + pages.length + "쪽";
    box.scrollTop = 0;
  }

  viewer.querySelectorAll("[data-step]").forEach(function (button) {
    button.addEventListener("click", function () { show(shown + Number(button.dataset.step)); });
  });
  viewer.querySelectorAll("[data-zoom]").forEach(function (button) {
    button.addEventListener("click", function () {
      box.classList.remove("zoom-" + zoom);
      zoom = Math.min(Math.max(zoom + Number(button.dataset.zoom), 1), 4);
      box.classList.add("zoom-" + zoom);
    });
  });
  document.querySelectorAll('a[href^="#page-"]').forEach(function (link) {
    link.addEventListener("click", function () {
      const index = pages.findIndex(function (page) { return "#" + page.id === link.hash; });
      if (index >= 0) { show(index); }
    });
  });
  viewer.querySelector("[data-tools]").hidden = false;
  show(0);
})();

// The approval waits while another form holds a value that was not sent: approving would drop
// it without a word. The first value is the one in the HTML, not the one at load: a browser
// may fill a form in again by itself. The other buttons are never stopped.
(function () {
  "use strict";
  const approve = document.querySelector("#approve form");
  const notice = document.querySelector("[data-unsent]");
  if (!approve || !notice) { return; }
  const names = notice.querySelector("[data-unsent-names]");
  const send = notice.querySelector("[data-unsent-send]");
  const undo = notice.querySelector("[data-unsent-undo]");
  const fields = Array.from(document.querySelectorAll(
    '.items [name="value"], .items [name="qty"], .items [name="doc_type"], #hold [name="reason"]'
  ));

  function firstValue(field) {
    if (field.tagName !== "SELECT") { return field.defaultValue; }
    const options = Array.from(field.options);
    const chosen = options.filter(function (option) { return option.defaultSelected; });
    return (chosen.pop() || options[0]).value;
  }

  // An empty reason of a hold holds no text to lose; an emptied correction is one.
  function unsent() {
    return fields.filter(function (field) {
      if (field.closest("#hold") && field.value.trim() === "") { return false; }
      return field.value !== firstValue(field);
    });
  }

  function nameOf(field) {
    const line = field.closest("[data-line]");
    return (line ? "줄 " + line.dataset.line + " " : "") + field.getAttribute("aria-label");
  }

  function show(element, shown) {
    if (element.hidden === shown) { element.hidden = !shown; }
  }

  // The reason of a hold is to be taken back, not sent: a hold cannot be undone.
  function tell(left) {
    const holding = left.filter(function (field) { return field.closest("#hold"); });
    // Written only when it differs: a screen reader reads every write out.
    const text = left.map(nameOf).join(", ");
    if (names.textContent !== text) { names.textContent = text; }
    show(send, left.length > holding.length);
    show(undo, holding.length > 0);
    show(notice, left.length > 0);
  }

  approve.addEventListener("submit", function (event) {
    const left = unsent();
    tell(left);
    if (left.length === 0) { return; }
    event.preventDefault();
    left[0].focus({ preventScroll: true });
    left[0].scrollIntoView({ block: "center" });
  });
  ["input", "change"].forEach(function (kind) {
    document.addEventListener(kind, function () { if (!notice.hidden) { tell(unsent()); } });
  });
})();
