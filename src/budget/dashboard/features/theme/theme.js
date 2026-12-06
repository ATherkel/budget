"use strict";

// Loaded in <head>, before the page is drawn. The block keeps these names out
// of the scope every page script shares.
{
  const root = document.documentElement;
  const darkPreferred = window.matchMedia("(prefers-color-scheme: dark)");
  const SAVED = "theme";

  // Storage can be switched off; the toggle then lasts for this page only.
  const savedScheme = () => {
    try {
      return localStorage.getItem(SAVED);
    } catch {
      return null;
    }
  };

  // Each press saves the scheme it shows, even when that is the system's own,
  // so a later change of system scheme no longer moves the page.
  const saveScheme = (scheme) => {
    try {
      localStorage.setItem(SAVED, scheme);
    } catch {
      // Not kept beyond this page.
    }
  };

  const saved = savedScheme();
  if (saved === "light" || saved === "dark") {
    root.dataset.theme = saved;
  }

  // The scheme on screen: the one chosen on the page, else the system's.
  const shownScheme = () =>
    root.dataset.theme ?? (darkPreferred.matches ? "dark" : "light");

  const showPressed = () => {
    const dark = shownScheme() === "dark";
    for (const toggle of document.querySelectorAll("[data-theme-toggle]")) {
      toggle.setAttribute("aria-pressed", String(dark));
    }
  };

  const switchScheme = () => {
    const next = shownScheme() === "dark" ? "light" : "dark";
    root.dataset.theme = next;
    saveScheme(next);
    showPressed();
  };

  darkPreferred.addEventListener("change", showPressed);

  document.addEventListener("DOMContentLoaded", () => {
    showPressed();
    for (const toggle of document.querySelectorAll("[data-theme-toggle]")) {
      toggle.addEventListener("click", switchScheme);
    }
  });
}
