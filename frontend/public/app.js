/* LaundryHub Premium App 3 · frontend-only. See README_FRONTEND.md for backend contract. */
import {localizePage,translateUI} from './i18n.js';
const $ = (selector) => document.querySelector(selector);
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const store = {
  get(key,fallback){ try { const raw=localStorage.getItem('lh:'+key); return raw===null?fallback:JSON.parse(raw); } catch { return fallback; } },
  set(key,value){try{localStorage.setItem('lh:'+key,JSON.stringify(value));}catch{}}
};
const DORMS = [
  {id:'bibong',name:'비봉관',campus:'안성'},
  {id:'changjo',name:'창조관',campus:'안성'},
  {id:'hoyeon',name:'호연관',campus:'안성'},
  {id:'narae',name:'나래관',campus:'안성',active:true},
  {id:'haesol',name:'해솔동',campus:'평택'},
  {id:'naraedong',name:'나래동',campus:'평택'},
  {id:'raon',name:'라온동',campus:'평택'},
  {id:'nuri',name:'누리동',campus:'평택'}
];
const demoSeed=()=>{
  const now=Date.now();
  const makeRunning=(n,minutesLeft,totalMinutes,row,column)=>{
    const endsAt=now+minutesLeft*60_000;
    return {id:`washer-0${n}`,name:`세탁기 0${n}`,type:'washer',status:'running',
      endsAt,totalSeconds:totalMinutes*60,startedAt:new Date(endsAt-totalMinutes*60_000).toISOString(),
      lastSeen:new Date(now).toISOString(),layoutRow:row,layoutColumn:column};
  };
  return [
    {id:'washer-01',name:'세탁기 01',type:'washer',status:'available',remainingSeconds:null,totalSeconds:2400,lastSeen:new Date(now).toISOString(),layoutRow:1,layoutColumn:1},
    makeRunning(2,16,42,1,2),makeRunning(3,28,40,2,1),
    {id:'washer-04',name:'세탁기 04',type:'washer',status:'offline',remainingSeconds:null,totalSeconds:2400,lastSeen:null,layoutRow:2,layoutColumn:2}
  ];
};
const state={
  screen:'school', mode:store.get('mode','demo'), room:'male', selectedDorm:'narae',
  lastRoom:store.get('lastRoom',null), activeTab:'overview',
  demo:demoSeed(), live:[], liveUpdated:null, fetchError:false, fetching:false,
  notified:new Set(store.get('notified',[])), subscribed:new Set(store.get('subscribed',[])),
  modal:null, settingsOpen:false, demoPanel:false, offline:!navigator.onLine,
  installPrompt:null, selectedSchool:false, language:store.get('language','ko')==='en'?'en':'ko',
  favorites:(Array.isArray(store.get('favorites',[]))?store.get('favorites',[]):[]).filter(id=>id==='narae-male'), layoutView:store.get('layoutView','cards')==='layout'?'layout':'cards',
  repairMachine:null, reportUrl:store.get('reportUrl',null), authError:'',authBusy:false, authAfter:'dorms',
  auth:readAuth(), menuOpen:false
};
function readAuth(){try{const item=JSON.parse(sessionStorage.getItem('lh:auth')||'null');return item&&item.token&&new Date(item.expiresAt).getTime()>Date.now()?item:null;}catch{return null;}}
function validAuth(){if(!state.auth?.token)return false;if(new Date(state.auth.expiresAt).getTime()<=Date.now()){state.auth=null;try{sessionStorage.removeItem('lh:auth');}catch{}return false;}return true;}
function authHeaders(json=false){return {...(json?{'Content-Type':'application/json'}:{}),...(validAuth()?{Authorization:`Bearer ${state.auth.token}`}:{})};}
function clearAuth(){state.auth=null;try{sessionStorage.removeItem('lh:auth');}catch{}}
const icon=(name,size=20,extra='')=>{
  const paths={
    waves:'<path d="M2 8c3-3 5-3 8 0s5 3 8 0 5-3 8 0"/><path d="M2 16c3-3 5-3 8 0s5 3 8 0 5-3 8 0"/>',
    arrow:'<path d="M5 12h14m-6-6 6 6-6 6"/>',back:'<path d="m15 18-6-6 6-6"/>', chevron:'<path d="m9 18 6-6-6-6"/>',
    building:'<rect x="4" y="3" width="16" height="18" rx="2"/><path d="M9 21v-5h6v5M8 7h1m6 0h1M8 11h1m6 0h1"/>',
    school:'<path d="m2 10 10-7 10 7v10H2z"/><path d="M9 20v-7h6v7M6 11h.01M18 11h.01"/>',
    bell:'<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4"/>',
    bellPlus:'<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4M20 2v6M17 5h6"/>',
    clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',check:'<path d="m4 12 5 5L20 6"/>',sparkle:'<path d="m12 2 2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5L12 2Z"/>',
    wifi:'<path d="M2 8a15 15 0 0 1 20 0M5 12a10 10 0 0 1 14 0M9 16a5 5 0 0 1 6 0M12 20h.01"/>',wifiOff:'<path d="m2 2 20 20M3 9a15 15 0 0 1 4-2m6-1a15 15 0 0 1 9 3M5 12c2-2 5-3 8-2m4 2 2 2M9 16a5 5 0 0 1 4-1M12 20h.01"/>',
    refresh:'<path d="M20 7v5h-5M4 17v-5h5"/><path d="M6 9a7 7 0 0 1 12-2l2 5M18 15a7 7 0 0 1-12 2l-2-5"/>',
    bolt:'<path d="m13 2-9 12h7l-1 8 10-12h-7l1-8"/>', close:'<path d="M5 5 19 19M19 5 5 19"/>',
    home:'<path d="m3 11 9-8 9 8v10h-6v-7H9v7H3z"/>', settings:'<circle cx="12" cy="12" r="3"/><path d="M10 2h4l1 3 3 1 3-1 2 4-2 3 2 3-2 4-3-1-3 1-1 3h-4l-1-3-3-1-3 1-2-4 2-3-2-3 2-4 3 1 3-1z"/>',
    shield:'<path d="m12 2 8 4v6c0 6-4 9-8 10-4-1-8-4-8-10V6z"/><path d="m8 12 3 3 5-6"/>',
    phone:'<rect x="6" y="2" width="12" height="20" rx="3"/><path d="M11 18h2"/>',sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l2 2m10 10 2 2M19 5l-2 2M7 17l-2 2"/>',
    info:'<circle cx="12" cy="12" r="10"/><path d="M12 11v6M12 7h.01"/>',
    play:'<path d="m8 5 11 7-11 7z"/>', pause:'<path d="M8 5v14M16 5v14"/>',
    download:'<path d="M12 3v12m-5-5 5 5 5-5M4 17v4h16v-4"/>',
    alert:'<path d="m12 3 10 18H2zM12 9v5M12 17h.01"/>',
    link:'<path d="M10 13a5 5 0 0 0 8 0l2-2a5 5 0 0 0-7-7l-2 2M14 11a5 5 0 0 0-8 0l-2 2a5 5 0 0 0 7 7l2-2"/>'
    ,star:'<path d="m12 2 3.1 6.6 7.2 1-5.2 5 .9 7.1-6-3.3-6.4 3.3 1.2-7.1-5.2-5 7.2-1z"/>'
    ,grid:'<rect x="2" y="2" width="8" height="8" rx="1.5"/><rect x="14" y="2" width="8" height="8" rx="1.5"/><rect x="2" y="14" width="8" height="8" rx="1.5"/><rect x="14" y="14" width="8" height="8" rx="1.5"/>'
    ,list:'<path d="M8 6h14M8 12h14M8 18h14M2 6h1M2 12h1M2 18h1"/>'
    ,mapPin:'<path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 1 1 16 0Z"/><circle cx="12" cy="10" r="2.5"/>'
    ,wrench:'<path d="M14 6a5 5 0 0 0-6 6l-6 6a2 2 0 0 0 4 4l6-6a5 5 0 0 0 6-6l-4 2-3-3z"/>'
    ,menu:'<path d="M4 6h16M4 12h16M4 18h16"/>'
    ,copy:'<rect x="7" y="7" width="14" height="14" rx="2"/><path d="M17 7V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h2"/>'
    ,external:'<path d="M13 3h8v8M21 3l-9 9M21 13v8H3V3h8"/>'
    ,lock:'<rect x="4" y="10" width="16" height="12" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>'
  };
  return `<svg class="icon ${extra}" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name]||paths.info}</svg>`;
};
// A genuine animated image of the washer drum (12-frame GIF).
// Idle/finished/offline use a static first frame; reduced-motion always uses the poster.
const washerArt=(id,status='available',large=false)=>{
  const active=status==='running';
  const source=active?'/assets/washer-spinning.gif':'/assets/washer-idle.webp';
  return `<div class="machine-art ${large?'machine-art-large':''} ${active?'machine-is-spinning':''} state-${esc(status)}" role="img" aria-label="${active?'드럼이 회전하는 세탁기':'정지된 세탁기'}">
     <img class="machine-visual ${active?'machine-visual-animated':''}" src="${source}" alt="" decoding="async" loading="lazy" />
     ${active?'<img class="machine-visual-reduced" src="/assets/washer-idle.webp" alt="" decoding="async" loading="lazy"/>':''}
   </div>`;
};
const WASH_PHASES=['wash','rinse','spin'];
function currentPhase(m){
  if(!m||m.status!=='running')return null;
  if(state.mode==='live')return WASH_PHASES.includes(m.phase)?m.phase:null;
  // Demo only: a time-based illustrative phase, NOT a measured cycle stage.
  const sec=remaining(m),total=Number(m.totalSeconds)||2400;
  if(sec===null)return null;
  const fraction=Math.min(1,Math.max(0,sec/total));
  return fraction>0.46?'wash':fraction>0.17?'rinse':'spin';
}
function phaseName(key){return ({wash:'세탁',rinse:'헹굼',spin:'탈수'})[key]||'단계 정보 없음';}
function cycleStages(m,compact=false){
  if(!m||m.status!=='running')return '';
  const phase=currentPhase(m),index=WASH_PHASES.indexOf(phase);
  return `<div class="cycle-progress ${compact?'cycle-progress-compact':''}" data-cycle-machine="${esc(m.id)}" role="group" aria-label="세탁 진행 단계">
    <div class="cycle-progress-top"><span>세탁 진행 단계</span><strong data-cycle-current>${phase?`현재: ${phaseName(phase)}`:'현재 단계 확인 중'}</strong></div>
    <div class="cycle-stages">${WASH_PHASES.map((ph,i)=>`<span class="cycle-step ${i===index?'is-current':index>=0&&i<index?'is-complete':''}" data-phase="${ph}"><i></i><b>${phaseName(ph)}</b></span>`).join('')}</div>
    <small class="cycle-note">${state.mode==='demo'?'데모 예시 · 시간으로 추정한 단계':phase?'센서가 전송한 단계':'단계 데이터 미제공 · 서버 연동 필요'}</small>
   </div>`;
}
function remaining(m){if(m.status!=='running')return null;if(state.mode==='demo')return Math.max(0,Math.ceil((m.endsAt-Date.now())/1000));return Number.isFinite(m.remainingSeconds)?Math.max(0,m.remainingSeconds-Math.floor((Date.now()-new Date(m.lastSeen||Date.now()).getTime())/1000)):null;}
function durationLabel(sec){ if(sec===null||sec===undefined)return '시간 미확인'; if(sec<=0)return '곧 완료';return `${Math.ceil(sec/60)}분 남음`; }
function statusInfo(m){return ({available:{text:'사용 가능',cls:'available'},running:{text:'사용 중',cls:'running'},finished:{text:'세탁 완료',cls:'finished'},offline:{text:'연결 안 됨',cls:'offline'}})[m.status]||({text:'확인 불가',cls:'offline'});}
function machines(){return state.mode==='demo'?state.demo:state.live;}
function stats(){const ms=machines();return {total:ms.length,available:ms.filter(x=>x.status==='available').length,running:ms.filter(x=>x.status==='running').length,offline:ms.filter(x=>x.status==='offline').length,completed:ms.filter(x=>x.status==='finished').length};}
function timeStart(m){if(m.status!=='running')return null;return m.startedAt||m.started_at||(state.mode==='demo'&&m.endsAt&&m.totalSeconds?new Date(m.endsAt-m.totalSeconds*1000).toISOString():null);}
function timeEnd(m){if(m.status!=='running')return null;return m.estimatedEndAt||m.estimated_end_at||(state.mode==='demo'&&m.endsAt?m.endsAt:null);}
function timeStrip(m,compact=false){if(m.status!=='running')return '';return `<div class="machine-time-strip ${compact?'compact':''}"><span>${icon('play',13)} 세탁 시작 <strong>${formatClock(timeStart(m))}</strong></span><span>${icon('clock',13)} 예상 종료 <strong>${formatClock(timeEnd(m))}</strong></span></div>`;}
function roomSummary(){if(state.mode==='live'&&(!state.live.length||state.fetchError))return '<span class="room-summary-unavailable">실시간 데이터 확인 전 · 서버 연결 필요</span>';
 const s=stats();const times=machines().filter(m=>m.status==='running').map(remaining).filter(v=>v!==null);
 const wait=s.available>0?'지금 이용 가능':times.length?`최소 대기 ${Math.ceil(Math.min(...times)/60)}분`:'대기시간 확인 불가';
 return `<span class="room-summary-pill">${icon('check',14)} 빈 세탁기 ${s.available}대</span><span class="room-summary-pill">${icon('clock',14)} ${wait}</span>${state.mode==='demo'?'<small class="summary-demo">시연용 예시</small>':''}`;
}
function officialReportUrl(value){try{const url=new URL(value);return url.protocol==='https:'&&(url.hostname==='hknu.ac.kr'||url.hostname.endsWith('.hknu.ac.kr'))?url.href:null;}catch{return null;}}
function selectedReportUrl(){
  return officialReportUrl(state.reportUrl) ||
    'https://dormitory.hknu.ac.kr/bbs/board.php?bo_table=require&h_flag=4';
}
function currentRepairMachine(){return machines().find(m=>m.id===state.repairMachine)||machines()[0]||null;}
function heroMark(){return `<span class="brand-icon">${icon('waves',26)}</span>`;}
function header(){return `<header class="app-header container"><button class="logo-button" data-action="home" aria-label="LaundryHub 홈">${heroMark()}<span class="brand-type"><strong>Laundry<span>Hub</span></strong><small>SMART CAMPUS LAUNDRY</small></span></button><div class="header-actions"><button class="icon-button" data-action="menu" aria-label="사이드 메뉴">${icon('menu',20)}</button><span class="online-pill"><i class="online-dot ${state.offline?'dot-red':''}"></i>${state.offline?'오프라인':'CAMPUS LIFE'}</span><button class="icon-button header-alert" data-action="alerts" aria-label="알림 보기">${icon('bell',21)}${state.subscribed.size?'<span class="tiny-badge"></span>':''}</button><button class="icon-button" data-action="settings" aria-label="설정">${icon('settings',20)}</button></div></header>`;}
function footer(){return `<footer class="site-footer container"><span>© LaundryHub · Campus Project</span><span>Made for a smoother laundry day ✦</span></footer>`;}
function crumb(items){return `<nav class="breadcrumb" aria-label="현재 위치"><button data-action="school">한경국립대학교</button>${items.map(i=>`<span>${icon('chevron',14)}</span><span>${esc(i)}</span>`).join('')}</nav>`;}
function schoolScreen(){return `<main class="container main-main school-screen">
  <div class="school-layout">
    <section class="welcome-copy"><div class="eyebrow">${icon('sparkle',15)} THE FUTURE OF CAMPUS LAUNDRY</div><h1>세탁은 가볍게.<br/><span class="gradient-ink">일상은 더 자유롭게.</span></h1><p>세탁기가 비었는지 확인하려고 내려가지 않아도 돼요. LaundryHub에서 더 스마트한 기숙사 생활을 시작해 보세요.</p>
      <div class="feature-points"><span>${icon('check',16)} 실시간 세탁실 현황</span><span>${icon('check',16)} 예상 잔여시간</span><span>${icon('check',16)} 종료 알림</span></div>
      ${state.lastRoom?`<button class="quick-return" data-action="quick"><span class="quick-icon">${icon('bolt',21)}</span><span><strong>지난번 세탁실 바로가기</strong><small>나래관 (안성) · 남자 세탁실</small></span>${icon('arrow',20)}</button>`:''}
    </section>
    <section class="welcome-panel"><div class="panel-glow one"></div><div class="panel-glow two"></div><div class="floating-star star-a">✦</div><div class="floating-star star-b">✧</div><div class="welcome-washer">${washerArt('welcome','running',true)}</div><div class="floating-note"><span class="floating-note-icon">${icon('check',16)}</span><span><strong>작은 변화, 큰 편리함</strong><small>Smart laundry begins here</small></span></div></section>
  </div>
  <section class="school-picker surface"><div class="section-step">STEP 01 <span>/ 03</span></div><div class="picker-row"><div><h2>어느 학교에 다니시나요?</h2><p>학교를 선택하고 이용 가능한 세탁실을 확인해 보세요.</p></div><span class="tiny-decor">✦</span></div>
    <button class="university-choice" data-action="select-school"><span class="uni-logo"><img src="https://global.hknu.ac.kr/sites/kor/images/sub/ui_1.png" alt="한경국립대학교 공식 로고" onerror="this.onerror=null;this.src='/assets/hknu-symbol.svg'"/></span><span class="uni-details"><strong>한경국립대학교</strong><small>Hankyong National University</small></span><span class="university-trailing">${icon('arrow',21)}</span></button>
    <div class="picker-footnote">${icon('shield',16)} 회원가입은 필요하지 않습니다. 실시간 모드에서는 학교 내 위치 인증이 필요합니다.</div><div class="selection-summary">${icon('info',17)} <span>운영 대상: 나래관 남자 세탁실</span>${roomSummary()}</div>
  </section></main>`;}
function dormScreen(){return `<main class="container page-main">${crumb(['기숙사 선택'])}<div class="page-heading"><div><span class="section-step">STEP 02 <span>/ 03</span></span><h1>우리 기숙사를<br/><em>선택해 주세요.</em></h1><p>모든 기숙사를 한눈에. 현재는 나래관에서 먼저 시작해요.</p></div><div class="heading-visual">${icon('building',56)}</div></div>
  <div class="dorm-counter"><span>전체 기숙사 <strong>8</strong>개</span><span class="counter-note"><i></i> 나래관 운영 준비</span></div>
  <div class="dorm-grid">${DORMS.map((d,i)=>`<button class="dorm-card ${d.active?'dorm-active':''}" data-action="select-dorm" data-id="${d.id}" ${!d.active?'aria-label="'+d.name+' ('+d.campus+') 준비 중"':''}>
      <div class="dorm-top"><span class="dorm-icon">${icon('building',26)}</span><span class="dorm-arrow">${d.active?icon('arrow',20):icon('clock',17)}</span></div>
      <div class="dorm-name">${d.name} <span>(${d.campus})</span></div><div class="dorm-foot">${d.active?'<span class="dorm-ready"><i></i> 선택 가능</span>':'<span class="dorm-soon">서비스 준비 중</span>'}</div>
      ${d.active?`<div class="dorm-summary">${roomSummary()}</div>`:''}
    </button>`).join('')}</div>
  <div class="info-strip">${icon('info',20)} <span>다른 7개 기숙사는 목록에만 표시되며, 현재 세탁실 페이지는 나래관에서만 열립니다.</span></div>
  <button class="text-back" data-action="school">${icon('back',18)} 학교 선택으로 돌아가기</button>
  </main>`;}
function roomsScreen(){return `<main class="container page-main">${crumb(['나래관 (안성)','세탁실 선택'])}
  <div class="page-heading"><div><span class="section-step">STEP 03 <span>/ 03</span></span><h1>어느 세탁실을<br/><em>이용하시나요?</em></h1><p>나래관 · 이용할 세탁실을 선택해 주세요.</p></div><div class="heading-visual">${icon('waves',54)}</div></div>
  <section class="room-grid"><button class="room-choice room-blue" data-action="male"><span class="room-pill">LIVE / DEMO 지원</span><div class="room-art">${washerArt('roommale','running')}</div><div class="room-summary-inline">${roomSummary()}</div><div class="room-bottom"><span><strong>남자 세탁실</strong><small>실시간 현황 · 종료 알림</small></span><span class="circle-arrow">${icon('arrow',22)}</span></div></button>
   <button class="room-choice room-pink" data-action="female"><span class="room-pill">COMING SOON</span><div class="room-art">${washerArt('roomfemale','available')}</div><div class="room-bottom"><span><strong>여자 세탁실</strong><small>핑크 테마 미리보기</small></span><span class="circle-arrow">${icon('arrow',22)}</span></div></button></section>
   <div class="info-strip">${icon('info',20)} <span>현재 나래관 <strong>남자 세탁실</strong>을 1차 개발 대상으로 운영합니다. 여자 세탁실은 UI 미리보기만 제공됩니다.</span></div>
   <button class="text-back" data-action="dorms">${icon('back',18)} 기숙사 선택으로 돌아가기</button></main>`;}
function femaleScreen(){return `<main class="container page-main pink-context">${crumb(['나래관 (안성)','여자 세탁실'])}<div class="female-panel"><div class="female-sparkle">✳</div><span class="female-tag">COMING SOON · PINK EDITION</span><div class="female-art">${washerArt('pinkfemale','available',true)}</div><h1>여자 세탁실</h1><p>예쁜 핑크 테마로 준비하고 있어요.<br/>세탁실 현황 서비스는 추후 제공될 예정입니다.</p><div class="preview-message">${icon('sparkle',21)} 서비스 준비 중</div><button class="primary-button pink-button" data-action="rooms">다른 세탁실 선택 ${icon('arrow',19)}</button></div>
<div class="info-strip pink-info">${icon('info',19)} 여자 세탁실에는 현재 실시간 기기 데이터나 알림 기능이 연결되어 있지 않습니다.</div></main>`;}
function timerText(sec){if(sec===null||sec===undefined)return '--:--:--';const n=Math.max(0,Math.floor(sec));return `${String(Math.floor(n/3600)).padStart(2,'0')}:${String(Math.floor(n%3600/60)).padStart(2,'0')}:${String(n%60).padStart(2,'0')}`;}
function ring(m,small=false){const remain=remaining(m);const total=m.totalSeconds||2400;const fraction=remain===null?0:Math.max(0,Math.min(1,remain/total));const radius=small?42:48,circ=2*Math.PI*radius;return `<div class="timer-ring ${small?'timer-small':''}" aria-label="${remain===null?'예상 잔여시간 미확인':durationLabel(remain)}"><svg viewBox="0 0 120 120"><circle cx="60" cy="60" r="${radius}" class="ring-track"/><circle cx="60" cy="60" r="${radius}" class="ring-fill" data-ring-id="${esc(m.id)}" data-ring-total="${total}" data-ring-circ="${circ}" stroke-dasharray="${circ}" stroke-dashoffset="${(circ*(1-fraction)).toFixed(2)}" /></svg><div class="ring-text">${small?`<strong data-remaining="${esc(m.id)}">${remain===null?'--':Math.ceil(remain/60)}</strong><small>${remain===null?'미확인':'MIN'}</small>`:`<strong class="timer-digital" data-time-machine="${esc(m.id)}">${timerText(remain)}</strong><small class="timer-hms">hr &nbsp; min &nbsp; sec</small>`}</div></div>`;}
function machineCard(m){const status=statusInfo(m),rem=remaining(m);return `<button class="machine-card machine-card-${status.cls}" data-action="open-machine" data-id="${esc(m.id)}">
  <div class="machine-card-head"><span class="machine-number">${esc(m.name)}</span><span class="status-badge ${status.cls}"><i></i> ${status.text}</span></div>
  <div class="machine-card-main"><div class="card-machine-art">${washerArt(m.id,m.status)}</div><div class="machine-card-side">${m.status==='running'?ring(m,true):`<span class="status-illustration">${icon(m.status==='available'?'check':m.status==='finished'?'sparkle':'wifiOff',23)}</span>`}<span class="machine-secondary">${m.status==='running'?durationLabel(rem):m.status==='available'?'지금 사용 가능':m.status==='finished'?'종료 확인 필요':'기기 상태 확인 불가'}</span></div></div>
  ${m.status==='running'?cycleStages(m,true):''}
  ${timeStrip(m,true)}
  <div class="machine-card-footer"><span>${m.status==='running'?'남은 시간 확인하기':'상세 정보 보기'}</span>${icon('arrow',17)}</div>
</button>`;}
function layoutGrid(ms){
 const usable=ms.filter(m=>Number.isInteger(Number(m.layoutRow??m.layout_row))&&Number.isInteger(Number(m.layoutColumn??m.layout_column))&&Number(m.layoutRow??m.layout_row)>0&&Number(m.layoutColumn??m.layout_column)>0);
 if(!usable.length)return `<div class="empty-panel">${icon('grid',36)}<h3>세탁실 배치 정보가 없어요.</h3><p>백엔드에서 layoutRow / layoutColumn을 전송하면 배치도가 표시됩니다.</p></div>`;
 const maxRow=Math.min(8,Math.max(...usable.map(m=>Number(m.layoutRow??m.layout_row))));const maxCol=Math.min(8,Math.max(...usable.map(m=>Number(m.layoutColumn??m.layout_column))));
 const occupied=new Map();for(const m of usable){let row=Number(m.layoutRow??m.layout_row),col=Number(m.layoutColumn??m.layout_column);if(row<=8&&col<=8)occupied.set(`${row}:${col}`,m);}
 const items=[];for(let r=1;r<=maxRow;r++){for(let c=1;c<=maxCol;c++){const m=occupied.get(`${r}:${c}`);if(m){const info=statusInfo(m);items.push(`<button class="layout-machine layout-${info.cls}" data-action="open-machine" data-id="${esc(m.id)}" aria-label="${esc(m.name)} ${info.text}"><span>${icon('waves',22)}</span><strong>${esc(m.name)}</strong><small>${info.text}</small></button>`);}else items.push('<div class="layout-empty" aria-hidden="true"></div>');}}
 return `<div class="layout-panel surface"><div class="layout-heading"><span>${icon('mapPin',17)} 세탁실 배치도</span><span class="layout-door">${icon('arrow',15)} 출입구 방향 미확인</span></div><div class="layout-scroll"><div class="layout-map" style="--layout-cols:${maxCol}">${items.join('')}</div></div><div class="layout-legend"><span><i class="legend-dot is-free"></i>사용 가능</span><span><i class="legend-dot is-using"></i>사용 중</span><span><i class="legend-dot is-offline"></i>확인 불가</span></div><div class="layout-caption">${state.mode==='demo'?'데모 배치 예시이며 실제 세탁실 배치와 다를 수 있습니다.':'서버에서 받은 위치 자료입니다. 실제 위치는 현장에서 확인해 주세요.'}</div></div>`;
}
function dashboardScreen(){const ms=machines(),s=stats(),mins=ms.filter(m=>m.status==='running').map(remaining).filter(x=>x!==null);const soon=mins.length?Math.min(...mins):null;const modeTag=state.mode==='demo'?'데모 데이터':state.fetchError?'연결 오류':'실시간 연결';return `<main class="container dash-main">
   ${crumb(['나래관 (안성)','남자 세탁실'])}
   <div class="dash-page-head"><div><div class="location-eyebrow">${icon('school',16)} HKNU · ANSEONG CAMPUS</div><h1>남자 세탁실 <span class="spark-dot">✦</span></h1><p>나래관의 세탁기 현황을 한눈에 확인하세요.</p></div><div class="head-controls"><button class="head-shortcut ${state.favorites.includes('narae-male')?'fav-active':''}" data-action="toggle-favorite" aria-label="즐겨찾기 등록 또는 해제" aria-pressed="${state.favorites.includes('narae-male')}">${icon('star',17)}</button><button class="head-shortcut" data-action="repair" aria-label="고장 제보">${icon('wrench',17)}</button><button class="outline-compact" data-action="rooms">${icon('building',17)} 세탁실 변경</button><button class="icon-button raised" data-action="refresh" aria-label="새로고침">${icon('refresh',19)}</button></div></div>
   <div class="data-banner ${state.mode==='demo'?'demo':'live'}">${icon(state.mode==='demo'?'info':'wifi',18)}<span><strong>${modeTag}</strong> ${state.mode==='demo'?'· 표시되는 수치와 장비는 실제 측정 데이터가 아닙니다.':state.fetchError?'· 서버 연결 실패':`· ${state.liveUpdated?'마지막 갱신 '+formatClock(state.liveUpdated):'기기 데이터 대기 중'}`}</span><button data-action="settings">모드 변경</button></div>
   <section class="dashboard-hero"><div class="dash-hero-glow"></div><div class="hero-status"><span class="hero-kicker"><span class="pulse-light"></span> LAUNDRY OVERVIEW</span><h2>${state.mode==='live'&&s.total===0?'세탁기 연결을<br/><strong>기다리고 있어요.</strong>':`지금 <strong>${s.available}대</strong>의 세탁기가<br/>기다리고 있어요.`}</h2><p>${s.total?`총 ${s.total}대 중 ${s.available}대 사용 가능`:'실제 장비가 등록되면 현황이 표시됩니다.'}</p><div class="hero-next">${icon('clock',19)} <span>다음 세탁 종료 예상</span><b data-next-time>${soon===null?'확인 불가':durationLabel(soon)}</b></div></div><div class="hero-machine">${washerArt('dashhero',ms.some(m=>m.status==='running')?'running':'available',true)}</div><div class="hero-spark">✦</div></section>
   <section class="stats-grid" aria-label="세탁기 요약"><div class="stat-card"><span class="stat-icon stat-green">${icon('check',23)}</span><span class="stat-value">${s.available}</span><span class="stat-label">사용 가능</span></div><div class="stat-card"><span class="stat-icon stat-orange">${icon('refresh',23)}</span><span class="stat-value">${s.running}</span><span class="stat-label">사용 중</span></div><div class="stat-card"><span class="stat-icon stat-gray">${icon('wifiOff',23)}</span><span class="stat-value">${s.offline}</span><span class="stat-label">연결 안 됨</span></div></section>
   <section class="machine-section"><div class="section-heading"><div><div class="section-mini">REAL-TIME STATUS</div><h2>세탁기 현황 <span>${s.total}대</span></h2></div><button class="ghost-button" data-action="refresh">${icon('refresh',17)} 새로고침</button></div><div class="view-controls" role="group" aria-label="세탁기 보기 선택"><button data-action="view-cards" class="${state.layoutView==='cards'?'view-picked':''}" aria-pressed="${state.layoutView==='cards'}">${icon('list',17)} 카드 보기</button><button data-action="view-layout" class="${state.layoutView==='layout'?'view-picked':''}" aria-pressed="${state.layoutView==='layout'}">${icon('grid',17)} 배치도 보기</button></div>
    ${state.fetching&&state.mode==='live'&&!state.live.length?`<div class="loading-panel"><div class="loader"></div><h3>세탁기 정보를 불러오고 있어요</h3><p>잠시만요, 세탁실 상태를 확인하고 있어요.</p></div>`:
    state.mode==='live'&&state.fetchError?`<div class="empty-panel">${icon('wifiOff',42)}<h3>서버와 연결할 수 없어요</h3><p>인터넷 또는 서버 연결 상태를 확인해 주세요.</p><button class="primary-button small" data-action="refresh">${icon('refresh',17)} 다시 시도</button></div>`:
    !s.total?`<div class="empty-panel">${icon('building',42)}<h3>등록된 세탁기가 없어요</h3><p>${state.mode==='live'?'관리자가 장비를 등록하고 센서를 연결하면 여기에 표시됩니다.':'데모 장비를 다시 불러와 주세요.'}</p><button class="secondary-button" data-action="${state.mode==='live'?'settings':'reset-demo'}">${state.mode==='live'?'연결 설정 보기':'데모 초기화'}</button></div>`:
    state.layoutView==='layout'?layoutGrid(ms):`<div class="machine-grid">${ms.map(machineCard).join('')}</div>`}
    <div class="machine-hint">${icon('info',16)} 세탁기를 선택하면 예상 잔여시간과 종료 알림 설정을 볼 수 있어요.</div>
   </section>
   <section class="tip-banner"><span class="tip-badge">${icon('sparkle',24)}</span><div><strong>기다리는 시간을 더 알차게.</strong><p>세탁 종료 알림을 설정하고, 여유롭게 시간을 보내세요.</p></div><button data-action="alerts" aria-label="알림 화면">${icon('arrow',20)}</button></section>
   ${state.mode==='demo'?`<section class="demo-tools"><button class="demo-tools-header" data-action="toggle-demo"><span>${icon('settings',17)} 발표용 데모 제어판</span>${icon('chevron',18)}</button>${state.demoPanel?`<div class="demo-tools-body"><p>실제 센서 대신 장비 상태를 변경하여 UI와 알림을 시험해 볼 수 있습니다.</p><div class="demo-tool-grid"><button data-action="demo-run">세탁기 01 시작</button><button data-action="demo-finish">세탁기 02 종료</button><button data-action="test-register-push">Push 등록 테스트</button><button data-action="demo-offline">세탁기 03 연결 끊김</button><button data-action="reset-demo">초기화</button></div></div>`:''}</section>`:''}
   </main>`;}
function formatClock(iso){if(!iso)return '미확인';const d=new Date(iso);return Number.isNaN(d.getTime())?'미확인':new Intl.DateTimeFormat('ko-KR',{hour:'2-digit',minute:'2-digit',hour12:false}).format(d);}
function alertsScreen(){const subscribed=machines().filter(m=>state.subscribed.has(m.id));return `<main class="container secondary-main">${crumb(['알림'])}<div class="secondary-heading"><span class="eyebrow small">STAY IN THE LOOP</span><h1>놓치지 않는<br/><em>세탁 종료 알림.</em></h1><p>세탁기가 끝나면 알림으로 알려드릴게요.</p></div>
 <div class="notify-hero"><div class="notify-icon">${icon('bell',42)}</div><div><h2>알림 권한</h2><p>${'Notification' in window?Notification.permission==='granted'?'알림 권한이 허용되었습니다.':'Notification' in window&&Notification.permission==='denied'?'브라우저에서 알림이 차단되어 있습니다.':'알림을 받으려면 권한을 허용해야 합니다.':'이 브라우저는 알림을 지원하지 않습니다.'}</p></div><button class="secondary-button" data-action="permission">${icon('bell',16)} 권한 확인</button></div>
 <div class="surface notification-list"><div class="section-heading"><h2>알림 신청 목록</h2><span class="subtle-count">${subscribed.length}건</span></div>${subscribed.length?subscribed.map(m=>`<div class="notification-item"><span class="notification-item-icon">${icon('bell',21)}</span><span><strong>${esc(m.name)}</strong><small>종료 시 알림 · ${state.mode==='demo'?'데모':''}</small></span><button data-action="cancel-notify" data-id="${esc(m.id)}">취소</button></div>`).join(''):`<div class="no-alerts">${icon('bell',36)}<h3>신청한 알림이 없어요.</h3><p>사용 중인 세탁기를 선택해 알림을 신청해 보세요.</p><button class="primary-button small" data-action="dashboard">세탁기 보러 가기 ${icon('arrow',17)}</button></div>`}</div>
 <div class="info-strip">${icon('info',19)} <span>${state.mode==='demo'?'데모 알림은 앱이 열려 있을 때만 작동합니다.': '실시간 Web Push는 서버 VAPID 키 및 푸시 전송 서비스가 연동되어야 동작합니다. 현재 백엔드 연동이 필요합니다.'}</span></div>
 <button class="text-back" data-action="dashboard">${icon('back',18)} 세탁실로 돌아가기</button></main>`;}
function settingsScreen(){return `<main class="container secondary-main">${crumb(['설정'])}<div class="secondary-heading"><span class="eyebrow small">PREFERENCES</span><h1>더 편리한<br/><em>LaundryHub.</em></h1><p>데모와 실제 센서 연결 상태를 관리해 보세요.</p></div>
  <section class="surface settings-card language-card"><h2>언어 설정</h2><p class="settings-sub">표시 언어를 선택하세요. 변경 사항은 이 브라우저에 저장됩니다.</p>
    <div class="language-options" role="group" aria-label="언어 선택">
      <button type="button" class="language-option ${state.language==='ko'?'picked':''}" data-action="lang-ko" aria-pressed="${state.language==='ko'}"><span>🇰🇷</span><strong>한국어</strong><small>Korean</small>${state.language==='ko'?icon('check',17):''}</button>
      <button type="button" class="language-option ${state.language==='en'?'picked':''}" data-action="lang-en" aria-pressed="${state.language==='en'}"><span>🇺🇸</span><strong>English</strong><small>English</small>${state.language==='en'?icon('check',17):''}</button>
    </div>
  </section>
  <section class="surface settings-card"><h2>데이터 연결 방식</h2><p class="settings-sub">시연용 데모 데이터와 실제 센서 API 중 선택할 수 있습니다.</p><div class="mode-choices"><button class="mode-choice ${state.mode==='demo'?'picked':''}" data-action="mode-demo"><span class="mode-icon">${icon('sparkle',23)}</span><strong>데모 모드</strong><small>예시 데이터를 사용하여 UI 테스트</small>${state.mode==='demo'?`<span class="picked-indicator">${icon('check',17)}</span>`:''}</button><button class="mode-choice ${state.mode==='live'?'picked':''}" data-action="mode-live"><span class="mode-icon">${icon('wifi',23)}</span><strong>실시간 모드</strong><small>실제 센서 API 연결 (서버 설정 필요)</small>${state.mode==='live'?`<span class="picked-indicator">${icon('check',17)}</span>`:''}</button></div></section>
  <section class="surface settings-card"><h2>앱 사용 환경</h2><div class="setting-row"><span class="setting-left"><span class="setting-icon">${icon('phone',22)}</span><span><strong>홈 화면에 앱 추가</strong><small>모바일 PWA 모드로 빠르게 이용</small></span></span><button class="setting-action" data-action="install">설치 안내 ${icon('arrow',16)}</button></div><div class="setting-row"><span class="setting-left"><span class="setting-icon">${icon('bell',22)}</span><span><strong>알림 권한 확인</strong><small>기기 및 브라우저 설정</small></span></span><button class="setting-action" data-action="permission">확인 ${icon('arrow',16)}</button></div><div class="setting-row"><span class="setting-left"><span class="setting-icon">${icon('shield',22)}</span><span><strong>마지막 세탁실 바로가기</strong><small>이 브라우저에만 선택 기록 저장</small></span></span><button class="setting-action" data-action="clear-quick">기록 지우기</button></div></section>
  <section class="surface settings-card"><h2>학교 위치 인증</h2><p class="settings-sub">실시간 모드는 서버의 학교 내 위치 인증이 필요합니다.</p><div class="setting-row"><span class="setting-left"><span class="setting-icon">${icon('mapPin',22)}</span><span><strong>${validAuth()?'인증 토큰 유효':'위치 인증 필요'}</strong><small>${validAuth()?`만료: ${formatClock(state.auth.expiresAt)}`:'로그인 없이 GPS로 서버 인증'}</small></span></span><button class="setting-action" data-action="auth">${validAuth()?'재인증':'인증 화면'} ${icon('arrow',16)}</button></div>${validAuth()?'<button class="setting-action" data-action="auth-logout">인증 정보 지우기</button>':''}</section>
  <section class="surface settings-card"><h2>고장 신청 링크 설정</h2><p class="settings-sub">학교의 공식 고장 신청 페이지를 확인한 후 등록하세요. hknu.ac.kr의 HTTPS 주소만 허용합니다.</p><div class="report-link-form"><label for="official-report-input">생활관 공식 신고 페이지 URL</label><input type="url" id="official-report-input" placeholder="https://...hknu.ac.kr/..." value="${esc(state.reportUrl||'')}"/><button class="secondary-button" data-action="save-report-link">${icon('check',16)} 링크 저장</button></div></section>
  <div class="settings-note">${icon('info',18)} 백엔드 연결: <code>GET /api/rooms/narae-male</code>과 인증/푸시 API는 팀 백엔드와 계약 후 연동합니다. 자세한 방법은 README_FRONTEND.md 참고.</div>
  <button class="text-back" data-action="dashboard">${icon('back',18)} 세탁실로 돌아가기</button></main>`;}
function favoritesScreen(){const favorite=state.favorites.includes('narae-male');return `<main class="container secondary-main">${crumb(['즐겨찾기'])}<div class="secondary-heading"><span class="eyebrow small">MY LAUNDRY SPACES</span><h1>자주 찾는 세탁실,<br/><em>더 빠르게.</em></h1><p>즐겨찾기에서 원터치로 세탁실 현황을 확인하세요.</p></div><section class="surface favorites-surface"><div class="section-heading"><h2>내 즐겨찾기</h2><span class="subtle-count">${favorite?1:0}개</span></div>${favorite?`<div class="favorite-row"><div class="favorite-visual">${icon('star',25)}</div><div class="favorite-details"><strong>나래관 (안성) · 남자 세탁실</strong><small>${state.mode==='demo'?'데모 모드 · 예시 정보':'실시간 모드 · 센서 연동 필요'}</small><div class="favorite-summary">${roomSummary()}</div></div><button class="favorite-open" data-action="male">열기 ${icon('arrow',15)}</button><button class="favorite-remove" data-action="toggle-favorite" aria-label="즐겨찾기 해제">${icon('close',16)}</button></div>`:`<div class="empty-favorites">${icon('star',40)}<h3>등록된 세탁실이 없어요.</h3><p>세탁실 현황 화면에서 별표를 눌러 즐겨찾기에 추가해 보세요.</p><button class="primary-button small" data-action="dashboard">세탁실로 이동 ${icon('arrow',17)}</button></div>`}</section><div class="info-strip">${icon('info',18)} <span>현재 나래관 남자 세탁실만 선택 가능하며, 즐겨찾기는 이 브라우저에 저장됩니다.</span></div></main>`;}

function repairScreen() {
  const m = currentRepairMachine();
  const url = selectedReportUrl();
  const en = state.language === 'en';

  return `<main class="container secondary-main">
    ${crumb(['고장 제보'])}

    <div class="secondary-heading">
      <span class="eyebrow small">REPORT A PROBLEM</span>
      <h1>세탁기 고장,<br/><em>간편하게 안내받기.</em></h1>
      <p>고장 신청 시 아래 세탁기 정보를 함께 전달해 주세요.</p>
    </div>

    <section class="surface repair-panel">
      <div class="repair-top-icon">
        ${icon('wrench',29)}
      </div>

      <h2>고장 제보 안내</h2>

      <div class="repair-info">
        <div>
          <span>기숙사</span>
          <strong>나래관 (안성)</strong>
        </div>

        <div>
          <span>세탁실</span>
          <strong>남자 세탁실</strong>
        </div>

        <div>
          <label for="repair-device-select">세탁기 번호</label>
          <select id="repair-device-select" aria-label="신고할 세탁기 선택">
            ${machines().length
              ? machines().map(x =>
                `<option value="${esc(x.id)}" ${m?.id===x.id?'selected':''}>
                  ${esc(x.name)}
                </option>`
              ).join('')
              : '<option value="">기기 데이터 없음</option>'
            }
          </select>
        </div>
      </div>

      <div class="repair-actions">
        <button class="secondary-button" data-action="copy-repair">
          ${icon('copy',17)} 정보 복사
        </button>

        <button class="primary-button" data-action="open-report" ${!url?'disabled':''}>
          ${icon('external',17)} 고장 신청 페이지 열기
        </button>
      </div>

      ${url
        ? `<p class="repair-note">
            학교 공식 도메인(hknu.ac.kr)의 등록된 신청 페이지로 이동합니다.
          </p>`
        : `<div class="repair-warning">
            ${icon('alert',20)} 생활관 고장 신청 URL이 등록되지 않았습니다.
          </div>`
      }

      <div class="repair-contact">

        <h2>${en ? 'Contact by phone' : '전화 문의'}</h2>

        <p class="repair-note">
          ${en
            ? 'Tap a phone number or the call button to open your dialer.'
            : '전화번호 또는 전화하기 버튼을 누르면 전화 연결 화면이 열립니다.'
          }
        </p>

        <div class="repair-contact-card">
          <div class="repair-contact-info">
            <strong>
              ${en ? 'Narae Hall Management Office' : '나래관 운영사 사무실'}
            </strong>

            <a class="repair-phone" href="tel:07077246654">
              070-7724-6654
            </a>

            <small>
              ${en ? 'Facility and washer inquiries' : '시설 및 세탁기 고장 문의'}
            </small>
          </div>

          <a class="primary-button repair-call" href="tel:07077246654">
            ☎ ${en ? 'Call' : '전화하기'}
          </a>
        </div>

        <div class="repair-contact-card">
          <div class="repair-contact-info">
            <strong>
              ${en ? 'Student Dormitory Office' : '학생생활관 행정실'}
            </strong>

            <a class="repair-phone" href="tel:0316784803">
              031-678-4803
            </a>

            <small>
              ${en ? 'General dormitory inquiries' : '기숙사 이용 관련 문의'}
            </small>
          </div>

          <a class="primary-button repair-call" href="tel:0316784803">
            ☎ ${en ? 'Call' : '전화하기'}
          </a>
        </div>

      </div>
    </section>

    <div class="info-strip">
      ${icon('info',18)}
      <span>
        이 화면은 신고 정보를 안내하는 기능입니다.
        실제 고장 접수는 학교의 공식 홈페이지에서 진행해야 합니다.
      </span>
    </div>

    <button class="text-back" data-action="dashboard">
      ${icon('back',18)} 세탁실로 돌아가기
    </button>

  </main>`;
}
function authScreen(){return `<main class="container secondary-main">${crumb(['위치 인증'])}<div class="auth-panel surface"><div class="auth-visual">${icon('mapPin',43)}</div><span class="eyebrow small">SECURE CAMPUS ACCESS</span><h1>학교 안에서<br/><em>위치를 인증해 주세요.</em></h1><p>실시간 서비스는 한경국립대학교 이용자를 위한 기능입니다. 브라우저 위치 정보를 서버로 전송해 학교 내 이용자인지 확인합니다.</p><div class="auth-points"><span>${icon('shield',18)} 회원가입 없음</span><span>${icon('clock',18)} 서버 발급 토큰 최대 12시간</span><span>${icon('lock',18)} 위치 정보 저장하지 않음 (프론트엔드)</span></div>${state.authError?`<div class="auth-error" role="alert">${icon('alert',18)} ${esc(state.authError)}</div>`:''}<div class="auth-actions"><button class="primary-button" data-action="verify-location" ${state.authBusy?'disabled':''}>${icon('mapPin',19)} ${state.authBusy?'인증 요청 중...':'위치 인증 시작'}</button><button class="secondary-button" data-action="mode-demo">데모 모드에서 계속하기</button></div><div class="repair-warning">${icon('info',18)} 학교 범위 판정 및 12시간 인증 토큰 발급은 백엔드에서 수행합니다. 백엔드 미연결 시 실제 인증이 완료되지 않습니다. HTTPS 또는 localhost 환경이 필요합니다.</div></div></main>`;}
function drawerHtml(){return state.menuOpen?`<div class="drawer-backdrop" data-action="close-menu"><aside class="nav-drawer" role="dialog" aria-label="사이드 내비게이션"><div class="drawer-head"><strong>MENU · LaundryHub</strong><button class="icon-button" data-action="close-menu" aria-label="메뉴 닫기">${icon('close',19)}</button></div><button data-action="school">${icon('school',19)} 학교 선택</button><button data-action="dorms">${icon('building',19)} 기숙사</button><button data-action="favorites">${icon('star',19)} 즐겨찾기</button><button data-action="dashboard">${icon('waves',19)} 세탁실 현황</button><button data-action="repair">${icon('wrench',19)} 고장 제보</button><button data-action="alerts">${icon('bell',19)} 종료 알림</button><button data-action="settings">${icon('settings',19)} 설정</button><div class="drawer-footer">${state.mode==='demo'?'DEMO · 시연용 화면':'LIVE · 센서 API 연동 모드'}</div></aside></div>`:'';}
function navbar(){return `<nav class="bottom-nav" aria-label="하단 메뉴"><button class="${state.screen==='dashboard'?'nav-selected':''}" data-action="dashboard">${icon('home',22)}<span>홈</span></button><button class="${state.screen==='dorms'||state.screen==='rooms'?'nav-selected':''}" data-action="dorms">${icon('building',22)}<span>기숙사</span></button><button class="${state.screen==='favorites'?'nav-selected':''}" data-action="favorites">${icon('star',22)}<span>즐겨찾기</span></button><button class="${state.screen==='alerts'?'nav-selected':''}" data-action="alerts">${icon('bell',22)}<span>알림</span></button><button class="${state.screen==='settings'?'nav-selected':''}" data-action="settings">${icon('settings',22)}<span>설정</span></button></nav>`;}
function modalHtml(){if(!state.modal)return '';
  const m=machines().find(x=>x.id===state.modal);if(!m)return '';
  const info=statusInfo(m),active=m.status==='running',subscribed=state.subscribed.has(m.id),rem=remaining(m);
  return `<div class="modal-backdrop"><section class="machine-modal" role="dialog" aria-modal="true" aria-label="${esc(m.name)} 상세 정보"><div class="modal-handle"></div><div class="modal-header"><div><div class="section-mini">MACHINE DETAILS</div><h2>${esc(m.name)}</h2></div><button class="icon-button" data-action="close-modal" aria-label="닫기">${icon('close',21)}</button></div>
   <div class="modal-machine-view"><div>${washerArt('detail'+m.id,m.status,true)}</div><div class="modal-state"><span class="status-badge ${info.cls}"><i></i>${info.text}</span>${active?ring(m):`<div class="modal-large-icon">${icon(m.status==='available'?'check':m.status==='finished'?'sparkle':'wifiOff',36)}</div>`}</div></div>
   ${active?cycleStages(m):''}
   <div class="modal-status-row"><span>상태</span><strong>${info.text}</strong></div><div class="modal-status-row"><span>예상 잔여시간</span><strong data-modal-remaining="${esc(m.id)}">${active?durationLabel(rem):'—'}</strong></div><div class="modal-status-row"><span>마지막 센서 업데이트</span><strong>${m.lastSeen?formatClock(m.lastSeen):'정보 없음'}</strong></div>
   ${active?`<button class="primary-button wide ${subscribed?'subscribed-btn':''}" data-action="${subscribed?'cancel-notify':'notify'}" data-id="${esc(m.id)}">${icon(subscribed?'check':'bellPlus',19)} ${subscribed?'알림 신청됨 · 취소하기':'종료 알림 받기'}</button>`:
    `<div class="modal-disable-info">${icon('info',17)} ${m.status==='available'?'지금 사용할 수 있는 세탁기예요.':'사용 중인 장비에서만 종료 알림을 신청할 수 있어요.'}</div>`}
   ${active?`<div class="modal-status-row"><span>세탁 시작</span><strong>${formatClock(timeStart(m))}</strong></div><div class="modal-status-row"><span>예상 종료</span><strong>${formatClock(timeEnd(m))}</strong></div>`:''}
   <button class="repair-inline" data-action="repair" data-id="${esc(m.id)}">${icon('wrench',16)} 고장 제보 안내 ${icon('arrow',15)}</button>
   <p class="modal-footnote">${state.mode==='demo'?'DEMO · 실제 세탁기의 정보가 아닙니다.':'LIVE · 연결된 센서가 전송한 상태입니다.'}</p>
  </section></div>`;
}
function render(){
 let body=state.screen==='school'?schoolScreen():state.screen==='dorms'?dormScreen():state.screen==='rooms'?roomsScreen():state.screen==='female'?femaleScreen():state.screen==='dashboard'?dashboardScreen():state.screen==='alerts'?alertsScreen():state.screen==='favorites'?favoritesScreen():state.screen==='repair'?repairScreen():state.screen==='auth'?authScreen():settingsScreen();
 $('#app').innerHTML=`<div class="site-shell ${state.screen==='female'?'site-female':''}"><div class="background-orb orb-1"></div><div class="background-orb orb-2"></div>${header()}${body}${footer()}${navbar()}${modalHtml()}${drawerHtml()}</div>`;
 document.body.classList.toggle('modal-open',!!state.modal);
 localizePage($('#app'),state.language);
}
function navigate(screen){
  if(state.mode==='live'&&!validAuth()&&!['auth','school','settings'].includes(screen)){state.authAfter=screen;screen='auth';}
  state.screen=screen;state.modal=null;state.menuOpen=false;window.scrollTo({top:0,behavior:'instant'});render();if(screen==='dashboard'&&state.mode==='live')fetchLive();
}
function toast(message,iconName='info'){const root=$('#toast-root');root.innerHTML=`<div class="toast">${icon(iconName,18)}<span>${esc(translateUI(message,state.language))}</span></div>`;clearTimeout(toast.timer);toast.timer=setTimeout(()=>root.innerHTML='',3500);}
function normalizeMachine(m){return {...m,
 id:String(m.id??m.device_id??''),name:String(m.name??`세탁기 ${String(m.machine_number??'').padStart(2,'0')}`),
 lastSeen:m.lastSeen??m.last_received_at??null,
 layoutRow:m.layoutRow??m.layout_row??null,layoutColumn:m.layoutColumn??m.layout_column??null,
 startedAt:m.startedAt??m.started_at??null,estimatedEndAt:m.estimatedEndAt??m.estimated_end_at??null,
 phase:({세탁:'wash',헹굼:'rinse',탈수:'spin',정지:null})[m.phase??m.current_stage]??m.phase??m.current_stage??null,
 remainingSeconds:(m.remainingSeconds??m.remaining_seconds)==null?null:Number.isFinite(Number(m.remainingSeconds??m.remaining_seconds))?Number(m.remainingSeconds??m.remaining_seconds):null,
 status:({ '사용 가능':'available','사용 중':'running','확인 불가':'offline','세탁 완료':'finished'})[m.status]??m.status??'offline'};}
async function verifyLocation(){
 if(state.authBusy)return;
 if(!window.isSecureContext||!navigator.geolocation){state.authError='위치 확인은 HTTPS 또는 localhost 환경에서만 가능합니다.';render();return;}
 state.authBusy=true;state.authError='';render();
 try{
  const pos=await new Promise((resolve,reject)=>navigator.geolocation.getCurrentPosition(resolve,reject,{enableHighAccuracy:true,timeout:12000,maximumAge:0}));
  const controller=new AbortController();const timer=setTimeout(()=>controller.abort(),15000);
  let response;try{response=await fetch('/api/auth/location',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({latitude:pos.coords.latitude,longitude:pos.coords.longitude,accuracy:pos.coords.accuracy}),signal:controller.signal});}finally{clearTimeout(timer);}
  if(!response.ok){if(response.status===403)throw Error('학교 범위 밖이거나 위치 인증이 거절되었습니다.');throw Error('학교 위치 인증 서버와 연결할 수 없습니다.');}
  const data=await response.json();if(!data.token||!data.expiresAt)throw Error('서버 응답에 토큰 또는 만료시각이 없습니다.');
  const exp=new Date(data.expiresAt).getTime();if(!Number.isFinite(exp)||exp<=Date.now()||exp>Date.now()+12*60*60*1000+60_000)throw Error('서버 토큰의 유효기간을 확인할 수 없습니다.');
  state.auth={token:data.token,expiresAt:data.expiresAt};try{sessionStorage.setItem('lh:auth',JSON.stringify(state.auth));}catch{}
  state.authBusy=false;toast('학교 위치 인증이 완료되었습니다.','check');navigate(state.authAfter||'dorms');
 }catch(err){state.authError=err.code===1?'위치 권한이 거부되었습니다. 브라우저에서 위치를 허용해 주세요.':err.code===3?'위치를 확인하는 데 시간이 초과되었습니다. 다시 시도해 주세요.':err.message||'위치 인증 오류가 발생했습니다.';state.authBusy=false;render();}
}
function vapidBytes(value){const padding='='.repeat((4-value.length%4)%4),raw=atob((value+padding).replace(/-/g,'+').replace(/_/g,'/'));return Uint8Array.from(raw,c=>c.charCodeAt(0));}
async function apiRequest(url,options={}){const res=await fetch(url,{...options,headers:{...authHeaders(!!options.body),...(options.headers||{})}});if(res.status===401){clearAuth();state.authError='인증이 만료되었습니다. 위치 인증을 다시 진행해 주세요.';state.authAfter='dashboard';navigate('auth');throw Error('인증이 만료되었습니다.');}if(!res.ok)throw Error(`서버 요청 실패 (${res.status})`);return res;}
async function registerPush(){
 if(!('serviceWorker' in navigator)||!('PushManager' in window))throw Error('이 브라우저는 Web Push를 지원하지 않습니다.');
 const config=await apiRequest('/api/push/config');const data=await config.json();if(!data.publicKey)throw Error('서버 VAPID 공개키가 설정되지 않았습니다.');
 const reg=await navigator.serviceWorker.register('/sw.js');let sub=await reg.pushManager.getSubscription();
 if(!sub)sub=await reg.pushManager.subscribe({userVisibleOnly:true,applicationServerKey:vapidBytes(data.publicKey)});
 await apiRequest('/api/push/subscriptions',{method:'POST',body:JSON.stringify({subscription:sub.toJSON()})});return sub;
}
async function requestAlert(m){
 if(!m||m.status!=='running'){toast('사용 중인 세탁기만 알림을 신청할 수 있어요.');return;}
 if(state.mode==='live'&&!validAuth()){state.authAfter='dashboard';navigate('auth');return;}
 if(!await askPermission())return;
 if(state.mode==='live'){
  try{await registerPush();await apiRequest('/api/notifications/requests',{method:'POST',body:JSON.stringify({machineId:m.id,cycleId:m.cycleId??m.cycle_id??null})});}
  catch(err){toast(`Web Push 신청 실패: ${err.message}`,'alert');return;}
 }
 state.subscribed.add(m.id);state.notified.delete(m.id);saveAlerts();store.set('notified',[...state.notified]);toast(state.mode==='demo'?'데모 종료 알림을 신청했습니다.':'서버 종료 알림 신청이 완료되었습니다.','check');render();
}
async function cancelAlert(id){
 if(state.mode==='live'){try{await apiRequest('/api/notifications/requests?machineId='+encodeURIComponent(id),{method:'DELETE'});}catch(err){toast(`알림 취소 실패: ${err.message}`,'alert');return;}}
 state.subscribed.delete(id);saveAlerts();toast('알림 신청을 취소했습니다.');render();
}
async function fetchLive(){if(state.mode!=='live')return;state.fetching=true;if(state.screen==='dashboard')render();try{const res=await fetch('/api/rooms/narae-male',{cache:'no-store',headers:authHeaders()});if(res.status===401){clearAuth();state.authError='인증이 만료되었습니다.';state.authAfter='dashboard';navigate('auth');return;}if(!res.ok)throw Error('API');const data=await res.json();const previous=new Map(state.live.map(m=>[m.id,m.status]));
    state.live=Array.isArray(data.machines)?data.machines.map(normalizeMachine):[];state.liveUpdated=data.updatedAt;state.reportUrl=officialReportUrl(data.reportUrl??data.report_url)||store.get('reportUrl',null);state.fetchError=false;
    for(const m of state.live){if(m.status==='finished' && previous.get(m.id)==='running' && state.subscribed.has(m.id) && !state.notified.has(m.id)){
      state.notified.add(m.id);store.set('notified',[...state.notified]);notifyNow(m);state.subscribed.delete(m.id);saveAlerts();toast(`${m.name}의 세탁이 완료되었습니다!`,'bell');
    }}}catch{state.fetchError=true;}finally{state.fetching=false;if(state.screen==='dashboard')render();}}
function saveAlerts(){store.set('subscribed',[...state.subscribed]);}
async function askPermission(){if(!('Notification' in window)){toast('이 브라우저는 알림을 지원하지 않습니다.');return false;}
 if(!window.isSecureContext){toast('알림은 localhost 또는 HTTPS 환경에서 사용할 수 있어요.');return false;}
 if(Notification.permission==='granted')return true;
 if(Notification.permission==='denied'){toast('브라우저 설정에서 알림 차단을 해제해 주세요.');return false;}
 try{const permission=await Notification.requestPermission();if(permission==='granted'){toast('알림 권한이 허용되었습니다.','check');return true;} toast('알림 권한이 허용되지 않았습니다.');return false;}catch{toast('알림 권한을 요청할 수 없습니다.');return false;}}
async function notifyNow(m){if(Notification.permission!=='granted')return;const title=translateUI('LaundryHub · 세탁 종료',state.language);const opts={body:translateUI(`${m.name}의 세탁이 완료되었습니다. 세탁물을 확인해 주세요.`,state.language),icon:'/assets/laundryhub-icon.svg',tag:'done-'+m.id};try{if('serviceWorker' in navigator){const reg=await navigator.serviceWorker.ready;await reg.showNotification(title,opts);}else new Notification(title,opts);}catch{try{new Notification(title,opts);}catch{}}}
function completeDemo(m){if(!m||m.status!=='running')return; m.status='finished';m.remainingSeconds=0;delete m.endsAt;if(state.subscribed.has(m.id)&&!state.notified.has(m.id)){state.notified.add(m.id);store.set('notified',[...state.notified]);notifyNow(m);state.subscribed.delete(m.id);saveAlerts();toast(`${m.name}의 세탁이 완료되었습니다!`,'bell');}if(state.screen==='dashboard'||state.modal||state.screen==='alerts')render();}
function tick(){if(state.mode==='demo'){for(const m of state.demo){if(m.status==='running'&&remaining(m)<=0)completeDemo(m);}}
 for(const el of document.querySelectorAll('[data-remaining]')){const m=machines().find(x=>x.id===el.dataset.remaining);if(m)el.textContent=remaining(m)===null?'--':Math.ceil(remaining(m)/60);}
 for(const el of document.querySelectorAll('[data-modal-remaining]')){const m=machines().find(x=>x.id===el.dataset.modalRemaining);if(m)el.textContent=translateUI(durationLabel(remaining(m)),state.language);}
 for(const el of document.querySelectorAll('[data-ring-id]')){const m=machines().find(x=>x.id===el.dataset.ringId);if(!m)continue;const sec=remaining(m),fraction=sec===null?0:Math.max(0,Math.min(1,sec/Number(el.dataset.ringTotal)));el.style.strokeDashoffset=(Number(el.dataset.ringCirc)*(1-fraction)).toFixed(2);}
 for(const el of document.querySelectorAll('[data-time-machine]')){const m=machines().find(x=>x.id===el.dataset.timeMachine);if(m)el.textContent=timerText(remaining(m));}
 for(const node of document.querySelectorAll('[data-cycle-machine]')){const m=machines().find(x=>x.id===node.dataset.cycleMachine);if(!m)continue;const ph=currentPhase(m),index=WASH_PHASES.indexOf(ph);const lbl=node.querySelector('[data-cycle-current]');if(lbl)lbl.textContent=translateUI(ph?`현재: ${phaseName(ph)}`:'현재 단계 확인 중',state.language);for(const step of node.querySelectorAll('[data-phase]')){const i=WASH_PHASES.indexOf(step.dataset.phase);step.classList.toggle('is-current',i===index);step.classList.toggle('is-complete',index>=0&&i<index);}}
 const next=$('[data-next-time]');if(next){const r=machines().filter(m=>m.status==='running').map(remaining).filter(x=>x!==null);next.textContent=translateUI(r.length?durationLabel(Math.min(...r)):'확인 불가',state.language);}
}
function setMode(next){if(state.mode===next)return;state.mode=next;store.set('mode',next);state.modal=null;state.live=[];state.liveUpdated=null;state.fetchError=false;state.subscribed.clear();state.notified.clear();saveAlerts();store.set('notified',[]);toast(next==='demo'?'데모 모드로 전환했습니다.':'실시간 센서 모드로 전환했습니다.','check');render();if(next==='live'){state.authAfter='dashboard';navigate('dashboard');}}
function demoUpdate(type){if(state.mode!=='demo')return;
 if(type==='reset-demo'){state.demo=demoSeed();state.subscribed.clear();state.notified.clear();saveAlerts();store.set('notified',[]);toast('데모 상태를 초기화했습니다.','check');}
 else if(type==='demo-run'){const m=state.demo[0];m.status='running';m.totalSeconds=42*60;m.endsAt=Date.now()+19*60*1000;m.lastSeen=new Date().toISOString();m.startedAt=new Date(m.endsAt-m.totalSeconds*1000).toISOString();toast('세탁기 01을 사용 중으로 변경했습니다.');}
 else if(type==='demo-finish'){completeDemo(state.demo[1]);toast('세탁기 02를 종료 상태로 변경했습니다.');}
 else if(type==='demo-offline'){const m=state.demo[2];m.status='offline';delete m.endsAt;toast('세탁기 03을 연결 안 됨 상태로 변경했습니다.');}
 render();
}
async function installPWA(){if(state.installPrompt){state.installPrompt.prompt();await state.installPrompt.userChoice;state.installPrompt=null;return;}
 toast('설치: iPhone은 Safari 공유 → 홈 화면에 추가 / Android는 브라우저 메뉴 → 앱 설치');}
function closeModal(){state.modal=null;render();}
async function onAction(a,id){switch(a){
 case 'school':navigate('school');break;
 case 'home':navigate(state.lastRoom?'dashboard':'school');break;
 case 'menu':state.menuOpen=!state.menuOpen;render();break;
 case 'close-menu':state.menuOpen=false;render();break;
 case 'select-school':state.selectedSchool=true;navigate('dorms');break;
 case 'dorms':navigate('dorms');break;
 case 'select-dorm':if(id==='narae'){state.selectedDorm=id;navigate('rooms');}else toast('이 기숙사는 아직 준비 중이에요. 나래관을 선택해 주세요.');break;
 case 'rooms':navigate('rooms');break;
 case 'male':state.room='male';state.lastRoom='male';store.set('lastRoom','male');navigate('dashboard');break;
 case 'female':navigate('female');break;
 case 'quick':state.room='male';navigate('dashboard');break;
 case 'dashboard':navigate(state.lastRoom?'dashboard':'rooms');break;
 case 'alerts':navigate('alerts');break;
 case 'favorites':navigate('favorites');break;
 case 'toggle-favorite':state.favorites=state.favorites.includes('narae-male')?[]:['narae-male'];store.set('favorites',state.favorites);toast(state.favorites.length?'즐겨찾기에 추가했습니다.':'즐겨찾기에서 해제했습니다.','star');render();break;
 case 'view-layout':case 'view-cards':state.layoutView=a==='view-layout'?'layout':'cards';store.set('layoutView',state.layoutView);render();break;
 case 'repair':state.repairMachine=id||state.repairMachine||machines()[0]?.id||null;navigate('repair');break;
 case 'copy-repair':{const m=currentRepairMachine();const str=`기숙사: 나래관 (안성)\n세탁실: 남자 세탁실\n세탁기: ${m?.name||'미확인'}`;try{await navigator.clipboard.writeText(str);toast('고장 신고 정보가 복사되었습니다.','check');}catch{toast('클립보드 복사 권한을 확인해 주세요.');}break;}
 case 'open-report':{const url=selectedReportUrl();if(!url){toast('공식 신고 URL이 설정되지 않았습니다.');break;}window.open(url,'_blank','noopener,noreferrer');break;}
 case 'save-report-link':{const value=$('#official-report-input')?.value?.trim()||'';if(value&&!officialReportUrl(value)){toast('hknu.ac.kr의 공식 HTTPS 링크만 등록할 수 있습니다.','alert');break;}state.reportUrl=officialReportUrl(value);store.set('reportUrl',state.reportUrl);toast(value?'신고 링크가 저장되었습니다.':'신고 링크가 삭제되었습니다.','check');render();break;}
 case 'auth':state.authAfter='dashboard';navigate('auth');break;
 case 'verify-location':await verifyLocation();break;
 case 'auth-logout':clearAuth();toast('위치 인증 정보를 지웠습니다.','check');render();break;
 case 'settings':navigate('settings');break;
 case 'refresh':if(state.mode==='demo'){toast('데모 데이터는 1초마다 자동 갱신됩니다.','check');render();}else await fetchLive();break;
 case 'lang-ko':case 'lang-en':state.language=a==='lang-en'?'en':'ko';store.set('language',state.language);render();toast(state.language==='en'?'Language set to English.':'표시 언어가 한국어로 변경되었습니다.','check');break;
 case 'mode-demo':setMode('demo');break;
 case 'mode-live':setMode('live');break;
 case 'open-machine':state.modal=id;render();break;
 case 'close-modal':closeModal();break;
 case 'permission':if(await askPermission()){toast('알림을 받을 수 있습니다.','check');render();}break;

case 'test-register-push':
  try {
    if (!await askPermission()) break;
    await registerPush();
    toast('Push subscription registered!', 'check');
  } catch (err) {
    toast('Push registration failed: ' + err.message, 'alert');
  }
  break;

 case 'notify':await requestAlert(machines().find(x=>x.id===id));break;
 case 'cancel-notify':await cancelAlert(id);break;
 case 'toggle-demo':state.demoPanel=!state.demoPanel;render();break;
 case 'demo-run':case 'demo-finish':case 'demo-offline':case 'reset-demo':demoUpdate(a);break;
 case 'clear-quick':state.lastRoom=null;store.set('lastRoom',null);toast('최근 세탁실 기록을 지웠습니다.');render();break;
 case 'install':await installPWA();break;
 default:break;
}}
document.addEventListener('click',e=>{if(e.target.classList.contains('modal-backdrop')){closeModal();return;}const action=e.target.closest('[data-action]');if(!action)return; e.preventDefault();onAction(action.dataset.action,action.dataset.id);});
document.addEventListener('change',e=>{if(e.target.id==='repair-device-select'){state.repairMachine=e.target.value;}});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&state.modal)closeModal();else if(e.key==='Escape'&&state.menuOpen){state.menuOpen=false;render();}});
window.addEventListener('online',()=>{state.offline=false;toast('인터넷 연결이 복구되었습니다.','wifi');render();if(state.mode==='live')fetchLive();});
window.addEventListener('offline',()=>{state.offline=true;toast('오프라인 상태입니다. 캐시된 화면을 사용할 수 있어요.');render();});
window.addEventListener('beforeinstallprompt',e=>{e.preventDefault();state.installPrompt=e;});
if('serviceWorker' in navigator)window.addEventListener('load',()=>navigator.serviceWorker.register('/sw.js').catch(()=>{}));
window.addEventListener('load',()=>{setTimeout(()=>document.getElementById('splash-screen')?.classList.add('splash-hidden'),650);});
setInterval(tick,1000);
setInterval(()=>{if(state.screen==='dashboard'&&state.mode==='live'&&!state.fetching)fetchLive();},12000);
render();
