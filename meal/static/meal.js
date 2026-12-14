// Native selects work in mobile WebViews; show free-text only for custom choices.
document.querySelectorAll("select[data-custom]").forEach(function (select) {
  const target = document.getElementById(select.dataset.custom);
  if (!target) return;
  const field = target.querySelector("input");
  function sync() {
    const custom = select.value === "__custom__" || select.value.endsWith("|__custom__");
    target.hidden = !custom;
    if (field) { field.disabled = !custom; field.required = custom; }
  }
  select.addEventListener("change", sync);
  sync();
});

// Extra staple rows are revealed one at a time, not a wall of empty fields.
const addStaple = document.getElementById("add-staple");
if (addStaple) {
  const rows = Array.from(document.querySelectorAll("#extra-staples [data-staple-row]"));
  rows.forEach(row => { if (!row.querySelector("select").value) row.hidden = true; });
  function updateAdd() { addStaple.hidden = !rows.some(row => row.hidden); }
  addStaple.addEventListener("click", () => { const row = rows.find(row => row.hidden); if (row) { row.hidden = false; row.querySelector("select").focus(); } updateAdd(); });
  updateAdd();
}
