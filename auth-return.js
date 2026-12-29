/**
 * Shared, same-site return destination for sign-in and account creation.
 */
(function (global) {
  "use strict";

  function safeNext(value) {
    if (typeof value !== "string" || !value) return "";
    if (/[\u0000-\u0020\u007f\\]/.test(value)) return "";
    if (value.slice(0, 2) === "//") return "";
    var path = value.split(/[?#]/)[0];
    if (path.indexOf(":") !== -1) return "";
    try {
      var resolved = new URL(value, global.location.href);
      if (resolved.origin !== global.location.origin) return "";
      if (resolved.protocol !== "http:" && resolved.protocol !== "https:") return "";
      var name = resolved.pathname.split("/").pop().replace(/\.html$/i, "");
      if (name === "login" || name === "signup" || name === "directory") return "";
      return value;
    } catch (e) {
      return "";
    }
  }

  function getNext() {
    return safeNext(new URLSearchParams(global.location.search).get("next"));
  }

  function withNext(href, next) {
    next = safeNext(next);
    if (!next) return href;
    return href + (href.indexOf("?") === -1 ? "?" : "&") + "next=" + encodeURIComponent(next);
  }

  global.NovaraReturn = { safeNext: safeNext, getNext: getNext, withNext: withNext };

  var next = getNext();
  if (next) {
    document.querySelectorAll("a[href]").forEach(function (link) {
      var href = link.getAttribute("href");
      if (/^(login\.html|directory\.html|signup\.html)(\?|$)/.test(href)) {
        link.setAttribute("href", withNext(href, next));
      }
    });
  }
})(window);
