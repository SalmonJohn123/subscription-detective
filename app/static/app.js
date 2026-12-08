// Category hint on the subscription form.
// While the user types a name, ask the server which category it probably is
// (GET /api/categories/suggest?name=...) and show it under the Category field.
// If the name is not a known service, wait a little longer and ask again with
// online=true, so the server looks it up on Wikidata (only the name is sent).
// Clicking the hint fills the field in. Nothing is changed without the user's click.
(function () {
  const nameInput = document.getElementById("sub-name");
  const categoryInput = document.getElementById("sub-category");
  const hint = document.getElementById("category-hint");
  if (!nameInput || !categoryInput || !hint) return;

  let timer = null;
  let onlineTimer = null;
  let lastQuery = "";

  async function fetchSuggestion(name, online) {
    const url = "/api/categories/suggest?name=" + encodeURIComponent(name) + (online ? "&online=true" : "");
    const response = await fetch(url);
    if (!response.ok) return null;
    const data = await response.json();
    return name === nameInput.value.trim() ? data : null;   // null: the user kept typing meanwhile
  }

  function show(data) {
    hint.replaceChildren();
    if (data.suggested && data.source === "yours") {
      hint.append("You used ", useCategory(data.suggested), " for this before (click to use)");
    } else if (data.suggested && data.source === "online") {
      hint.append("Wikidata: “" + data.description + "” → ", useCategory(data.suggested),
                  " (click to use)");
    } else if (data.suggested) {
      hint.append("Looks like ", useCategory(data.suggested), " (click to use)");
    } else if (data.candidates.length > 1) {
      // e.g. "Amazon" -> Amazon Prime (Shopping), Amazon Music (Music), ...
      hint.append("Did you mean: ");
      data.candidates.slice(0, 4).forEach((c, i) => {
        if (i > 0) hint.append(", ");
        hint.append(c.service + " → ", useCategory(c.category));
      });
    } else if (data.description) {
      hint.append("Wikidata: “" + data.description + "” (no matching category; pick one)");
    } else {
      return false;
    }
    return true;
  }

  function useCategory(category) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "link-button";
    button.textContent = category;
    button.addEventListener("click", () => {
      categoryInput.value = category;
      hint.textContent = "";
    });
    return button;
  }

  async function lookUpOnline(name) {
    hint.textContent = "Not a service we know. Looking it up online…";
    try {
      const data = await fetchSuggestion(name, true);
      if (data && !show(data)) hint.textContent = "";
    } catch (error) {
      if (name === nameInput.value.trim()) hint.textContent = "";
    }
  }

  async function suggest() {
    const name = nameInput.value.trim();
    if (name === lastQuery) return;
    lastQuery = name;
    hint.textContent = "";
    if (name.length < 2) return;

    try {
      const data = await fetchSuggestion(name, false);
      if (!data || show(data) || name.length < 3) return;
      // Unknown here: once typing has paused a little longer, ask the internet
      onlineTimer = setTimeout(() => lookUpOnline(name), 600);
    } catch (error) {
      // The hint is optional: ignore network errors
    }
  }

  nameInput.addEventListener("input", () => {
    clearTimeout(timer);
    clearTimeout(onlineTimer);
    timer = setTimeout(suggest, 250);     // wait until typing pauses
  });
  suggest();                              // also when the edit page opens
})();

// Tooltips for the column chart on the dashboard.
// Each month has an invisible full-height target (rect.hit) carrying its values
// in data- attributes; on hover or keyboard focus we show them in a small box.
// Values are inserted with textContent, never as HTML.
(function () {
  document.querySelectorAll(".chart").forEach((figure) => {
    const tooltip = figure.querySelector(".chart-tooltip");
    const svg = figure.querySelector("svg");
    if (!tooltip || !svg) return;

    function show(target) {
      tooltip.replaceChildren();
      const value = document.createElement("strong");
      value.textContent = target.dataset.value;
      const label = document.createElement("span");
      label.className = "muted";
      label.textContent = target.dataset.label;
      tooltip.append(value, label);
      if (target.dataset.note) {
        const note = document.createElement("span");
        note.textContent = target.dataset.note;
        tooltip.append(note);
      }
      const box = target.getBoundingClientRect();
      const frame = figure.getBoundingClientRect();
      tooltip.style.left = box.left - frame.left + box.width / 2 + "px";
      tooltip.style.top = svg.getBoundingClientRect().top - frame.top + 2 + "px";
      tooltip.hidden = false;
    }
    function hide() { tooltip.hidden = true; }

    figure.querySelectorAll(".hit").forEach((target) => {
      target.addEventListener("pointerenter", () => show(target));
      target.addEventListener("focus", () => show(target));
      target.addEventListener("pointerleave", hide);
      target.addEventListener("blur", hide);
    });
  });
})();

// Scan page: point the "Create one" link at the chosen provider's app-password page
(function () {
  const select = document.getElementById("scan-provider");
  const link = document.getElementById("app-password-help");
  if (!select || !link) return;
  select.addEventListener("change", () => {
    link.href = select.selectedOptions[0].dataset.help;
  });
})();
