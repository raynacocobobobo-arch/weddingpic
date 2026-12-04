const app = document.querySelector('#app');
const lightbox = document.querySelector('#lightbox');
const viewer = document.querySelector('#lightbox-photo');
const count = document.querySelector('#lightbox-count');
let works = [], categories = [], activeFilter = 'all';
let contacts = {phone:'待配置',wechat:'待配置',address:'待配置'};
const FAV_KEY='wedding_favs';
let favorites = [];
try { const parsed=JSON.parse(localStorage.getItem(FAV_KEY)||'[]'); if(Array.isArray(parsed)) favorites=parsed.filter(v=>typeof v==='string'); } catch {}
function isFav(id){return favorites.includes(id)}
function toggleFav(id){
  favorites=isFav(id)?favorites.filter(x=>x!==id):[...favorites,id];
  try{localStorage.setItem(FAV_KEY,JSON.stringify(favorites))}catch{}
  render(false);
  toast(isFav(id)?'已加入收藏':'已取消收藏');
}
function toast(message){
  const el=document.querySelector('#site-toast');
  if(!el)return;
  el.textContent=message;el.hidden=false;
  clearTimeout(toast.timer);toast.timer=setTimeout(()=>el.hidden=true,2800);
}
function contactText(){
  return ['电话：'+(contacts.phone||'待配置'),'微信：'+(contacts.wechat||'待配置'),'地址：'+(contacts.address||'待配置')];
}
let gallery = [], photoIndex = 0;

function copyWechat(){
  const wc=(contacts.wechat||'').trim();
  if(!wc||wc==='待配置'){toast('微信号待配置');return;}
  const fallback=()=>{
    const el=document.createElement('textarea');el.value=wc;
    el.style.cssText='position:fixed;opacity:0;pointer-events:none';
    document.body.append(el);el.select();
    const copied=document.execCommand('copy');el.remove();
    if(!copied)throw Error('copy unavailable');
  };
  const action=navigator.clipboard?.writeText?navigator.clipboard.writeText(wc):Promise.resolve().then(fallback);
  Promise.resolve(action).then(()=>toast('微信号已复制')).catch(()=>toast('复制失败，请手动添加微信'));
}
function closeWechat(){
  const el=document.querySelector('#wechat-dialog');
  if(!el)return;
  el.remove();document.body.classList.remove('wechat-open');
  if(wechatPreviousFocus?.isConnected)wechatPreviousFocus.focus();
}
function showWechat(){
  if(document.querySelector('#wechat-dialog'))return;
  wechatPreviousFocus=document.activeElement;
  const wc=(contacts.wechat||'').trim();
  const dialog=document.createElement('div');
  dialog.className='wechat-dialog';dialog.id='wechat-dialog';
  dialog.setAttribute('role','dialog');dialog.setAttribute('aria-modal','true');
  dialog.setAttribute('aria-label','扫码添加微信');
  dialog.innerHTML='<div class="wechat-box"><button class="wechat-close" data-wechat-close aria-label="关闭" type="button">×</button>'+
    '<p class="overline">ENWAN WEDDING</p>'+
    '<p class="wechat-offer">扫描获得更多优惠信息</p>'+
    '<h3>扫码添加微信</h3>'+
    '<img class="wechat-qr" src="images/wechat-qr.png" alt="婚礼咨询微信二维码">'+
    '<p class="wechat-hint">微信扫一扫，或长按识别二维码</p>'+
    (wc&&wc!=='待配置'?'<button type="button" class="button subtle" data-copy-wechat>复制微信号：'+escape(wc)+'</button>':'')+
    '</div>';
  dialog.addEventListener('click',event=>{
    if(event.target===dialog||event.target.closest('[data-wechat-close]')){closeWechat();return;}
    if(event.target.closest('[data-copy-wechat]'))copyWechat();
  });
  dialog.querySelector('img').addEventListener('error',event=>{
    // Portable fallback: same WeChat QR destination, without overwriting the original uploaded PNG.
    const matrix='AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAD+r09z+AQXnR1QQC6VL866AXQhqrXQC6L2nC6AQSpYdQQD+qqqr+AACuw7AABDnYYsGAbr0stZABzZlJ6uAQhDQkcADrsRWaEAerk1vpgBeQnxc2AMuosljwAfrZx2qAbjlpVKABbfTtUaAfp4RXQQDSRkLj6AUuXljtgC2pL6SOAepyEm6gDDV+xv4ARpQRFzQCPZ6QiGASE7oStACqfCNPqAAEb2jGAD+uBn66AQTrqjGQC6et/foAXTB3KagC6GcmFaAQVthlqQD+ctKayAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=';
    try{
      const bits=Uint8Array.from(atob(matrix),c=>c.charCodeAt(0)),size=45;
      let path='';
      for(let y=0;y<size;y++)for(let x=0;x<size;x++){
        const index=y*size+x;
        if(bits[index>>3]&(1<<(7-(index&7))))path+='M'+x+' '+y+'h1v1h-1z';
      }
      const ns='http://www.w3.org/2000/svg';
      const svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 45 45');
      svg.setAttribute('role','img');svg.setAttribute('aria-label','扫码添加微信二维码');
      svg.classList.add('wechat-qr');
      const bg=document.createElementNS(ns,'rect');bg.setAttribute('width','45');bg.setAttribute('height','45');bg.setAttribute('fill','#fff');
      const p=document.createElementNS(ns,'path');p.setAttribute('fill','#008fd5');p.setAttribute('d',path);
      svg.append(bg,p);event.target.replaceWith(svg);
    }catch{
      const p=document.createElement('p');p.className='wechat-qr-error';
      p.textContent='二维码暂无法显示，请联系工作人员';event.target.replaceWith(p);
    }
  });
  document.body.append(dialog);document.body.classList.add('wechat-open');
  dialog.querySelector('[data-wechat-close]').focus();
}
document.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&document.querySelector('#wechat-dialog'))closeWechat();
});

let heroIndex=0, heroTimer=null, heroVersion=0, heroTouchX=null, suppressHeroClickUntil=0;
let wechatPreviousFocus=null;

const escape = value => String(value ?? '').replace(/[&<>"']/g, char =>
  ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;' })[char]);
const source = value => {
  const s = String(value || '');
  return /^\/(?:images|uploads)\/[a-zA-Z0-9_.-]+$/.test(s) ? s.slice(1) : '';
};
const thumb = value => {
  // 缩略图：/uploads/xxx → /uploads/thumbs/xxx；/images/xxx → /images/xxx-thumb
  const s = String(value || '');
  if (/^\/uploads\//.test(s)) return s.replace(/^\/uploads\//, 'uploads/thumbs/');
  if (/^\/images\//.test(s)) return s.replace(/\.webp$/, '-thumb.webp').slice(1);
  return source(s);
};
const byPosition = (a,b) => a.position - b.position;

async function load() {
  try {
    const [a,b,c] = await Promise.all([fetch('api/works'),fetch('api/categories'),fetch('api/site-config').catch(()=>null)]);
    if(c?.ok){const obj=await c.json();if(obj?.contacts)contacts=obj.contacts;}
    if (!a.ok || !b.ok) throw new Error('无法读取作品数据');
    works = (await a.json()).sort(byPosition);
    categories = await b.json();
    render();
  } catch (err) {
    app.innerHTML = '<div class="state-note"><h2>作品暂时无法载入</h2><p>请确认恩万婚礼服务已启动。</p></div>';
  }
}
function heroList(){return works.filter(w=>w.cover).slice(0,9)}
function heroMarkup(w,i,total){
  return '<section class="hero"><div class="hero-frame">' +
    '<a class="hero-main-link" href="#work/'+encodeURIComponent(w.id)+'" aria-label="查看'+escape(w.title)+'作品">' +
    '<img class="hero-main-image" src="'+source(w.cover)+'" alt="'+escape(w.title)+' 婚礼场景">' +
    '<div class="hero-copy"><p class="overline">ENWAN WEDDING COLLECTION</p><h1>'+escape(w.title)+'</h1>' +
    '<span class="hero-cta">探索这场婚礼 →</span></div></a>' +
    '<div class="hero-controls"><button type="button" data-hero-prev aria-label="上一张">‹</button>' +
    '<span class="hero-count" aria-live="polite">'+String(i+1).padStart(2,'0')+' / '+total+'</span>' +
    '<button type="button" data-hero-next aria-label="下一张">›</button></div></div></section>';
}
function stopHero(){
  if(heroTimer!==null)clearInterval(heroTimer);
  heroTimer=null;heroVersion++;
}
function changeHero(delta){
  const list=heroList(),mount=app.querySelector('[data-home-hero]');
  if(!mount||list.length<2)return;
  const next=(heroIndex+delta+list.length)%list.length, w=list[next], token=++heroVersion;
  const pre=new Image();
  const renderNext=()=>{
    if(token!==heroVersion||!app.contains(mount))return;
    heroIndex=next;
    mount.innerHTML=heroMarkup(w,next,list.length);
    mount.classList.add('hero-appearing');
    requestAnimationFrame(()=>mount.classList.remove('hero-appearing'));
  };
  pre.onload=renderNext;pre.onerror=renderNext;
  pre.src=source(w.cover);
  if(pre.complete)renderNext();
}
function startHero(){
  stopHero();
  if(document.hidden||heroList().length<2)return;
  heroTimer=setInterval(()=>changeHero(1),4300);
}
function manualHero(delta){
  changeHero(delta);
  if(heroTimer!==null)clearInterval(heroTimer);
  heroTimer=null;
  if(!document.hidden&&heroList().length>1)heroTimer=setInterval(()=>changeHero(1),4300);
}
function styleName(id) { return categories.find(item => item.id === id)?.name || ''; }
function card(work) {
  const photo = '<a class="card-photo" href="#work/' + encodeURIComponent(work.id) + '">' +
    '<img loading="lazy" decoding="async" src="' + thumb(work.cover) + '" alt="' + escape(work.title) + '"></a>';
  return '<article class="work-card">' + photo + '<div class="card-caption"><div><a href="#work/' +
    encodeURIComponent(work.id) + '"><h3>' + escape(work.title) + '</h3></a><p>' +
    escape(work.subtitle || styleName(work.category)) + '</p></div><button type="button" class="fav-button' +
    (isFav(work.id)?' active':'') + '" data-favorite="' + escape(work.id) + '" aria-label="' +
    (isFav(work.id)?'取消收藏':'收藏作品') + '" aria-pressed="' + isFav(work.id) + '">' +
    (isFav(work.id)?'♥':'♡') + '</button></div></article>';
}
// 2026-12-04: editorial descriptions only replace the exact legacy text; admin edits remain authoritative.
const editorialDescriptions = {"traditional_chinese":{"original":"🔸配色：正红为主，明黄宫灯，藏蓝点缀，金红相映\n🔸材质：飘逸红绸帷幔、古风纸艺宫灯、重工刺绣婚服、立体金凤雕塑\n🔸风格：沉浸式大气汉婚，古韵恢弘，把古典东方浪漫呈现于婚礼现场","summary":"红绸为幕，宫灯为引，金色装饰与东方礼序交织，营造庄重而浪漫的中式婚礼。","tags":["中国红","鎏金","宫灯暖黄"]},"coffee_drapery":{"original":"🔸配色：裸卡其为主，奶白艺术花饰，黑底衬托，低饱和高级色系\n🔸材质：环形褶皱布幔、巨型立体艺术花、水晶吊灯与串珠、玻璃烛杯花艺\n🔸风格：现代轻奢艺术婚礼，穹顶布幔+水晶，大气震撼，电影感拉满","summary":"低饱和咖色布幔与奶白花饰层层展开，水晶和柔光勾勒出温暖、从容的现代婚礼空间。","tags":["咖色","奶白","水晶光影"]},"pink_drapery":{"original":"主色调：奶杏+浅粉+米白，低饱和温柔色系\n柔和奶杏色布幔贯穿全场，搭配深浅层次的粉色、米白色花艺，没有浓烈撞色，整体干净柔和，氛围感温柔治愈，高级又耐看。\n \n🧶材质\n \n- 顶部布幔：高密度垂坠感布艺，大面积弧形褶皱拉幔，线条流畅飘逸，营造云朵般柔和质感\n\n- 花艺：绣球、浅色系玫瑰、满天星等多种花材组合，团状大花球+细碎小花搭配，层次饱满","summary":"奶杏布幔与浅粉花艺交织，柔软的弧形线条营造轻盈、温柔的婚礼氛围。","tags":["奶杏","浅粉","米白"]},"new_chinese":{"original":"🔸配色：柔粉底色，墨绿竹竿，搭配浅粉米白自然花艺\n🔸材质：书法背景板、竹竿装置、古风流苏灯笼、自然野系花艺\n🔸风格：诗意新中式，竹林圆月，雅致东方意境，现代与国风相融","summary":"竹影、圆月与淡粉花艺相映，以现代空间语言呈现清雅而含蓄的东方意境。","tags":["墨绿","柔粉","米白"]},"forest":{"original":"🔸配色：多层次自然绿+奶白色花簇，黑底烘托秘境氛围\n🔸材质：大型仿真树木、苔藓绿植、野系白花、垂坠水晶珠帘，云雾造景\n🔸风格：沉浸式秘境森系婚礼，将森林搬入室内，大气梦幻，如同踏入仙境","summary":"层次丰富的绿植与白色花艺构成沉浸式森林空间，在柔光与自然质感中开启浪漫仪式。","tags":["自然绿","奶白","森林意境"]},"european":{"original":"🔸配色：奶杏帷幔，粉白渐变花艺，白色罗马柱，温柔浪漫\n🔸材质：垂坠布艺帷幔、欧式罗马石膏柱、大团粉白花艺、水晶吊灯\n🔸风格：法式庄园婚礼，沉浸式欧式浪漫，盛大梦幻，故事感满满","summary":"奶杏帷幔、欧式立柱与粉白花艺相互呼应，呈现典雅而温柔的仪式感。","tags":["奶杏","粉白","欧式建筑"]},"french_garden":{"original":"🔸配色：米白城堡建筑，搭配粉橙紫多彩花艺+顶部绿植，水晶闪耀\n🔸材质：欧式罗马柱、城堡拱门、大面积垂坠水晶、复古吊灯、自然繁花、云雾造景\n🔸风格：童话花园城堡婚礼，建筑感+自然花艺结合，梦幻盛大，氛围感极强","summary":"城堡拱门与自然繁花构成梦幻花园，水晶灯饰为浪漫空间增添细腻光影。","tags":["米白","多彩花艺","花园意境"]},"old_money":{"original":"🔸配色：深邃黑为底，鎏金搭配香槟花艺，光影高级\n🔸材质：巨型鎏金水晶吊灯、流动金色布幔、香槟团状花艺、镜面通道、成排蜡烛\n🔸风格：殿堂级鎏金奢华婚礼，恢弘大气，电影感十足","summary":"深色空间衬托鎏金灯饰与香槟色花艺，以有层次的光影营造优雅、浓郁的宴会氛围。","tags":["深色","鎏金","香槟"]},"korean":{"original":"🔸配色：纯白花艺搭配鎏金水晶，黑色背景凸显高级质感\n🔸材质：多层大型鎏金水晶吊灯、饱满白色花艺、飘逸白纱、镜面地面\n🔸风格：欧式水晶宫殿婚礼，璀璨梦幻，沉浸式奢华浪漫","summary":"纯白花艺与水晶灯饰相映，干净的色彩和细致的光影呈现精致、浪漫的婚礼氛围。","tags":["纯白","鎏金","水晶"]}};
function detailDescription(work){
  const known=editorialDescriptions[work.id];
  if(known && work.description===known.original) return '<p class="detail-summary">'+escape(known.summary)+'</p><div class="detail-tags">'+known.tags.map(t=>'<span>'+escape(t)+'</span>').join('')+'</div>';
  return '<p class="detail-summary">'+escape(work.description || work.subtitle || '')+'</p>';
}
function letterSection(){
  return '<section class="section-wrap letter-section" aria-labelledby="letter-title">'+
    '<div class="section-heading"><div><p class="overline">A LETTER FROM ENWAN</p><h2 id="letter-title">致客户的一封信</h2></div></div>'+
    '<a class="letter-section-link" href="letter.html"><div class="letter-section-copy"><p class="letter-section-message">把繁琐交给我们，<br>把幸福留给你们。</p>'+
    '<p class="letter-section-summary">一对一婚礼管家、自有专业团队、透明报价，从婚前筹备到婚后服务，让结婚更省心。</p><span class="letter-read">阅读来信 →</span></div>'+
    '<span class="letter-envelope" aria-hidden="true"><svg viewBox="0 0 180 120" fill="none" xmlns="http://www.w3.org/2000/svg"><rect x="10" y="15" width="160" height="92" rx="4" fill="#fffaf2" stroke="#c5a47a" stroke-width="1.5"/><path d="M12 105 72 55M168 105 108 55" stroke="#c5a47a" stroke-width="1.3"/><path d="M12 18 90 74 168 18" fill="#f1e4d2" stroke="#c5a47a" stroke-width="1.5"/><circle cx="90" cy="73" r="13" fill="#a77c46"/><circle cx="90" cy="73" r="10" stroke="#e8d4b8"/><ellipse cx="86" cy="72" rx="5" ry="4" stroke="#fff1d9" transform="rotate(-25 86 72)"/><ellipse cx="94" cy="72" rx="5" ry="4" stroke="#fff1d9" transform="rotate(25 94 72)"/></svg></span></a></section>';
}
function moreCases(work){
  const related=works.filter(w=>w.id!==work.id&&w.cover).slice(0,4);
  if(!related.length)return '';
  return '<section class="detail-related" aria-labelledby="related-title"><div class="related-heading"><p class="overline">MORE WEDDING CASES</p><h2 id="related-title">更多婚礼作品</h2></div><div class="work-grid related-grid">'+related.map(card).join('')+'</div></section>';
}

function filterBar() {
  const filters = [{ id:'all', name:'全部作品' }, ...categories];
  return '<div class="filter-bar" role="group" aria-label="筛选婚礼风格">' +
    filters.map(item => '<button type="button" data-filter="' + item.id + '" class="' +
      (activeFilter === item.id ? 'active' : '') + '">' + escape(item.name) + '</button>').join('') + '</div>';
}
function grid() {
  const list = works.filter(w => activeFilter === 'all' || w.category === activeFilter);
  if (!list.length) return '<p class="state-note">此风格尚未发布婚礼作品。</p>';
  return '<div class="work-grid">' + list.map(card).join('') + '</div>';
}
function home(){
  const slides=heroList();
  if(heroIndex>=slides.length)heroIndex=0;
  const hero=slides.length?'<div data-home-hero>'+heroMarkup(slides[heroIndex],heroIndex,slides.length)+'</div>':'';
  const trust='<section class="trust-bar" aria-label="服务介绍">' +
    '<div class="trust-item"><strong>一对一服务</strong><span>专属婚礼管家</span></div>' +
    '<div class="trust-item"><strong>自有团队</strong><span>一体化婚礼服务</span></div>' +
    '<div class="trust-item"><strong>透明报价</strong><span>费用提前确认</span></div>' +
    '<div class="trust-item"><strong>全程负责</strong><span>婚后持续服务</span></div></section>';
  return hero+trust+'<section class="section-wrap"><div class="section-heading"><div>' +
    '<p class="overline">THE COLLECTION</p><h2>婚礼作品</h2>' +
    '<p>探索不同婚礼风格，找到属于你们的婚礼灵感。</p></div>' +
    '<a href="#works" class="more-link">全部作品 →</a></div>'+filterBar()+grid()+'</section>'+letterSection();
}
function listing() {
  return '<section class="section-wrap"><div class="section-heading"><div>' +
    '<p class="overline">ENWAN WEDDING</p><h2>全部婚礼作品</h2><p>选择风格，浏览现场布置与细节。</p>' +
    '</div></div>' + filterBar() + grid() + '</section>'+letterSection();
}
function detail(work) {
  const images = [{ src: work.cover, alt: work.title }, ...work.details];
  const body = '<section class="section-wrap"><div class="detail-breadcrumb">' +
    '<a href="#works">婚礼作品</a> / ' + escape(styleName(work.category)) + '</div>' +
    '<img class="detail-feature" src="' + source(work.cover) + '" alt="' + escape(work.title) +
    '" data-photo="0" tabindex="0" role="button" aria-label="打开主封面大图">' +
    '<div class="detail-header"><div><p class="overline">' + escape(styleName(work.category)) + '</p>' +
    '<h1>' + escape(work.title) + '</h1>' + detailDescription(work) +
    '<div class="detail-cta"><button type="button" class="button subtle fav-button-detail" data-favorite="'+escape(work.id)+'">'+(isFav(work.id)?'♥ 已收藏':'♡ 收藏作品')+'</button><button type="button" class="button solid" data-wechat>加微信咨询 →</button></div></div><span class="detail-count">' + images.length + ' PHOTOS</span></div>';
  if (!work.details.length) return body + moreCases(work) + '</section>'+letterSection();
  const photoGrid = work.details.map((item, index) =>
    '<button type="button" data-photo="' + (index + 1) + '" aria-label="查看第' + (index + 2) + '张婚礼照片">' +
    '<img loading="lazy" decoding="async" src="' + source(item.src) + '" alt="' + escape(item.alt || (work.title + '细节照片')) + '"></button>'
  ).join('');
  return body + '<div class="details-heading"><p class="overline">WEDDING DETAILS</p><h2>婚礼现场细节</h2></div>' +
    '<div class="photo-grid">' + photoGrid + '</div>' + moreCases(work) + '</section>'+letterSection();
}
function favoritesPage(){
  const saved=works.filter(w=>favorites.includes(w.id));
  return '<section class="section-wrap"><div class="section-heading"><div><p class="overline">SAVED MOMENTS</p>' +
    '<h2>我的收藏</h2><p>喜欢的婚礼作品会保存在当前设备浏览器中。</p></div></div>' +
    (saved.length?'<div class="work-grid">'+saved.map(card).join('')+'</div>':
    '<div class="state-note"><p>还没有收藏作品。</p><a class="button subtle" href="#works">浏览婚礼作品 →</a></div>')+'</section>';
}
function inquiryPage(){
  const hash=location.hash||'';
  const params=new URLSearchParams(hash.includes('?')?hash.split('?')[1]:'');
  const selected=params.get('style')||'';
  return '<section class="inquiry-page section-wrap"><div class="section-heading"><div>' +
    '<p class="overline">LET US PLAN TOGETHER</p><h2>婚礼咨询</h2>' +
    '<p>留下您的联系方式和婚礼想法，我们收到信息后会尽快与您联系。</p></div></div>' +
    '<div class="inquiry-layout"><form id="inquiry-form" class="inquiry-form">' +
    '<div class="form-cols"><label>称呼 <span>*</span><input name="name" required maxlength="60" autocomplete="name" placeholder="您的称呼"></label>' +
    '<label>联系电话 <span>*</span><input name="phone" required type="tel" inputmode="tel" maxlength="30" autocomplete="tel" placeholder="手机或其他联系电话"></label></div>' +
    '<div class="form-cols"><label>婚礼日期<input name="date" type="date"></label>' +
    '<label>婚礼地点<input name="place" maxlength="120" placeholder="城市 / 酒店"></label></div>' +
    '<label>喜欢的作品 / 风格<select name="category"><option value="">暂未确定</option>' +
    categories.map(c=>'<option value="'+escape(c.id)+'"'+(selected===c.id?' selected':'')+'>'+escape(c.name)+'</option>').join('')+
    '</select></label>' +
    '<label>其他需求<textarea name="notes" maxlength="800" rows="5" placeholder="比如：婚礼场景、布置偏好、特别想法等"></textarea></label>' +
    '<div class="honeypot" aria-hidden="true"><label>网站<input tabindex="-1" autocomplete="off" name="website"></label></div>' +
    '<p class="form-privacy">您的信息仅用于本次婚礼咨询沟通，请勿在此填写证件号码等敏感资料。</p>' +
    '<button class="button solid" id="inquiry-submit" type="submit">提交咨询 →</button>' +
    '<p id="inquiry-status" role="status" aria-live="polite"></p></form>' +
    '<aside class="contact-panel"><p class="overline">CONTACT ENWAN</p><h3>联系恩万婚礼</h3>' +
    contactText().map(t=>'<p>'+escape(t)+'</p>').join('')+
    '<p class="helper">联系方式由服务端配置，后续可替换为正式号码及地址。</p></aside></div></section>';
}
async function submitInquiry(form){
  const status=document.querySelector('#inquiry-status'),button=document.querySelector('#inquiry-submit');
  const f=new FormData(form);
  const body={name:String(f.get('name')||'').trim(),phone:String(f.get('phone')||'').trim(),
    date:String(f.get('date')||''),place:String(f.get('place')||'').trim(),
    category:String(f.get('category')||''),notes:String(f.get('notes')||'').trim(),
    website:String(f.get('website')||'')};
  button.disabled=true;status.textContent='正在提交…';
  try{
    const response=await fetch('api/inquiry',{method:'POST',headers:{'Content-Type':'application/json','X-Enwan-Action':'1'},body:JSON.stringify(body)});
    const json=await response.json().catch(()=>({}));
    if(!response.ok)throw Error(json.error||'提交失败，请稍后再试');
    form.innerHTML='<div class="inquiry-success" role="status"><h3>咨询已提交</h3>' +
      '<p>我们已经收到您的婚礼咨询信息，会尽快与您联系。</p>' +
      '<a class="button subtle" href="#works">继续浏览婚礼作品 →</a></div>';
    toast('已提交');
  }catch(err){status.textContent=err.message||'提交失败';button.disabled=false;}
}
function render(scroll=true) {
  let hash;
  try {hash=decodeURIComponent(location.hash.replace(/^#/, '') || 'home');}catch{hash='home'}
  const [routeAndQuery,id] = hash.split('/');
  const section=routeAndQuery.split('?')[0];
  const work=section==='work'&&id?works.find(w=>w.id===id):null;
  const path=work?'work':['works','favorites','inquiry'].includes(section)?section:'home';
  document.querySelector('#nav-home').classList.toggle('active',path==='home');
  document.querySelector('#nav-works').classList.toggle('active',path==='works'||path==='work');
  document.querySelector('#nav-favorites').classList.toggle('active',path==='favorites');
  stopHero();
  if(path==='work'){
    gallery=[{src:work.cover,alt:work.title},...work.details];app.innerHTML=detail(work);
  }else{
    gallery=[];
    app.innerHTML=path==='works'?listing():path==='favorites'?favoritesPage():path==='inquiry'?inquiryPage():home();
    if(path==='home')startHero();
  }
  document.querySelector('#site-footer-contacts').textContent=contactText().join(' · ');
  if(scroll)window.scrollTo({top:0,behavior:'instant'});
}

function openPhoto(index) {
  if (!gallery.length) return;
  photoIndex = (index + gallery.length) % gallery.length;
  const image = gallery[photoIndex];
  viewer.src = source(image.src);
  viewer.alt = image.alt || '婚礼细节图片';
  count.textContent = (photoIndex + 1) + ' / ' + gallery.length;
  document.querySelector('#lightbox-prev').hidden = gallery.length < 2;
  document.querySelector('#lightbox-next').hidden = gallery.length < 2;
  lightbox.hidden = false;
  document.body.style.overflow = 'hidden';
}
function closePhoto() {
  lightbox.hidden = true;
  document.body.style.overflow = '';
  viewer.removeAttribute('src');
}
app.addEventListener('click', event => {
  if(event.target.closest('.hero-main-link') && Date.now()<suppressHeroClickUntil){event.preventDefault();return;}
  if(event.target.closest('[data-hero-prev]')){manualHero(-1);return;}
  if(event.target.closest('[data-hero-next]')){manualHero(1);return;}
  if(event.target.closest('[data-wechat]')){showWechat();return;}
  const fav=event.target.closest('[data-favorite]');
  if(fav){event.preventDefault();toggleFav(fav.dataset.favorite);return;}
  const filter = event.target.closest('[data-filter]');
  if (filter) { activeFilter = filter.dataset.filter; render(); return; }
  const image = event.target.closest('[data-photo]');
  if (image) openPhoto(Number(image.dataset.photo));
});
app.addEventListener('submit',event=>{
  if(event.target.id!=='inquiry-form')return;
  event.preventDefault();void submitInquiry(event.target);
});
document.querySelector('#footer-wechat')?.addEventListener('click',showWechat);
document.querySelector('#wechat-float')?.addEventListener('click',showWechat);
document.querySelector('#footer-share').addEventListener('click',async()=>{
  const url=location.href,title='恩万婚礼 ENWAN WEDDING';
  if(navigator.share){try{await navigator.share({title,url});return;}catch(e){if(e.name==='AbortError')return;}}
  try{
    if(navigator.clipboard?.writeText) await navigator.clipboard.writeText(url);
    else{
      const input=document.createElement('textarea');input.value=url;input.style.position='fixed';input.style.opacity='0';
      document.body.append(input);input.select();
      if(!document.execCommand('copy'))throw Error('copy failed');
      input.remove();
    }
    toast('链接已复制，可以分享给朋友');
  }catch{toast('复制失败，请使用浏览器的分享功能');}
});
app.addEventListener('keydown', event => {
  if ((event.key === 'Enter' || event.key === ' ') && event.target.matches('[data-photo]')) {
    event.preventDefault();
    openPhoto(Number(event.target.dataset.photo));
  }
});
document.querySelector('#lightbox-close').addEventListener('click', closePhoto);
document.querySelector('#lightbox-prev').addEventListener('click', () => openPhoto(photoIndex - 1));
document.querySelector('#lightbox-next').addEventListener('click', () => openPhoto(photoIndex + 1));
lightbox.addEventListener('click', event => { if (event.target === lightbox) closePhoto(); });
document.addEventListener('keydown', event => {
  if (lightbox.hidden) return;
  if (event.key === 'Escape') closePhoto();
  if (event.key === 'ArrowLeft') openPhoto(photoIndex - 1);
  if (event.key === 'ArrowRight') openPhoto(photoIndex + 1);
});
app.addEventListener('touchstart',e=>{
  if(e.target.closest('.hero-frame'))heroTouchX=e.changedTouches[0]?.clientX??null;
},{passive:true});
app.addEventListener('touchend',e=>{
  if(heroTouchX===null)return;
  const distance=(e.changedTouches[0]?.clientX??heroTouchX)-heroTouchX;heroTouchX=null;
  if(Math.abs(distance)>48&&e.target.closest('.hero-frame')){suppressHeroClickUntil=Date.now()+600;manualHero(distance<0?1:-1);}
},{passive:true});
document.addEventListener('visibilitychange',()=>{
  if(document.hidden)stopHero();
  else if(app.querySelector('[data-home-hero]'))startHero();
});
window.addEventListener('hashchange',render);
load();
