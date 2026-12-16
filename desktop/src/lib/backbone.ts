import { t } from "./i18n";

export type View = "iso" | "axial" | "open";
export interface Show { fibers: boolean; tree: boolean; labels: boolean }
export type Camera = { yaw:number; pitch:number; zoom:number; span:number };
export interface LiveBackboneDrive {
  active: boolean;
  typing: number;
  prefill: number;
  tokenId: number;
  prob: number;
  entropy: number;
  reasoning: boolean;
  decodeNorm: number;
  tokenText: string;
  promptText: string;
  totalLayers: number;
}
export const cameraFor = (view:View): Camera => ({
  yaw:view==="axial" ? .19 : .71, pitch:view==="axial" ? .08 : .32,
  zoom:view==="open" ? .9 : 1, span:view==="open" ? 1.32 : 1
});
export const isRose = (n:number) => (n+1)%4===0;
export const two = (n:number) => String(n).padStart(2,"0");
export const N = 40;
export const cap = (n:number,min:number,max:number)=>Math.max(min,Math.min(max,n));
type Point = [number,number];
type Project = (x:number,y:number,z:number)=>Point;
const mix=(a:number,b:number,f:number)=>a+(b-a)*f;
const rnd=(n:number)=>{const a=Math.sin(n*17.114+3.46)*4172.113;return a-Math.floor(a)};
const mint="#cafa94", ivory="#fffcf2", blush="#ffaccd";
const xOf=(i:number)=> (i-19.5)*18;

function line(c:CanvasRenderingContext2D,points:Point[],color:string,width:number,alpha:number){
  c.globalAlpha=alpha; c.beginPath(); c.moveTo(...points[0]!);
  for (let i=1;i<points.length;i++) c.lineTo(...points[i]!);
  c.strokeStyle=color; c.lineWidth=width; c.stroke();
}

export function luminous(color:string){
  const element=document.createElement("canvas");
  element.width=element.height=96;
  const c=element.getContext("2d")!,g=c.createRadialGradient(48,48,0,48,48,48);
  for(const [at,shade] of [[0,"white"],[.064,"#fff"],[.12,color+"b0"],[.24,color+"46"],[.43,color+"17"],[1,color+"00"]] as const)g.addColorStop(at,shade);
  c.fillStyle=g;c.fillRect(0,0,96,96);
  return element;
}

export function layer(c:CanvasRenderingContext2D,p:Project,x:number,color:string,size:number,front=false){
  const w=size*114,h=size*113, d=6;
  const [ox,oy]=p(x,0,0),[u,v]=p(x,1,0),[,z]=p(x,0,1);
  c.save();
  c.translate(ox,oy);
  const height=z-oy;
  const shape=(offset:number)=>{
    const [dx,dy]=p(x+offset,0,0);
    c.setTransform(base);
    c.translate(dx-ox,dy-oy);
    c.transform(u-ox,v-oy,0,height,0,0);
    c.beginPath(); c.roundRect(-w,-h,2*w,2*h,8);
  };
  const base=c.getTransform();
  const tint=color===blush?"#a44769":color===mint?"#6aa635":"#8a8580";
  for(const plane of ["top","side"]){
    const corners:Point[]=plane==="top"
      ?[p(x-d,-w+5,-h),p(x+d,-w+5,-h),p(x+d,w-5,-h),p(x-d,w-5,-h)]
      :[p(x-d,w,-h+6),p(x+d,w,-h+6),p(x+d,w,h-6),p(x-d,w,h-6)];
    c.save();c.translate(-ox,-oy);c.beginPath();c.moveTo(...corners[0]!);
    for(const pt of corners.slice(1))c.lineTo(...pt);
    c.closePath();c.globalAlpha=plane==="top"?.72:.39;c.fillStyle=tint;c.fill();c.restore();
  }
  for(const shift of [d,0,-d]){
    shape(shift);
    if(shift===-d){c.fillStyle=front?"#10130f":tint;c.globalAlpha=front?.66:.038;c.fill()}
    c.strokeStyle=color;c.lineWidth=shift===0?.85:1.55;c.globalAlpha=shift===0?.2:color===ivory?.31:.64;c.stroke();
  }
  c.save();c.clip();c.lineWidth=.85;c.strokeStyle=color;c.fillStyle=color;
  c.globalAlpha=front?.21:.013;c.beginPath();
  const step=2*w/16;
  for(let i=1;i<16;i++){
    const q=-w+step*i;
    c.moveTo(q,-h);c.lineTo(q,h);c.moveTo(-w,q);c.lineTo(w,q)
  }
  c.stroke();
  if(front) {
    for(let i=0;i<16;i++)for(let j=0;j<16;j++){
      const a=-w+step*(.5+i),b=-h+step*(.5+j);
      c.globalAlpha=.18+rnd(i*71+j*5)*.51;c.fillRect(a-1.1,b-1.1,2.2,2.2);
      c.globalAlpha=.16;c.strokeRect(a-step*.36,b-step*.36,step*.72,step*.72);
    }
  }
  c.restore();c.setTransform(base);
  for(let i=1;i<16;i++){
    const q=-w+step*i;
    const a=p(x-d,q,-h),b=p(x+d,q,-h),e=p(x-d,w,q),f=p(x+d,w,q);
    line(c,[[a[0]-ox,a[1]-oy],[b[0]-ox,b[1]-oy]],color,.84,.42);
    line(c,[[e[0]-ox,e[1]-oy],[f[0]-ox,f[1]-oy]],color,.85,.24);
  }
  c.restore();
}

export function floor(c:CanvasRenderingContext2D,p:Project){
  c.save();
  const g=c.createRadialGradient(0,146,20,0,146,730);
  g.addColorStop(0,"#ffffff14");g.addColorStop(.55,"#ffffff07");g.addColorStop(1,"#ffffff00");
  c.beginPath();c.strokeStyle=g;c.globalAlpha=1;c.lineWidth=1;
  for(let i=-26;i<=26;i++){
    const n=i*36;
    c.moveTo(...p(n,-940,124));c.lineTo(...p(n,940,124));
    c.moveTo(...p(-940,n,124));c.lineTo(...p(940,n,124));
  }
  c.stroke(); c.restore();
}

// Orthographic projection. Cache the glass plates and floor, then redraw only the optical paths.
export function createScene(canvas:HTMLCanvasElement) {
  const bg=document.createElement("canvas"), c=canvas.getContext("2d",{alpha:false})!, b=bg.getContext("2d")!;
  const lights=[luminous(mint),luminous(blush),luminous(ivory)];
  let cache="",scale=1,ratio=1,cx=0,cy=0;
  let p:Project=()=>[0,0];
  let centers:Point[]=[];
  function dot([x,y]:Point,r:number,k=0,alpha=1) {
    c.globalAlpha=Math.min(alpha,1); c.drawImage(lights[k]!,x-r,y-r,r*2,r*2);
  }
  function resize(w:number,h:number) {
    ratio=Math.min(2,window.devicePixelRatio||1);
    canvas.width=bg.width=Math.round(w*ratio);canvas.height=bg.height=Math.round(h*ratio);
    cache="";
  }
  function prepare(cam:Camera) {
    const {width:w,height:h}=canvas;
    const id=[cam.pitch,cam.yaw,cam.span,cam.zoom].join("/");
    if(id===cache || !w || !h)return;
    cache=id;const narrow=w/h<1.46;
    scale=Math.min(w/(narrow?1250:1440),h/674)*cam.zoom;
    cx=w*.485;cy=h*(narrow?.525:.535);
    const {sin,cos}=Math,co=cos(cam.yaw),si=sin(cam.yaw),e=sin(cam.pitch),v=cos(cam.pitch);
    p=(x,y,z)=>[x*cam.span*co+y*si,(y*co-x*cam.span*si)*e+z*v];
    b.setTransform(1,0,0,1,0,0);
    b.fillStyle="#0c0c0c";b.fillRect(0,0,w,h);
    b.setTransform(scale,0,0,scale,cx,cy);
    const g=b.createRadialGradient(-45,94,12,-45,94,740);
    g.addColorStop(0,"#1b1918");g.addColorStop(.57,"#100f0f");g.addColorStop(1,"#0c0c0c");
    b.fillStyle=g; b.fillRect(-w/scale,-h/scale,2*w/scale,2*h/scale);
    floor(b,p);centers=[];
    layer(b,p,439,blush,.69,true);
    for(let i=N-1;i>=0;i--){
      const x=xOf(i);
      layer(b,p,x,isRose(i)?blush:ivory,1,i===0);
      centers[i]=p(x,0,0);
    }
    layer(b,p,-439,mint,.69,true);
  }
  function label(txt:string,where:Point,dx:number,dy:number,color:string,tag?:string){
    const [x,y]=where,a=x+dx,q=y+dy,sgn=Math.sign(dy);
    const factor=cap(ratio/scale*.85,.95,1.96);
    c.save();c.globalCompositeOperation="source-over";
    line(c,[where,[a,q-22*sgn],[a,q]],color,.95*factor,.63);
    c.translate(a,q+sgn*10*factor);c.scale(factor,factor);
    c.font='13px Consolas, monospace';c.textAlign="center";c.textBaseline="middle";
    if(tag) {
      const w=c.measureText(txt).width+29;
      c.globalAlpha=.94;c.fillStyle=color===mint?"#26301d":"#34212a";
      c.beginPath();c.roundRect(-w/2,-14,w,28,6);c.fill();
      c.font='10px Consolas, monospace';c.fillStyle=ivory;
      c.fillText(tag,0,27);c.font='bold 14px Consolas, monospace';
    }
    c.globalAlpha=.92;c.fillStyle=color;c.fillText(txt,0,0);c.restore();
  }
  function render(cam:Camera,opt:Show,layerId:number,phase:number,energy:number,drive?:LiveBackboneDrive) {
    prepare(cam);
    if (!canvas.width||!canvas.height) return;
    c.setTransform(1,0,0,1,0,0);c.globalCompositeOperation="source-over";c.globalAlpha=1;
    c.drawImage(bg,0,0);c.setTransform(scale,0,0,scale,cx,cy);
    c.lineJoin="round";
    const liveActive = drive?.active ?? false;
    const typingPulse = drive?.typing ?? 0;
    const prefill = drive?.prefill ?? 0;
    const tokSeed = drive ? (drive.tokenId % 997) : 0;
    const entropy = drive?.entropy ?? 0.3;
    const prob = drive?.prob ?? 0.75;
    const reasoning = drive?.reasoning ?? false;
    const active=xOf(layerId);
    layer(c,p,active,reasoning ? blush : mint,1.012);
    const start=p(-552,4,-1),end=p(444,36,-26);
    c.globalCompositeOperation="lighter";
    dot(start, liveActive || typingPulse > 0.05 ? 36 + typingPulse * 14 : 24);
    dot(end, liveActive ? 38 + (1 - entropy) * 10 : 22, 1);
    const step=Math.floor(phase),next=phase-step;
    const motionEnergy = drive
      ? energy * (liveActive ? 0.65 + 0.55 * (0.4 + (drive.decodeNorm ?? 0.4) * 0.6) : 0.24 + typingPulse * 0.55)
      : energy;
    if(opt.fibers){
      const blend=next*next*(3-2*next);
      const drift=(id:number)=>mix(rnd(id+step*13+tokSeed),rnd(id+(step+1)*13+tokSeed),blend);
      const fiberCount = drive && !liveActive && typingPulse < 0.05 ? 19 : 31;
      const spread = drive ? (0.55 + entropy * 0.75) : 1;
      for(let f=0;f<fiberCount;f++){
        const color = reasoning && f%3===0 ? blush : f%4===0 ? ivory : "#86ed50";
        const path:Point[]=[start,p(-447,(rnd(7*f+25+tokSeed)-.5)*151*spread,(rnd(11*f+tokSeed)-.5)*144*spread)];
        for(let i=0;i<N;i+=f%2?3:4){
          const key=f*1027+i*47+(tokSeed%37);
          const yy=(rnd(key)*.68+drift(key+28)*.32-.5)*208*spread;
          const zz=108*spread*Math.sin((rnd(key+211)*.72+drift(key+200)*.28-.5)*2.92);
          path.push(p(xOf(i)+rnd(key+82)*29,yy,zz));
        }
        path.push(end);
        const intensity=(.15+rnd(f*129+tokSeed)*.32)*motionEnergy;
        line(c,path,color,6,intensity*.044);
        line(c,path,color,2.6,intensity*.09);
        line(c,path,color,.94,intensity);
        for(let j=1;j<path.length-1;j++){
          dot(path[j]!,5+rnd(j*391+f)*8,f%3===0?2:0,intensity+.06);
          if((f+j)%4===0)dot(path[j]!,22,0,.15*motionEnergy);
        }
        // Only animate traveling photon pulses when the model is actually running or the user is typing!
        if (!drive || liveActive || typingPulse > 0.05) {
          const travel = liveActive
            ? (prefill > 0 && prefill < 1 ? prefill : (phase*.26 + f*.391 + prob*.2) % 1)
            : Math.min(0.45, typingPulse * (0.2 + (f % 5) * 0.08));
          const u = cap(travel, 0, 0.999) * (path.length - 1);
          const a=path[Math.floor(u)]!,d=path[Math.floor(u)+1]!;
          dot([mix(a[0],d[0],u%1),mix(a[1],d[1],u%1)], liveActive ? 15 + (1 - entropy) * 5 : 12, reasoning || f%4===0 ? 1 : 0, motionEnergy*.88);
        }
      }
    }
    const last=p(588,28,-27);
    if(opt.tree){
      line(c,[end,last],ivory,1.1,liveActive ? .78 : .42);
      for(let i=1;i<=5;i++){
        const x=444+i*28;
        const pt=p(x,36-i*1.6,-26);
        const glowR = liveActive ? 11 + (1 + Math.cos(phase*3.4 - i + prob*4))*4.5 : 8;
        dot(pt, glowR);
        if(i===2||i===4){
          const off=p(x+21,59,-42+(liveActive ? Math.sin(phase*.9+i+entropy*4)*9 : 0));
          line(c,[pt,off],mint,1,liveActive ? .68 : .35); dot(off,liveActive ? 9 : 6,2);
        }
      }
    }
    if(opt.labels && canvas.width/ratio>350) {
      const inText = drive?.promptText ? drive.promptText.slice(-14) : "› _";
      const outText = drive?.tokenText ? drive.tokenText.replace(/\n/g,"↵").slice(0,14) : "↵";
      label("Embedding · PLE",p(-440,-52,-76),-42,-55,ivory);
      label("L"+two(layerId+1)+" · "+(isRose(layerId)?"QSA":"Gated DeltaNet"),p(active,-109,-114),0,-36,reasoning ? blush : mint);
      label("Cert-LM",p(429,-37,-79),23,-40,blush);
      if(opt.tree)label(t("Verify"),last,-4,-57,mint);
      label(inText,start,-10,52,mint,t("INPUT"));
      label(outText,end,60,90,blush,t("OUTPUT"));
    }
    c.globalAlpha=1;
  }
  function pick(px:number,py:number){
    const x=(px*ratio-cx)/scale,y=(py*ratio-cy)/scale;
    let nearest=-1,dist=Infinity;
    centers.forEach(([u,v],i)=>{
      const hit=Math.abs(u-x);
      if(hit<dist&&hit<18&&Math.abs(v-y)<145){nearest=i;dist=hit}
    });
    return nearest;
  }
  return {render,resize,pick};
}