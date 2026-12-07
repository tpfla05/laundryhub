const CACHE = 'laundryhub-shell-v6';
const SHELL = ['/', '/index.html', '/styles.css', '/v3.css', '/app.js', '/i18n.js', '/assets/washer-idle.webp', '/assets/washer-spinning.gif', '/manifest.webmanifest', '/assets/laundryhub-icon.svg', '/assets/hknu-symbol.svg'];
self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', event => {
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.origin !== location.origin || url.pathname.startsWith('/api/')) return;
  if (event.request.mode === 'navigate') {
    event.respondWith(fetch(event.request).then(res => { const copy = res.clone(); caches.open(CACHE).then(c => c.put('/', copy)); return res; }).catch(() => caches.match('/')));
    return;
  }
  event.respondWith(caches.match(event.request).then(cached => cached || fetch(event.request)));
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil(self.clients.matchAll({type:'window', includeUncontrolled:true}).then(clients => {
    const target = clients.find(c => c.url.startsWith(self.location.origin));
    return target ? target.focus() : self.clients.openWindow('/');
  }));
});

// Real server-push delivery only; this does not schedule or fabricate completion events.
self.addEventListener('push', event => {
  let data={};
  try{data=event.data?.json()||{};}catch{data={body:event.data?.text()||''};}
  const title=typeof data.title==='string' ? data.title.slice(0,100):'LaundryHub · 세탁 종료';
  const body=typeof data.body==='string' ? data.body.slice(0,220):'세탁이 완료되었습니다. 세탁물을 확인해 주세요.';
  event.waitUntil(self.registration.showNotification(title,{body,icon:'/assets/laundryhub-icon.svg',badge:'/assets/laundryhub-icon.svg',tag:String(data.tag||'laundry-complete'),data:{url:'/'} }));
});
