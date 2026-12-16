import type { Atlas } from "./atlas";
import { cap } from "./backbone";
import type { MemoryGraphOverlay } from "./memory";

type Point = { x: number; y: number };
export type GraphView = {
  selected: number;
  hover: number;
  visible: Set<number>;
  matches: Set<number> | null;
  path: number[];
  labels: boolean;
  edges: boolean;
  memory?: MemoryGraphOverlay | null;
};

const anchors = [
  [554, 361], [316, 305], [488, 163], [817, 203], [812, 509],
  [310, 543], [549, 566], [989, 341], [145, 395], [675, 140],
] as const;
const tau = Math.PI * 2;
const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);
function random(seed: number) {
  return () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 4294967296;
  };
}

// A repeatable, hierarchical starting layout. Sparse local relaxation keeps small
// nodes separate without letting unrelated communities drift across the scene.
export function positionNodes(atlas: Atlas): Point[] {
  const rand = random(713);
  const pts: Point[] = [];
  const nodes = [...atlas.nodes].sort((a,b) => a.level - b.level);
  const directions: number[] = [];
  for (const n of nodes) {
    const [x, y] = anchors[n.group % anchors.length]!;
    if (n.level === 0) {
      pts[n.id] = {x, y};
      continue;
    }
    const parent = n.neighbors.find(i => atlas.nodes[i]!.level === n.level-1);
    const base = parent === undefined ? {x, y} : pts[parent]!;
    const theta = n.level === 1 ? rand()*tau : (directions[parent!] ?? 0)+(rand()-.5)*3.9;
    directions[n.id] = theta;
    const r = (n.level === 1 ? 28 : n.level === 2 ? 18 : 8) + rand() * (n.level === 3 ? 41 : 66);
    pts[n.id] = {x:base.x + Math.cos(theta)*r, y:base.y + Math.sin(theta)*r*.9};
  }
  for (let turn=0;turn<52;turn++) {
    const cells = new Map<number,number[]>();
    for (const n of nodes) {
      const a = pts[n.id]!;
      const [x,y] = anchors[n.group % anchors.length]!;
      if (n.level) {
        const d = Math.hypot(a.x-x, a.y-y);
        const f = d > 186 ? .052 : .003;
        a.x += (x-a.x)*f;
        a.y += (y-a.y)*f;
        const parent = pts[n.neighbors[0]!]!;
        if (parent) {
          const attract = distance(parent,a)>80 ? .026 : .003;
          a.x += (parent.x-a.x)*attract;
          a.y += (parent.y-a.y)*attract;
        }
      }
      const cell = Math.floor(a.x/28) + Math.floor(a.y/28)*128;
      for (const off of [-129,-128,-127,-1,0,1,127,128,129]){
        for (const j of cells.get(cell+off) ?? []) {
          const b = pts[j]!, min = n.level === 1 ? 26 : 15;
          const d = Math.max(.001,distance(a,b));
          if (d>=min) continue;
          const weight = (min-d)*.27/d;
          const dx = (a.x-b.x)*weight, dy = (a.y-b.y)*weight;
          if(n.level) {a.x += dx; a.y += dy}
          if(atlas.nodes[j]!.level) {b.x -= dx; b.y -= dy}
        }
      }
      if (!cells.has(cell)) cells.set(cell,[]);
      cells.get(cell)!.push(n.id);
      if (a.x<340 && a.y<181) a.y += (181-a.y)*.17;
      if (a.x<355 && a.y>624) a.y += (624-a.y)*.16;
      a.x = cap(a.x, 33+rand()*5,1128-rand()*6);
      a.y = cap(a.y, 48+rand()*4,684-rand()*7);
    }
  }
  return pts;
}

export function createMap(canvas:HTMLCanvasElement, atlas: Atlas) {
  const ctx=canvas.getContext("2d",{alpha:false})!;
  const surface=document.createElement("canvas");
  const base=surface.getContext("2d",{alpha:false})!;
  const points=positionNodes(atlas);
  const original=points.map(a=>({...a}));
  const colors=atlas.nodes.map(n=>atlas.groups[n.group]!.color);
  const offset={x:0,y:0};
  let w=1,h=1,dpr=1,fit=1,zoom=1,dirty=true;
  const scale=()=>fit*zoom;
  const project=(a:Point) => ({x:(a.x-580)*scale()+w/2+offset.x, y:(a.y-364)*scale()+h*.51+offset.y});
  const projected=(id:number)=>project(points[id]!);
  const pulsePaths:{a:Point;b:Point;k:Point;ink:string;rate:number;delay:number}[]=[];
  let last:GraphView | undefined;
  function size(width:number,height:number) {
    w=width; h=height;
    dpr=Math.min(2,window.devicePixelRatio || 1);
    canvas.width=surface.width=Math.max(1,Math.round(w*dpr));
    canvas.height=surface.height=Math.max(1,Math.round(h*dpr));
    fit=Math.min(w/1160,h/732);
    dirty=true;
  }
  function pan(dx:number,dy:number) {
    offset.x=cap(offset.x+dx,-w*.5-scale()*530,w*.5+scale()*530);
    offset.y=cap(offset.y+dy,-h*.5-scale()*290,h*.5+scale()*290);
    dirty=true;
  }
  function magnify(target:number,x=w/2,y=h*.51) {
    const z=cap(target,.42,6);
    const ratio=1-z/zoom;
    zoom=z;
    pan((x-w/2-offset.x)*ratio,(y-h*.51-offset.y)*ratio);
    return z;
  }
  function center(id:number,z:number){
    const p=points[id]!;
    zoom=cap(z,.42,6);
    offset.x=(580-p.x)*scale();
    offset.y=(364-p.y)*scale();
    dirty=true;
  }
  function reset(layout=false){
    if(layout)points.forEach((a,i)=>Object.assign(a,original[i]));
    zoom=1;
    offset.x=offset.y=0;
    dirty=true;
  }
  function frame(ids:Set<number>){
    let left=Infinity,top=Infinity,right=-Infinity,bottom=-Infinity;
    for(const id of ids){
      const p=points[id]!;
      left=Math.min(left,p.x);right=Math.max(right,p.x);
      top=Math.min(top,p.y);bottom=Math.max(bottom,p.y);
    }
    const padX=Math.min(80,w*.14),padY=Math.min(105,h*.22);
    zoom=cap(Math.min((w-2*padX)/Math.max(1,right-left),(h-2*padY)/Math.max(1,bottom-top))/fit,.42,3.8);
    offset.x=(580-(left+right)*.5)*scale();
    offset.y=(364-(top+bottom)*.5)*scale();
    dirty=true;
    return zoom;
  }
  function drag(id:number,dx:number,dy:number){
    const a=points[id]!;
    a.x+=dx/scale();a.y+=dy/scale();
    dirty=true;
  }
  const boxes:{x:number;y:number;width:number;height:number;id:number}[]=[];
  function hit(at:Point,visible:Set<number>) {
    const label=boxes.find(b=>at.x>=b.x&&at.x<=b.x+b.width&&at.y>=b.y&&at.y<=b.y+b.height);
    if(label&&visible.has(label.id))return label.id;
    let best=-1, d=Infinity;
    for(const id of visible){
      const size=atlas.nodes[id]!.level===0?12:8;
      const diff=distance(projected(id),at);
      if(diff<size && diff<d){best=id;d=diff}
    }
    return best;
  }
  const stamps=atlas.groups.map(g=>{
    const stamp=document.createElement("canvas");
    stamp.width=stamp.height=80;
    const c=stamp.getContext("2d")!, light=c.createRadialGradient(40,40,0,40,40,40);
    for(const [at,op] of [[0,"ff"],[.11,"8f"],[.28,"47"],[.62,"0e"],[1,"00"]] as const){
      light.addColorStop(at,g.color+op);
    }
    c.fillStyle=light;c.fillRect(0,0,80,80);
    return stamp;
  });
  function pin(c:CanvasRenderingContext2D,p:Point,r:number,color:string) {
    c.beginPath();c.arc(p.x,p.y,r,0,tau);c.fillStyle=color;c.fill();
  }
  function backdrop(){
    const g=base.createRadialGradient(w*.49,h*.51,0,w*.5,h*.51,Math.max(w,h)*.6);
    g.addColorStop(0,"#171616");g.addColorStop(1,"#0c0c0c");
    base.globalAlpha=1;
    base.fillStyle=g;base.fillRect(0,0,w,h);
    base.fillStyle="#ffffff0c";
    const step=cap(23*scale(),17,36);
    for(let x=offset.x%step;x<w;x+=step)for(let y=offset.y%step;y<h;y+=step)base.fillRect(x,y,1,1);
  }
  function cache(v:GraphView) {
    last=v;dirty=false;
    base.setTransform(dpr,0,0,dpr,0,0);
    backdrop();
    const positions=points.map(project);
    const focus=v.hover>=0?v.hover:v.selected;
    const direct=new Set(atlas.nodes[focus]?.neighbors??[]);
    const route=new Set(v.path);
    const zoomFactor=cap(Math.sqrt(scale()),.69,1.9);
    const manyMatches=(v.matches?.size??0)>6;
    const onPath=(id:number)=>v.path.length?route.has(id):v.matches?v.matches.has(id):true;
    pulsePaths.length=0;
    for(const vertex of atlas.nodes) {
      if(vertex.level>0 || !v.visible.has(vertex.id))continue;
      const a=positions[vertex.id]!,r=204*scale();
      base.globalAlpha=onPath(vertex.id)?.165:.05;
      base.drawImage(stamps[vertex.group]!,a.x-r,a.y-r,r*2,r*2);
    }
    const mem = v.memory ?? null;
    base.globalCompositeOperation="lighter";
    atlas.edges.forEach(([i,j],idx)=>{
      if(!v.visible.has(i)||!v.visible.has(j))return;
      const routeEdge=route.has(i)&&route.has(j);
      const traversedEdge=!!mem?.traversedEdges.has(idx);
      const supEdge=!!mem?.supersededEdges.has(idx);
      const active=i===focus||j===focus;
      if(!v.edges&&!routeEdge&&!traversedEdge)return;
      const a=positions[i]!,b=positions[j]!;
      const u=atlas.nodes[i]!,s=atlas.nodes[j]!;
      const cross=u.group!==s.group;
      const strand=(cross?.082:.09)*Math.sin(idx*19);
      const k={x:(a.x+b.x)*.5+(a.y-b.y)*strand,y:(a.y+b.y)*.5+(b.x-a.x)*strand};
      const tone=routeEdge?"#fff1c1":traversedEdge?"#63d297":supEdge?"#a65a62":active?colors[focus]!:colors[i]!;
      const marked=onPath(i)||onPath(j);
      base.strokeStyle=tone;
      base.globalAlpha=routeEdge?.96:traversedEdge?.88:supEdge?.24:!marked?.043:active?.58:v.hover>=0?.1:cross?.234:.235;
      base.lineWidth=(routeEdge?2.3:traversedEdge?1.95:active?1.08:supEdge?.72:cross?.76:.78)*zoomFactor;
      if(supEdge)base.setLineDash([4,4]);
      base.beginPath();base.moveTo(a.x,a.y);base.quadraticCurveTo(k.x,k.y,b.x,b.y);base.stroke();
      if(supEdge)base.setLineDash([]);
      if(routeEdge || traversedEdge || (!supEdge && marked && (active||cross||idx%21===0))){
        pulsePaths.push({a,b,k,ink:tone,delay:(idx*.618)%1,rate:(routeEdge||traversedEdge?.48:.12)+(idx%13)/90});
      }
      if(mem && (traversedEdge || active) && v.labels){
        const rel=mem.edgeLabels.get(idx);
        if(rel){
          base.save();
          base.globalCompositeOperation="source-over";
          base.globalAlpha=traversedEdge?.92:.7;
          base.font="10px Consolas, monospace";
          base.fillStyle=traversedEdge?"#63d297":supEdge?"#c47c83":"#c9c5bc";
          base.textAlign="center";base.textBaseline="middle";
          base.fillText(rel,k.x,k.y-5);
          base.restore();
        }
      }
    });
    for(const id of v.visible) {
      const node=atlas.nodes[id]!,p=positions[id]!;
      if(p.x<-30||p.x>w+30||p.y<-30||p.y>h+30) continue;
      const hub=node.level===0;
      const match=v.matches?.has(id);
      const isAnchor=!!mem?.anchors.has(id);
      const isRetrieved=!!mem?.retrieved.has(id);
      const isSup=!!mem?.superseded.has(id);
      const key=id===focus||id===v.selected||route.has(id)||isAnchor||(!manyMatches&&match);
      const lit=!isSup && onPath(id)&&(v.hover<0||direct.has(id)||key||isRetrieved);
      const r=(isAnchor?5.2:isRetrieved?3.8:key?4.7:hub?3.5:node.level===1?2.35:match?1.95:node.level===2?1.52:1.04)*zoomFactor;
      const halo=r*(isAnchor?9.5:isRetrieved?7.2:key?8:hub?7:4);
      base.globalAlpha=isSup?.12:isAnchor?.96:isRetrieved?.82:key?.93:lit?hub?.75:match?.59:.43:.1;
      base.drawImage(stamps[node.group]!,p.x-halo,p.y-halo,halo*2,halo*2);
      base.globalAlpha=isSup?.36:key||isRetrieved?1:lit?.94:.28;
      pin(base,p,r,isAnchor?"#ffd166":isRetrieved?"#63d297":isSup?"#8c5258":colors[id]!);
      if(hub||key||node.level===1||isRetrieved)pin(base,p,r*.56,isSup?"#382225":"#f7f4e3");
      if(isAnchor){
        base.strokeStyle="#fff1c1";base.lineWidth=1.5;base.globalAlpha=.95;
        base.beginPath();base.arc(p.x,p.y,r+4.5,0,tau);base.stroke();
      } else if(isSup){
        base.strokeStyle="#c47c83";base.lineWidth=1;base.globalAlpha=.65;
        base.setLineDash([2,2]);base.beginPath();base.arc(p.x,p.y,r+3,0,tau);base.stroke();base.setLineDash([]);
      }
    }
    base.globalCompositeOperation="source-over";base.globalAlpha=1;
    boxes.length=0;
    const candidates=[v.hover,...v.path,v.selected,...(mem?[...mem.anchors,...mem.retrieved]:[]),...(v.matches??[]),...v.visible];
    const seen=new Set<number>();
    const compactGraph = !!mem && atlas.nodes.length <= 80;
    for(const id of candidates){
      if(!v.visible.has(id)||seen.has(id))continue;
      seen.add(id);
      const a=positions[id]!,node=atlas.nodes[id]!;
      const isAnchor = !!mem?.anchors.has(id);
      const isRetrieved = !!mem?.retrieved.has(id);
      const isSup = !!mem?.superseded.has(id);
      const important=id===v.hover||id===v.selected||route.has(id)||isAnchor;
      if(!important&&(!v.labels||!onPath(id)||(!compactGraph&&!isRetrieved&&node.level>(zoom>3?2:zoom>1.6?1:0))))continue;
      if(!important&&w<520&&node.level===0&&id%2)continue;
      const fs=cap(w/93,11,16);
      base.font=(important?"bold ":"")+fs+'px Consolas, monospace';
      const text=isSup?`${node.label} ×`:node.label;
      const width=base.measureText(text).width+16;
      if(a.x<0||a.x>w||a.y<0||a.y>h)continue;
      const x=cap(a.x-width/2,4,Math.max(4,w-width-4));
      const usable=(y:number)=>y>=3&&y+fs+13<h&&!(x<256&&y<151)&&!(x<382&&y>h-68)
        &&!boxes.some(b=>Math.abs(b.y-y)<fs+14&&x<b.x+b.width+6&&x+width+6>b.x);
      const positionsY=[a.y-fs-24,a.y+12,a.y-fs*2-38,a.y+fs+26];
      const y=positionsY.slice(0,important||isRetrieved?4:2).find(usable);
      if(y===undefined)continue;
      boxes.push({x,y,width,height:fs+10,id});
      base.beginPath();base.roundRect(x,y,width,fs+10,5);
      base.fillStyle=isAnchor?"#ffd166":important?colors[id]!:"#0e0e0ee8";base.fill();
      base.fillStyle=isAnchor||important?"#10110f":isRetrieved?"#63d297":isSup?"#c47c83":colors[id]!;
      base.textBaseline="middle";base.fillText(text,x+8,y+fs/2+5);
    }
  }
  function render(v:GraphView,time:number) {
    if(last!==v || dirty)cache(v);
    ctx.setTransform(1,0,0,1,0,0);ctx.drawImage(surface,0,0);
    ctx.setTransform(dpr,0,0,dpr,0,0);ctx.globalCompositeOperation="lighter";
    for(const s of pulsePaths){
      const t=(time*s.rate+s.delay)%1,f=1-t;
      const p={x:f*f*s.a.x+2*f*t*s.k.x+t*t*s.b.x,y:f*f*s.a.y+2*f*t*s.k.y+t*t*s.b.y};
      ctx.globalAlpha=Math.sin(t*Math.PI)*.82;
      pin(ctx,p,1.12,s.ink);
    }
    if(v.memory){
      ctx.strokeStyle="#ffd166";
      for(const aid of v.memory.anchors){
        if(!v.visible.has(aid))continue;
        const a=projected(aid);
        const f=(time*.55)%1;
        ctx.globalAlpha=.75-f*.7;ctx.lineWidth=1.2;
        ctx.beginPath();ctx.arc(a.x,a.y,8+f*17,0,tau);ctx.stroke();
      }
    }
    if(v.visible.has(v.selected)){
      const a=projected(v.selected);
      ctx.strokeStyle=colors[v.selected]!;
      for(let i=0;i<2;i++){
        const f=(time*.48+i*.5)%1;
        ctx.globalAlpha=.88-f*.84;ctx.lineWidth=1;
        ctx.beginPath();ctx.arc(a.x,a.y,7+f*19,0,tau);ctx.stroke();
      }
    }
    ctx.globalAlpha=1;ctx.globalCompositeOperation="source-over";
  }
  return {size,render,pan,drag,hit,reset,center,frame,magnify,zoom:()=>zoom};
}