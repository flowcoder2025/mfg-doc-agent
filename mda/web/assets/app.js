// Page images: one page at a time, and zoom. Without this script every page is shown below
// the other and all forms work.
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
