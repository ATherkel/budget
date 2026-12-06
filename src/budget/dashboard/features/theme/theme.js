"use strict";

// Loaded in <head>, before the page is drawn.
const darkPreferred = window.matchMedia("(prefers-color-scheme: dark)");

const showPressed = () => {
  const dark = darkPreferred.matches;
  for (const toggle of document.querySelectorAll("[data-theme-toggle]")) {
    toggle.setAttribute("aria-pressed", String(dark));
  }
};

document.addEventListener("DOMContentLoaded", showPressed);
