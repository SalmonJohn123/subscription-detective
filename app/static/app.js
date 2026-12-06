// Category hint on the subscription form.
// While the user types a name, ask the server which category it probably is
// (GET /api/categories/suggest?name=...) and show it under the Category field.
// Clicking the hint fills the field in. Nothing is changed without the user's click.
(function () {
  const nameInput = document.getElementById("sub-name");
  const categoryInput = document.getElementById("sub-category");
  const hint = document.getElementById("category-hint");
  if (!nameInput || !categoryInput || !hint) return;

  let timer = null;
  let lastQuery = "";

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

  async function suggest() {
    const name = nameInput.value.trim();
    if (name === lastQuery) return;
    lastQuery = name;
    hint.textContent = "";
    if (name.length < 2) return;

    try {
      const response = await fetch("/api/categories/suggest?name=" + encodeURIComponent(name));
      if (!response.ok) return;
      const data = await response.json();
      if (name !== nameInput.value.trim()) return;   // the user kept typing meanwhile

      if (data.suggested) {
        hint.append("Looks like ", useCategory(data.suggested), " (click to use)");
      } else if (data.candidates.length > 1) {
        // e.g. "Amazon" -> Amazon Prime (Shopping), Amazon Music (Music), ...
        hint.append("Did you mean: ");
        data.candidates.slice(0, 4).forEach((c, i) => {
          if (i > 0) hint.append(", ");
          hint.append(c.service + " → ", useCategory(c.category));
        });
      }
    } catch (error) {
      // The hint is optional: ignore network errors
    }
  }

  nameInput.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(suggest, 250);     // wait until typing pauses
  });
  suggest();                              // also when the edit page opens
})();
