// Frontend-only development server; no backend/IoT state stored here.
// Backend is proxied at LAUNDRYHUB_BACKEND_URL (default: http://127.0.0.1:3000).
import http from 'node:http';
import https from 'node:https';
import fs from 'node:fs';
import {promises as fsp} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const root = path.dirname(fileURLToPath(import.meta.url));
const publicDir = path.join(root, 'public');
const port = Number(process.env.PORT || 5173);
const backend = new URL(process.env.LAUNDRYHUB_BACKEND_URL || 'http://127.0.0.1:3000');
const types={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8','.svg':'image/svg+xml','.png':'image/png','.gif':'image/gif','.webp':'image/webp','.json':'application/json; charset=utf-8','.webmanifest':'application/manifest+json'};
const sendJSON=(res,status,data)=>{res.writeHead(status,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store'});res.end(JSON.stringify(data));};

const server=http.createServer(async (req,res)=>{
  let url;
  try {url=new URL(req.url,'http://localhost');}
  catch {return sendJSON(res,400,{error:'Invalid request URL'});}
  if (url.pathname.startsWith('/api/')) {
    const destination=new URL(url.pathname+url.search,backend);
    const transport=destination.protocol==='https:'?https:http;
    const proxy=transport.request(destination,{method:req.method,headers:{...req.headers,host:destination.host}},upstream=>{
      res.writeHead(upstream.statusCode||502,upstream.headers);
      upstream.pipe(res);
    });
    proxy.on('error',()=>{
      if(!res.headersSent)sendJSON(res,502,{error:'Backend unavailable',backend:backend.origin});
      else res.end();
    });
    req.pipe(proxy);
    return;
  }
  if(req.method!=='GET'&&req.method!=='HEAD') return sendJSON(res,405,{error:'Method not allowed'});
  const candidate=path.resolve(publicDir,'.'+decodeURIComponent(url.pathname==='/'?'/index.html':url.pathname));
  if(!candidate.startsWith(publicDir+path.sep))return sendJSON(res,403,{error:'Forbidden'});
  try {
    const stat=await fsp.stat(candidate);
    if(!stat.isFile())return sendJSON(res,404,{error:'Not found'});
    const ext=path.extname(candidate);
    res.writeHead(200,{'Content-Type':types[ext]||'application/octet-stream','Cache-Control':'no-store','X-Content-Type-Options':'nosniff'});
    if(req.method==='HEAD') res.end(); else fs.createReadStream(candidate).pipe(res);
  }catch{sendJSON(res,404,{error:'File not found'});}
});
server.listen(port,'0.0.0.0',()=>{
  console.log(`LaundryHub frontend: http://localhost:${port}`);
  console.log(`Live API proxy -> ${backend.origin} (demo mode does not require backend)`);
  console.log('Ctrl+C to stop.');
});
