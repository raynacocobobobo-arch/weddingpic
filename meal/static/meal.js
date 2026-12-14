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

// Show only the selected meal/form, with both statuses visible in the tabs.
document.querySelectorAll("[data-tabs]").forEach(group => {
 const panels=Array.from(document.querySelectorAll("[data-tab-panel]")).filter(p=>p.dataset.tabPanel===group.dataset.tabs);
 const buttons=Array.from(group.querySelectorAll("[data-tab]"));
 function select(key){panels.forEach(p=>p.hidden=p.dataset.key!==key);buttons.forEach(b=>{b.classList.toggle("active",b.dataset.tab===key);b.setAttribute("aria-pressed",String(b.dataset.tab===key));});}
 buttons.forEach(b=>b.addEventListener("click",()=>select(b.dataset.tab)));if(buttons.length)select(buttons[0].dataset.tab);
});
document.addEventListener("click",e=>{
 const add=e.target.closest("[data-add]");if(add){const key=add.dataset.add;const target=document.querySelector('[data-entries="'+key+'"]');const tpl=document.getElementById(key+"-template");if(target&&tpl&&target.children.length<30){target.appendChild(tpl.content.cloneNode(true));target.lastElementChild.querySelector("input,select")?.focus();}return;}
 const remove=e.target.closest("[data-remove]");if(remove){const row=remove.closest("[data-entry-row]");if(row)row.remove();return;}
 const all=e.target.closest("[data-all]");if(all){const row=all.closest("[data-entry-row]");const select=row.querySelector("select[name=item]");const q=select.options[select.selectedIndex]?.dataset.quantity;if(q)row.querySelector("input[name=qty]").value=q;return;}
 const toggle=e.target.closest("[data-toggle]");if(toggle){e.preventDefault();const target=document.getElementById(toggle.dataset.toggle);if(target)target.open=!target.open;}
});
const search=document.getElementById("stock-search");if(search)search.addEventListener("input",()=>document.querySelectorAll("[data-name]").forEach(row=>row.hidden=!row.dataset.name.toLowerCase().includes(search.value.toLowerCase())));

function purchaseSum(){const area=document.querySelector('[data-entries="purchase"]');if(!area)return 0;let cents=0;area.querySelectorAll('input[name=amount]').forEach(x=>{const n=Number(x.value);if(Number.isFinite(n)&&n>=0)cents+=Math.round(n*100)});const out=document.getElementById("purchase-sum");if(out)out.textContent="¥"+(cents/100).toFixed(2);return cents;}
document.addEventListener("input",e=>{if(e.target.matches('input[name=amount]'))purchaseSum()});
document.addEventListener("change",e=>{if(!e.target.matches("[data-purchase-item]"))return;const row=e.target.closest("[data-entry-row]");const custom=row.querySelector("[data-purchase-custom]");custom.hidden=e.target.value!=="__custom__";if(custom.hidden)custom.querySelector("input").value="";const unit=e.target.options[e.target.selectedIndex]?.dataset.unit;if(unit)row.querySelector("select[name=unit]").value=unit;});
document.addEventListener("click",e=>{if(e.target.closest("[data-remove]"))purchaseSum();if(e.target.closest("#fill-total")){const input=e.target.closest("form").querySelector('input[name=total]');input.value=(purchaseSum()/100).toFixed(2);}});
