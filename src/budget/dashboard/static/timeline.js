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

  // A year label over the first month and over each January, spanning at
  // most six months and never past the line's end or into the next year.
  const startsYear = (index) => index === 0 || months[index].value.endsWith("-01");
  const yearSpan = (index) => {
    let span = 1;
    while (span < 6 && index + span < months.length && !startsYear(index + span)) {
      span += 1;
    }
    return span;
  };

  months.forEach((month, index) => {
    if (startsYear(index)) {
      const year = document.createElement("span");
      year.className = "timeline-year";
      year.textContent = month.value.slice(0, 4);
      year.style.gridColumn = `${index + 1} / span ${yearSpan(index)}`;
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

  // A handle under each end of the range, to drag that end.
  const handles = ["Start på perioden", "Slut på perioden"].map((name) => {
    const handle = document.createElement("span");
    handle.className = "timeline-handle";
    handle.setAttribute("role", "slider");
    handle.setAttribute("aria-label", name);
    handle.setAttribute("aria-valuemin", "0");
    handle.setAttribute("aria-valuemax", String(months.length - 1));
    timeline.append(handle);
    return handle;
  });

  // Show the months from `low` through `high` as chosen, a handle under each end.
  const markRange = (low, high) => {
    buttons.forEach((button, index) => {
      button.setAttribute("aria-pressed", String(low <= index && index <= high));
    });
    [low, high].forEach((index, end) => {
      handles[end].style.gridColumn = String(index + 1);
      handles[end].setAttribute("aria-valuenow", String(index));
      handles[end].setAttribute("aria-valuetext", months[index].label);
    });
  };

  // The range "Fra" through "Til" name, as month positions.
  const chosen = () => {
    const values = months.map((month) => month.value);
    return [values.indexOf(first.value), values.indexOf(last.value)];
  };

  const mark = () => markRange(...chosen());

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
  // is one end and where it is let go is the other. Dragging a handle sweeps
  // from the other end. While sliding, the range fills in and a label names
  // the month under the pointer. Only letting go writes the selects, so a
  // sweep fetches one report.
  const probe = document.createElement("span");
  probe.className = "timeline-probe";
  probe.hidden = true;
  timeline.append(probe);

  const indexAt = (x) => {
    const index = buttons.findIndex((b) => x < b.getBoundingClientRect().right);
    return index === -1 ? buttons.length - 1 : index;
  };

  const pressAt = (target) => {
    const end = handles.indexOf(target);
    if (end !== -1) {
      const range = chosen();
      return { fixed: range[1 - end], moving: range[end], swept: true };
    }
    const start = buttons.indexOf(target);
    return start === -1 ? null : { fixed: start, moving: start, swept: false };
  };
  const swept = () => [
    Math.min(press.fixed, press.moving),
    Math.max(press.fixed, press.moving),
  ];

  let press = null;
  timeline.addEventListener("pointerdown", (event) => {
    press = pressAt(event.target);
  });
  document.addEventListener("pointermove", (event) => {
    if (press === null) {
      return;
    }
    press.moving = indexAt(event.clientX);
    press.swept ||= press.moving !== press.fixed;
    if (press.swept) {
      probe.textContent = months[press.moving].label;
      probe.hidden = false;
      markRange(...swept());
    }
  });
  // Letting go ends the press; the click that may follow it asks
  // `endedSweep` whether it was a tap.
  let endedSweep = false;
  document.addEventListener("pointerup", () => {
    endedSweep = press?.swept ?? false;
    if (endedSweep) {
      anchor = null;
      choose(...swept());
    }
    press = null;
    probe.hidden = true;
  });
  // A press the browser takes over, such as for scrolling, chooses nothing.
  document.addEventListener("pointercancel", () => {
    press = null;
    probe.hidden = true;
    mark();
  });

  // An arrow key on a focused handle moves its end by one month.
  const steps = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1 };
  handles.forEach((handle, end) => {
    handle.tabIndex = 0;
    handle.addEventListener("keydown", (event) => {
      const step = steps[event.key];
      if (step === undefined) {
        return;
      }
      event.preventDefault();
      const range = chosen();
      range[end] = Math.min(months.length - 1, Math.max(0, range[end] + step));
      anchor = null;
      choose(Math.min(...range), Math.max(...range));
    });
  });

  buttons.forEach((button, index) => {
    button.addEventListener("click", (event) => {
      // A pointer click that ends a sweep is not a tap; Enter's click is.
      if (event.detail === 0 || !endedSweep) {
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
