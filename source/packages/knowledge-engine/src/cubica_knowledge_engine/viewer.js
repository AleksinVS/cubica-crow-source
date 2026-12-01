/* Reuse the native header form for local lexical search. Native note links remain the destination. */
const form = document.querySelector("#ask");
const query = form.querySelector("#q");
query.placeholder = "Search notes…";
query.setAttribute("aria-label", "Search notes");
form.querySelector("button").textContent = "Search";
document.querySelector(".brand small").textContent = "ENGINEERING WIKI · READ ONLY";

const results = document.createElement("dialog");
results.id = "viewer-results";
results.setAttribute("aria-labelledby", "viewer-results-title");
results.innerHTML = `<h3 id="viewer-results-title">Search results</h3>
  <p role="status"></p><ul></ul>
  <div class="actions"><button type="button" class="btn ghost">Close</button></div>`;
document.body.append(results);

const status = results.querySelector("[role=status]");
const list = results.querySelector("ul");
results.querySelector("button").addEventListener("click", () => results.close());
let latestSearch = 0;

window.addEventListener("submit", async (event) => {
  if (event.target !== form) return;
  event.preventDefault();
  event.stopImmediatePropagation();

  const term = query.value.trim();
  if (!term) return;
  const search = ++latestSearch;
  status.textContent = "Searching…";
  list.replaceChildren();
  if (!results.open) results.showModal();

  try {
    const url = "/search?" + new URLSearchParams({ q: term });
    const response = await fetch(url);
    if (!response.ok) throw new Error("Search is temporarily unavailable.");
    const { hits } = await response.json();
    if (search !== latestSearch) return;

    for (const hit of hits) {
      const row = document.createElement("li");
      const link = document.createElement("a");
      link.href = "#/note/" + encodeURIComponent(hit.path);
      link.textContent = hit.title;
      link.addEventListener("click", () => results.close());
      row.append(link);
      if (hit.summary) {
        const summary = document.createElement("p");
        summary.textContent = hit.summary;
        row.append(summary);
      }
      list.append(row);
    }
    status.textContent = hits.length ? "" : "No matching notes.";
  } catch {
    if (search === latestSearch) status.textContent = "Search is temporarily unavailable.";
  }
}, { capture: true });

window.addEventListener("drop", (event) => {
  event.preventDefault();
  event.stopImmediatePropagation();
}, { capture: true });

// Keep the native client out of views that only make sense for the writer.
function redirectWriterView() {
  if (/^#\/(ask|settings|memory|areas)$/.test(location.hash)) {
    history.replaceState(null, "", "#/");
  }
}
redirectWriterView();
window.addEventListener("hashchange", redirectWriterView, { capture: true });
