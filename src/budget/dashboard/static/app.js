"use strict";

const overview = document.getElementById("overview");
if (overview !== null) {
  const canonicalUrl = overview.dataset.canonicalUrl;
  if (canonicalUrl !== undefined) {
    history.replaceState(history.state, "", canonicalUrl);
  }
}

const selection = document.getElementById("selection");
const reportRegion = document.getElementById("report-region");

if (selection !== null && reportRegion !== null) {
  let activeGeneration = 0;
  const generations = new WeakMap();

  const showLoading = () => {
    const status = document.createElement("div");
    status.className = "report-state report-state--loading";
    status.setAttribute("role", "status");
    status.textContent = "Henter rapporten…";
    reportRegion.replaceChildren(status);
    reportRegion.setAttribute("aria-busy", "true");
  };

  const showFailure = () => {
    const failure = document.createElement("div");
    failure.id = "report-failure";
    failure.className = "report-state report-state--error";
    failure.setAttribute("role", "alert");

    const title = document.createElement("h2");
    title.textContent = "Rapporten kunne ikke hentes.";
    const explanation = document.createElement("p");
    explanation.textContent =
      "De viste tal er ikke opdateret. Kontrollér forbindelsen, og prøv igen.";
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "button button--secondary";
    retry.textContent = "Prøv igen";
    retry.addEventListener("click", () => htmx.trigger(selection, "change"));

    failure.append(title, explanation, retry);
    reportRegion.replaceChildren(failure);
    reportRegion.setAttribute("aria-busy", "false");
  };

  const generationFor = (event) => {
    const xhr = event.detail.xhr;
    return xhr === undefined ? undefined : generations.get(xhr);
  };

  // A shortcut link names its selection in its address. With scripts, tick
  // those boxes and fetch the report as a checkbox change would.
  selection.addEventListener("click", (event) => {
    const shortcut = event.target.closest("a[data-account-shortcut]");
    // A click meant for a new tab or window keeps this page as it is.
    const plainClick =
      event.button === 0 &&
      !(event.ctrlKey || event.metaKey || event.shiftKey || event.altKey);
    if (shortcut === null || !plainClick) {
      return;
    }
    event.preventDefault();
    const wanted = new URL(shortcut.href).searchParams.getAll("account");
    for (const box of selection.querySelectorAll('input[name="account"]')) {
      box.checked = wanted.includes(box.value);
    }
    htmx.trigger(selection, "change");
  });

  // The shortcuts sit outside the swapped report, so their addresses follow
  // the months and mode by hand: one opened in a new tab shows this page's.
  // The month picker names one month: a range of that month alone.
  const shortcutParameters = {
    month: ["first_month", "last_month"],
    mode: ["mode"],
  };
  selection.addEventListener("change", (event) => {
    const names = shortcutParameters[event.target.name];
    if (names === undefined) {
      return;
    }
    for (const shortcut of selection.querySelectorAll("a[data-account-shortcut]")) {
      const address = new URL(shortcut.href);
      for (const name of names) {
        address.searchParams.set(name, event.target.value);
      }
      shortcut.href = address.pathname + address.search;
    }
  });

  document.body.addEventListener("htmx:beforeRequest", (event) => {
    if (event.detail.elt !== selection && event.detail.target !== reportRegion) {
      return;
    }
    activeGeneration += 1;
    if (event.detail.xhr !== undefined) {
      generations.set(event.detail.xhr, activeGeneration);
    }
    showLoading();
  });

  document.body.addEventListener("htmx:sendError", (event) => {
    if (generationFor(event) === activeGeneration) {
      showFailure();
    }
  });

  document.body.addEventListener("htmx:responseError", (event) => {
    if (generationFor(event) === activeGeneration) {
      showFailure();
    }
  });

  document.body.addEventListener("htmx:afterSwap", (event) => {
    if (generationFor(event) === activeGeneration) {
      reportRegion.setAttribute("aria-busy", "false");
    }
  });
}
