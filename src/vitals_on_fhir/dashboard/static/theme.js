/* SPDX-License-Identifier: AGPL-3.0-or-later */

/*
 * Colour theme: light or dark.
 *
 * Loaded in <head> so a saved choice applies before the page is drawn (no
 * flash of the other theme). Without a saved choice the page follows the
 * system setting through the prefers-color-scheme rule in style.css. The
 * switch in the top bar names the theme it changes to ("Dark" while the page
 * is light). Choosing a theme stores only its name ("light" or "dark") in
 * localStorage; nothing else is stored.
 */

(function () {
  "use strict";

  var STORAGE_KEY = "vof-theme";
  var root = document.documentElement;
  var systemDark = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  var toggles = [];

  function savedTheme() {
    try {
      var value = window.localStorage.getItem(STORAGE_KEY);
      return value === "light" || value === "dark" ? value : null;
    } catch (err) {
      return null; // storage blocked: follow the system
    }
  }

  function currentTheme() {
    return root.getAttribute("data-theme") || (systemDark && systemDark.matches ? "dark" : "light");
  }

  // Label each switch with the theme it changes to; style.css shows its icon.
  function showCurrent() {
    var theme = currentTheme();
    var next = theme === "dark" ? "light" : "dark";
    toggles.forEach(function (toggle) {
      toggle.setAttribute("data-current", theme);
      toggle.setAttribute("aria-label", "Switch to the " + next + " theme");
      var label = toggle.querySelector(".theme-label");
      if (label) {
        label.textContent = next === "dark" ? "Dark" : "Light";
      }
    });
  }

  function choose(theme) {
    try {
      window.localStorage.setItem(STORAGE_KEY, theme);
    } catch (err) {
      /* storage blocked: the choice lasts until the page is reloaded */
    }
    root.setAttribute("data-theme", theme);
    showCurrent();
  }

  // Apply a saved choice now, before the body is drawn.
  var saved = savedTheme();
  if (saved) {
    root.setAttribute("data-theme", saved);
  }

  function init() {
    toggles = Array.prototype.slice.call(document.querySelectorAll("[data-theme-toggle]"));
    toggles.forEach(function (toggle) {
      toggle.addEventListener("click", function () {
        choose(currentTheme() === "dark" ? "light" : "dark");
      });
    });
    showCurrent();
    // With no saved choice, keep the switch in step with the system setting.
    if (systemDark && systemDark.addEventListener) {
      systemDark.addEventListener("change", showCurrent);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
