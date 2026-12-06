"use strict";

// Loaded in <head>, before the page is drawn.
const root = document.documentElement;
const darkPreferred = window.matchMedia("(prefers-color-scheme: dark)");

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
  root.dataset.theme = shownScheme() === "dark" ? "light" : "dark";
  showPressed();
};

document.addEventListener("DOMContentLoaded", () => {
  showPressed();
  for (const toggle of document.querySelectorAll("[data-theme-toggle]")) {
    toggle.addEventListener("click", switchScheme);
  }
});
