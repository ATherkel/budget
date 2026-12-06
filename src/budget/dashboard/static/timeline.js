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

  // Mark the months from `low` through `high` as chosen.
  const markRange = (low, high) => {
    buttons.forEach((button, index) => {
      button.setAttribute("aria-pressed", String(low <= index && index <= high));
    });
  };

  // Mark the months from "Fra" through "Til" as chosen.
  const mark = () => {
    const values = months.map((month) => month.value);
    markRange(values.indexOf(first.value), values.indexOf(last.value));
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

  // Pressing a month and sliding off it sweeps a range: where the press began
  // is one end and where it is let go is the other. While sliding, the range
  // fills in and a label names the month under the pointer. Only letting go
  // writes the selects, so a sweep fetches one report.
  const probe = document.createElement("span");
  probe.className = "timeline-probe";
  probe.hidden = true;
  timeline.append(probe);

  const indexAt = (x) => {
    const index = buttons.findIndex((b) => x < b.getBoundingClientRect().right);
    return index === -1 ? buttons.length - 1 : index;
  };

  let press = null;
  timeline.addEventListener("pointerdown", (event) => {
    const start = buttons.indexOf(event.target);
    press = start === -1 ? null : { start, end: start, swept: false };
  });
  document.addEventListener("pointermove", (event) => {
    if (press === null) {
      return;
    }
    press.end = indexAt(event.clientX);
    press.swept ||= press.end !== press.start;
    if (press.swept) {
      probe.textContent = months[press.end].label;
      probe.hidden = false;
      markRange(Math.min(press.start, press.end), Math.max(press.start, press.end));
    }
  });
  document.addEventListener("pointerup", () => {
    if (press?.swept) {
      anchor = null;
      choose(Math.min(press.start, press.end), Math.max(press.start, press.end));
    }
    probe.hidden = true;
  });

  buttons.forEach((button, index) => {
    button.addEventListener("click", (event) => {
      // A pointer click that ends a sweep is not a tap; Enter's click is.
      if (event.detail === 0 || !press?.swept) {
        tap(index);
      }
    });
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
