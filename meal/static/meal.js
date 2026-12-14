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
