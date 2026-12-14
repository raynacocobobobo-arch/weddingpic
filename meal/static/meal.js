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
 buttons.forEach(b=>b.addEventListener("click",()=>select(b.dataset.tab)));if(buttons.length)select(buttons.some(b=>b.dataset.tab===group.dataset.active)?group.dataset.active:buttons[0].dataset.tab);
});
document.addEventListener("click",e=>{
 const add=e.target.closest("[data-add]");if(add){const key=add.dataset.add;const target=document.querySelector('[data-entries="'+key+'"]');const tpl=document.getElementById(key+"-template");if(target&&tpl&&target.children.length<30){target.appendChild(tpl.content.cloneNode(true));target.lastElementChild.querySelector("input,select")?.focus();}return;}
 const remove=e.target.closest("[data-remove]");if(remove){const row=remove.closest("[data-entry-row]");if(row)row.remove();return;}
 const all=e.target.closest("[data-all]");if(all){const row=all.closest("[data-entry-row]");const select=row.querySelector("select[name=item]");const q=Number(select.options[select.selectedIndex]?.dataset.quantity||0)+Number(row.querySelector("[name=buy_qty]")?.value||0);if(q>0)row.querySelector("input[name=qty]").value=Number(q.toFixed(3));return;}
 const toggle=e.target.closest("[data-toggle]");if(toggle){e.preventDefault();const target=document.getElementById(toggle.dataset.toggle);if(target){target.open=!target.open;if(target.open)target.scrollIntoView({block:"nearest"});}}
});
const search=document.getElementById("stock-search");if(search)search.addEventListener("input",()=>document.querySelectorAll("[data-name]").forEach(row=>row.hidden=!row.dataset.name.toLowerCase().includes(search.value.toLowerCase())));

function purchaseSum(){const area=document.querySelector('[data-entries="purchase"]');if(!area)return 0;let cents=0;area.querySelectorAll('input[name=amount]').forEach(x=>{const n=Number(x.value);if(Number.isFinite(n)&&n>=0)cents+=Math.round(n*100)});const out=document.getElementById("purchase-sum");if(out)out.textContent="¥"+(cents/100).toFixed(2);return cents;}
document.addEventListener("input",e=>{if(e.target.matches('input[name=amount]'))purchaseSum()});
document.addEventListener("change",e=>{if(!e.target.matches("[data-purchase-item]"))return;const row=e.target.closest("[data-entry-row]");const custom=row.querySelector("[data-purchase-custom]");custom.hidden=e.target.value!=="__custom__";if(custom.hidden)custom.querySelector("input").value="";const unit=e.target.options[e.target.selectedIndex]?.dataset.unit;if(unit)row.querySelector("select[name=unit]").value=unit;});
document.addEventListener("click",e=>{if(e.target.closest("[data-remove]"))purchaseSum();if(e.target.closest("#fill-total")){const input=e.target.closest("form").querySelector('input[name=total]');input.value=(purchaseSum()/100).toFixed(2);}});

/* V2.5: ingredient identity, quantity and live remaining stock are separate. */
function refreshUsage(){
 const groups=new Map();
 const rows=Array.from(document.querySelectorAll("[data-use-row]")).filter(r=>r.isConnected);
 const entries=rows.map(row=>{
   const sel=row.querySelector("[data-raw-select]"), opt=sel.options[sel.selectedIndex];
   const custom=sel.value==="__custom__", name=row.querySelector("[name=raw_name]"), u=row.querySelector("[name=raw_unit]");
   const key=custom?"custom:"+name.value.trim():sel.value;
   const unit=custom?u.value:(opt?.dataset.unit||"—");
   const q=Number(row.querySelector("[name=qty]").value)||0, buy=Number(row.querySelector("[name=buy_qty]").value)||0;
   const stock=Number(opt?.dataset.quantity)||0;
   row.querySelector("[data-raw-custom]").hidden=!custom;
   row.querySelector("[data-raw-unit]").textContent=unit;
   if(key){const old=groups.get(key)||{stock,used:0,buy:0};old.used+=q;old.buy+=buy;groups.set(key,old);}
   return {row,key,unit,stock,buy,q,custom,kind:opt?.dataset.kind};
 });
 const fmt=n=>Number(n.toFixed(3)).toString();
 for(const e of entries){
   const total=groups.get(e.key), balance=e.row.querySelector("[data-balance]"), panel=e.row.querySelector("[data-inline-buy]");
   const selected=!!e.key, remaining=total?total.stock+total.buy-total.used:0;
   balance.textContent=selected?"库存 "+fmt(e.stock)+e.unit+(total.buy?" + 补录 "+fmt(total.buy)+e.unit:"")+" · "+(remaining<0?"缺 "+fmt(-remaining):"剩余 "+fmt(remaining))+e.unit:"库存 — · 剩余 —";
   balance.classList.toggle("warn",selected&&remaining<0);
   const canBuy=selected&&(e.custom||e.kind==="raw");
   panel.hidden=!canBuy;
   if(!canBuy){panel.open=false;panel.querySelectorAll("input").forEach(x=>x.value="");}
   e.row.querySelector("[data-all]").disabled=!selected||e.stock+e.buy<=0;
 }
}
document.addEventListener("input",e=>{if(e.target.closest("[data-use-row]"))refreshUsage()});
document.addEventListener("change",e=>{if(e.target.closest("[data-use-row]"))refreshUsage();if(e.target.matches("[data-expense-type]")){const gas=e.target.closest("form").querySelector("[data-gas-months]");gas.hidden=e.target.value!=="gas";}});
document.addEventListener("click",e=>{if(e.target.closest("[data-add],[data-remove],[data-all]"))refreshUsage();});
refreshUsage();

document.addEventListener("change",e=>{
 if(e.target.matches("[data-recipe-select]")&&e.target.value)location.assign(e.target.value);
 if(e.target.matches("[data-raw-select]")){
  const row=e.target.closest("[data-use-row]");
  row.querySelectorAll("[name=buy_qty],[name=buy_amount]").forEach(x=>x.value="");
  row.querySelector("[data-inline-buy]").open=false;
  if(e.target.value!=="__custom__")row.querySelector("[name=raw_name]").value="";
  refreshUsage();
 }
});
document.addEventListener("click",e=>{if(e.target.closest("[data-back]"))history.back();});
document.querySelectorAll("form").forEach(form=>{
 if(!form.querySelector("[data-use-row]"))return;
 form.addEventListener("submit",e=>{
  const recipe=e.submitter?.value==="recipe", seen=new Map();
  let invalid=null,msg="";
  for(const row of form.querySelectorAll("[data-use-row]")){
   const sel=row.querySelector("[data-raw-select]"), opt=sel.options[sel.selectedIndex], q=row.querySelector("[name=qty]"), name=row.querySelector("[name=raw_name]"), bq=row.querySelector("[name=buy_qty]"), ba=row.querySelector("[name=buy_amount]");
   if(!sel.value&&!q.value&&!bq.value&&!ba.value)continue;
   if(!sel.value){invalid=sel;msg="请选择食材";break;}
   if(sel.value==="__custom__"&&!name.value.trim()){invalid=name;msg="请输入食材名称";break;}
   if(!(Number(q.value)>0)){invalid=q;msg="请输入实际使用量";break;}
   if(recipe&&(bq.value||ba.value)){invalid=bq;msg="仅保存配方不登记采购，请清空补录采购或选择制作并入库";break;}
   if((bq.value||ba.value)&&!(Number(bq.value)>0&&Number(ba.value)>0)){invalid=bq;msg="补录采购须填写实际购入量和付款金额";break;}
   const key=sel.value==="__custom__"?"custom:"+name.value.trim():sel.value;
   const g=seen.get(key)||{q:0,buy:0,stock:Number(opt?.dataset.quantity)||0,row,qfield:q};
   g.q+=Number(q.value);g.buy+=Number(bq.value)||0;seen.set(key,g);
  }
  if(!invalid&&!recipe&&!form.dataset.historical){for(const g of seen.values())if(g.q>g.stock+g.buy+0.0000001){invalid=g.qfield;msg="库存不足，请补录真实采购，或仅保存配方";break;}}
  if(invalid){e.preventDefault();const detail=invalid.closest("details");if(detail)detail.open=true;invalid.setCustomValidity(msg);invalid.reportValidity();invalid.setCustomValidity("");}
 });
});

document.addEventListener("click",e=>{
 const scale=e.target.closest("[data-scale-recipe]");if(scale){
 const form=scale.closest("form"), out=form.querySelector("[data-recipe-output]"), ratio=Number(out.value)/Number(out.dataset.recipeOutput);
 if(!(ratio>0&&Number.isFinite(ratio)))return;
 form.querySelectorAll("[data-original-qty]").forEach(input=>{
 const row=input.closest("[data-use-row]"), sel=row.querySelector("[data-raw-select]"), unit=sel.options[sel.selectedIndex]?.dataset.unit;
 const n=Number(input.dataset.originalQty)*ratio;
 input.value=["个","袋","瓶","桶","角"].includes(unit)?Math.max(1,Math.round(n)):Math.max(.001,Number(n.toFixed(3)));
 });
 refreshUsage();
 }
 const suggested=e.target.closest("[data-use-suggestions]");if(suggested){
 const form=suggested.closest("form"), target=form.querySelector('[data-entries="use"]'), tpl=document.getElementById("use-template");
 if(Array.from(target.querySelectorAll("[name=item],[name=qty]")).some(x=>x.value)&&!confirm("以参考用量替换当前明细？"))return;
 target.replaceChildren();JSON.parse(suggested.dataset.useSuggestions).slice(0,30).forEach(x=>{
 target.appendChild(tpl.content.cloneNode(true));const row=target.lastElementChild;
 row.querySelector("[name=item]").value=String(x.item);row.querySelector("[name=qty]").value=x.qty;row.querySelector("[name=category]").value=x.category;
 });refreshUsage();
 }
});
document.addEventListener("submit",e=>{if(e.target.dataset.confirm&&!confirm(e.target.dataset.confirm))e.preventDefault();});
document.querySelectorAll("form[data-historical]").forEach(form=>form.querySelectorAll("[data-inline-buy]").forEach(el=>el.style.display="none"));

// V2.7: save only the changed menu item; custom names need explicit save.
document.querySelectorAll("[data-quick-form]").forEach(form=>{const select=form.querySelector("[data-quick-choice]"), custom=form.querySelector("[data-quick-custom]"), input=custom.querySelector("input");select.addEventListener("change",()=>{const isCustom=select.value==="__custom__"||select.value.endsWith("|__custom__");custom.hidden=!isCustom;input.disabled=!isCustom;input.required=isCustom;if(isCustom){input.focus();return;}if(!select.value&&form.querySelector('[name=category]').value==="staple"&&!form.querySelector('[name=previous]').value)return;form.requestSubmit();});});

/* OCR runs immediately; the selected original is submitted only with confirmed accounting data. */
document.querySelectorAll("[data-receipt-scan]").forEach(input=>{
 const form=input.closest("form"), panel=input.closest("details"), status=panel.querySelector("[data-scan-status]"), output=panel.querySelector("[data-scan-text]"), apply=panel.querySelector("[data-scan-total]");
 let total=null;
 input.addEventListener("change",async()=>{
  const file=input.files[0];if(!file)return;
  input.disabled=true;output.hidden=true;output.value="";apply.hidden=true;total=null;
  const submits=Array.from(form.querySelectorAll("button[type=submit],button:not([type])")).filter(b=>b!==apply);const previous=submits.map(b=>b.disabled);submits.forEach(b=>b.disabled=true);
  status.textContent="正在识别…";
  try{
   if(file.size>8*1024*1024){input.value="";throw Error("图片超过8MB，请重新拍摄");}
   const res=await fetch(input.dataset.url,{method:"POST",headers:{"Content-Type":file.type||"application/octet-stream","X-CSRF-Token":form.querySelector('[name=csrf]').value},body:file,cache:"no-store"});
   const data=await res.json();
   if(!res.ok)throw Error(data.error||"识别失败");
   output.value=data.text||"";output.hidden=!output.value;
   total=data.total;apply.hidden=!total;
   status.textContent=output.value?"请核对识别内容，保存采购后原件自动暂存。":"未识别到文字，请手动填写，保存后仍可移交原件。";
  }catch(err){status.textContent=err.message||"识别失败，请手动填写";}
  finally{input.disabled=false;submits.forEach((b,i)=>b.disabled=previous[i]);}
 });
 apply.addEventListener("click",()=>{if(total===null)return;const field=form.querySelector('[name=total]');if(!field)return;field.value=total;const detail=field.closest("details");if(detail)detail.open=true;status.textContent="金额已带入，请核对后保存。";});
});
