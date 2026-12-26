// Print-view helpers (kept external because the CSP forbids inline scripts).
(function () {
  var btn = document.getElementById("btn-print");
  if (btn) btn.addEventListener("click", function () { window.print(); });
  var back = document.getElementById("btn-back");
  if (back && window.opener) {
    back.addEventListener("click", function (e) { e.preventDefault(); window.close(); });
  }
  if (window.self !== window.top) {
    document.documentElement.classList.add("embedded");
  }
})();
