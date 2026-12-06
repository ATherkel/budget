"use strict";

// With scripts, "Fra" and "Til" become one line of every selectable month.
// The selects stay in the form, hidden, and the timeline writes them, so the
// address and the server read the range as they do without scripts.
const firstSelect = document.getElementById("first_month");
const lastSelect = document.getElementById("last_month");

const buildTimeline = (first, last) => {
  const months = Array.from(first.options, (option) => ({
    value: option.value,
    label: option.textContent.trim(),
  }));
  const timeline = document.createElement("div");
  timeline.className = "timeline";
  timeline.setAttribute("role", "group");
  timeline.setAttribute("aria-label", "Periode");
  timeline.style.gridTemplateColumns = `repeat(${months.length}, minmax(0, 1fr))`;

  months.forEach((month, index) => {
    if (month.value.endsWith("-01")) {
      const year = document.createElement("span");
      year.className = "timeline-year";
      year.textContent = month.value.slice(0, 4);
      year.style.gridColumn = `${index + 1} / span 6`;
      timeline.append(year);
    }
    const button = document.createElement("button");
    button.type = "button";
    button.className = "timeline-month";
    button.setAttribute("aria-label", month.label);
    button.style.gridColumn = String(index + 1);
    timeline.append(button);
  });

  const buttons = Array.from(timeline.querySelectorAll(".timeline-month"));

  // Mark the months from "Fra" through "Til" as chosen.
  const mark = () => {
    buttons.forEach((button, index) => {
      const value = months[index].value;
      const chosen = first.value <= value && value <= last.value;
      button.setAttribute("aria-pressed", String(chosen));
    });
  };

  // Write the range into the selects and send the change the form listens for.
  const choose = (firstIndex, lastIndex) => {
    first.value = months[firstIndex].value;
    last.value = months[lastIndex].value;
    for (const control of [first, last]) {
      control.dispatchEvent(new Event("change", { bubbles: true }));
    }
    mark();
  };

  // A first tap picks one month and waits; a second stretches the range from
  // it, in either direction; the tap after that starts over.
  let anchor = null;
  const tap = (index) => {
    if (anchor === null) {
      anchor = index;
      choose(index, index);
    } else {
      choose(Math.min(anchor, index), Math.max(anchor, index));
      anchor = null;
    }
  };

  buttons.forEach((button, index) => {
    button.addEventListener("click", () => tap(index));
  });
  mark();

  for (const control of [first, last]) {
    control.hidden = true;
    first.form.querySelector(`label[for="${control.id}"]`).hidden = true;
  }
  first.before(timeline);
};

if (firstSelect !== null && lastSelect !== null) {
  buildTimeline(firstSelect, lastSelect);
}
