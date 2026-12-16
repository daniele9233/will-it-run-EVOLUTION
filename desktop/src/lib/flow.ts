import { cap, floor, layer, luminous } from "./backbone";
import { t } from "./i18n";
import type { Token, Step } from "./decoder";

const green="#cafa94",pink="#ffaccd",white="#fffcf2";
type Point = [number,number];
export type Flow = {tokens:Token[]; focus:number; step:Step; phase:number; progress:number};
export function tokenLabel(text:string){
  return text.replaceAll("\n","↵").replaceAll("\t","⇥").replace(/^ +/,"·");
}
const percent=(f:number)=>Math.round(f*100)+"%";
const lerp=(a:number,b:number,q:number)=>a+(b-a)*q;
const unit=(f:number)=>cap(f,0,1);
const blend=(a:Point,b:Point,q:number):Point=>[lerp(a[0],b[0],q),lerp(a[1],b[1],q)];
const rand=(i:number)=>{const a=Math.sin(i*31.714+13.6)*9729.45;return a-Math.floor(a)};
export type Hit={kind:"token"|"choice"|"core";index:number};

export function createFlow(canvas:HTMLCanvasElement) {
  const c=canvas.getContext("2d",{alpha:false})!;
  const image=document.createElement("canvas");
  const b=image.getContext("2d",{alpha:false})!;
  const glow=[luminous(green),luminous(pink),luminous(white)];
  const areas:{x:number;y:number;w:number;h:number;hit:Hit}[]=[];
  let s=1,ox=0,oy=0,dpr=1;
  const plane=(x:number,y:number,z:number):Point=>[596+x*.9+y*.51,218-x*.22+y*.255+z*.94];
  const depth=12;
  const slab=(i:number)=>(i-(depth-1)/2)*27;
  function size(w:number,h:number){
    dpr=Math.min(window.devicePixelRatio || 1,2);
    canvas.width=image.width=Math.max(1,Math.round(w*dpr));
    canvas.height=image.height=Math.max(1,Math.round(h*dpr));
    s=Math.min(w/1180,h/458)*dpr;
    ox=(canvas.width-1180*s)/2;oy=(canvas.height-458*s)/2;
    b.setTransform(s,0,0,s,ox,oy);
    const g=b.createRadialGradient(590,225,22,590,225,490);
    g.addColorStop(0,"#211f1e");g.addColorStop(.57,"#141312");g.addColorStop(1,"#0c0c0c");
    b.fillStyle=g;b.fillRect(-ox/s,-oy/s,canvas.width/s,canvas.height/s);
    b.save();b.translate(596,218);
    floor(b,(x,y,z)=>[x*.9+y*.51,-x*.22+y*.255+z*.94]);
    b.restore();
    for(let i=depth-1;i>=0;i--){
      layer(b,plane,slab(i),i===0?green:i%3===2?pink:white,1.04,i===0);
    }
  }
  function dot([x,y]:Point,r:number,k=0,opacity=1){
    c.globalAlpha=unit(opacity);
    c.drawImage(glow[k]!,x-r,y-r,2*r,2*r);
  }
  function text(str:string,x:number,y:number,ink:string,font=16,align:CanvasTextAlign="center",max=260) {
    c.globalAlpha=1;c.font=font+"px Consolas, monospace";c.textAlign=align;
    c.textBaseline="middle";c.fillStyle=ink;c.fillText(str,x,y,max);
  }
  function box(x:number,y:number,w:number,h:number,ink:string,on:boolean){
    c.globalAlpha=1;c.beginPath();c.roundRect(x,y,w,h,7);
    c.fillStyle=on?"#1e251a":"#131311";c.fill();
    c.strokeStyle=on?ink+"9a":ink+"40";c.lineWidth=on?1.4:1;c.stroke();
  }
  function fiber(a:Point,e:Point,ink:string,opacity:number,q:number,r=11){
    const dx=(e[0]-a[0])*.48;
    const b:Point=[a[0]+dx,a[1]],d:Point=[e[0]-dx,e[1]];
    c.globalAlpha=unit(opacity);c.strokeStyle=ink;c.lineWidth=1.1;
    c.beginPath();c.moveTo(...a);c.bezierCurveTo(...b,...d,...e);c.stroke();
    if(q<0||q>1)return;
    const p0=blend(a,b,q),p1=blend(b,d,q),p2=blend(d,e,q);
    dot(blend(blend(p0,p1,q),blend(p1,p2,q),q),r,ink===pink?1:0,opacity*2);
  }
  function draw({tokens,focus,step,phase,progress}:Flow){
    if(!canvas.width||!canvas.height||s<=0)return;
    areas.length=0;
    c.setTransform(1,0,0,1,0,0);c.globalAlpha=1;c.drawImage(image,0,0);
    c.setTransform(s,0,0,s,ox,oy);
    const t0=phase+progress;
    const last=Math.min(tokens.length,Math.max(6,focus+3));
    const first=Math.max(0,last-6);
    const row=tokens.slice(first,last), stride=Math.min(81,302/Math.max(1,row.length-1));
    const start=232-(row.length-1)*stride/2;
    const cy=(i:number)=>192+(i-1.5)*76;
    const context=step.candidates.findIndex(a=>a.token===step.chosen);
    const lastY=start+(row.length-1)*stride;
    const selected=tokens[focus]!;
    if(!selected)return;
    const orbit=phase===4;
    c.save();
    c.setLineDash([4,6]);c.globalAlpha=orbit?.85:.34;
    c.beginPath();c.moveTo(1156,cy(context));c.lineTo(1156,389);
    c.quadraticCurveTo(1156,429,1116,429);c.lineTo(123,429);
    c.quadraticCurveTo(72,429,72,393);c.lineTo(72,lastY+23);
    c.lineWidth=1.4;c.strokeStyle=green;c.stroke();
    c.setLineDash([]);c.beginPath();c.moveTo(66,lastY+32);c.lineTo(72,lastY+23);c.lineTo(78,lastY+32);c.stroke();
    if(orbit){
      const f=unit(progress*1.35);
      const x=lerp(1104,80,f);
      dot([x,429],30);
      const label=tokenLabel(step.chosen.text);
      box(x-51,410,102,36,green,true);text(label,x,429,green,18,"center",92);
    }else{
      c.fillStyle="#0c0c0c";c.globalAlpha=1;c.fillRect(480,416,220,26);
      text("↶  "+t("New context"),590,429,"#a4b892",15);
    }
    c.restore();

    const glowStage=phase===2?Math.floor(progress*depth):-1;
    if(glowStage>=0)layer(c,plane,slab(Math.min(depth-1,glowStage)),green,1.065);
    const destination:Point=[864,183];
    c.save();c.globalCompositeOperation="lighter";
    for(let f=0;f<34;f++){
      const i=f%row.length;
      const token=row[i]!;
      const y=start+i*stride;
      const n=f*349+token.id;
      const lit=first+i===focus;
      const ink=f%6===0?white:f%5===0?pink:"#a4ef6e";
      const u=(f%8-3.5)*2;
      const path:Point[]=[];
      for(let j=0;j<depth;j++){
        const key=n+j*177;
        const z=91*Math.sin(6*rand(key+99)+.38*Math.sin(t0*2+f));
        path.push(plane(slab(j),195*(rand(key)-.5),z));
      }
      fiber([336,y+u],path[0]!,ink,lit?.46:.21,(t0*1.1+f*.391)%1,lit?16:9);
      c.beginPath();c.moveTo(...path[0]!);
      for(const pt of path.slice(1))c.lineTo(...pt);
      c.lineTo(...destination);c.strokeStyle=ink;
      c.globalAlpha=lit?.47:.19;c.lineWidth=lit?1.05:.86;c.stroke();
      c.globalAlpha=lit?.042:.014;c.lineWidth=4;c.stroke();
      for(let j=0;j<depth;j++)dot(path[j]!,6+rand(n+j)*7,f%5===0?1:0,lit?.69:.29);
      const wave=(phase===2?progress:(t0*.33+f*.618)%1)*(depth-1);
      const j=Math.min(depth-2,Math.floor(wave));
      dot(blend(path[j]!,path[j+1]!,wave-j),phase===2?20:11,0,lit?.99:.48);
    }
    dot(destination,46,1);
    step.candidates.forEach((_,i)=>{
      const win=i===context;
      for(let j=0;j<6;j++){
        fiber(destination,[969,cy(i)+(j-2.5)*4],win?green:pink,win?.55:.24,(progress+j*.2)%1,phase>=3?18:9);
      }
      dot([969,cy(i)],win?28:15,win?0:1);
    });
    c.restore();
    areas.push({x:404,y:76,w:397,h:292,hit:{kind:"core",index:2}});
    text("Transformer",582,23,phase===2?green:white,19,"right");
    text("/  "+t("Attention"),598,23,phase===2?green:"#ada8a3",16,"left");
    const headerY=Math.max(20,start-52);
    text("TOKEN",74,headerY,phase===0?green:"#b8b2ac",15);
    text("ID",197,headerY,phase===0?green:"#b8b2ac",15);
    text(t("Vector").toUpperCase(),303,headerY,phase===1?green:"#b8b2ac",15);
    if(first>0)text("+"+first,41,headerY,"#999590",13,"right");
    row.forEach((token,i)=>{
      const active=focus===i+first,ink=active?green:white,y=start+i*stride;
      const piece=tokenLabel(token.text);
      const label=Array.from(piece).length>10?Array.from(piece).slice(0,9).join("")+"…":piece;
      box(14,y-20,120,40,ink,active);
      text(label,74,y,ink,19,"center",106);
      const reveal=phase===0?unit(progress*2.7-i*.23):1;
      const code=String(token.id).padStart(6,"0");
      text(code.slice(0,Math.floor(reveal*6)).padEnd(6,"·"),197,y,active?green:"#c1bdb7",18);
      fiber([134,y],[160,y],ink,.52,phase===0?progress:-1);
      fiber([234,y],[267,y],ink,.53,phase===1?progress:-1);
      token.vector.forEach((v,k)=>{
        const x=270+k*8.4;
        const amount=phase===1?unit(progress*2.8-k*.19):1;
        const h=7+32*Math.abs(v)*amount;
        c.fillStyle=v<0?pink:green;c.globalAlpha=(active?.98:.56)*(.36+.64*amount);
        c.fillRect(x,y-h/2,5.6,h);
      });
      areas.push({x:14,y:y-22,w:326,h:44,hit:{kind:"token",index:i+first}});
    });
    text(t("Probability").toUpperCase(),1055,37,phase===3?green:"#b8b2ac",15);
    step.candidates.forEach(({token,probability},i)=>{
      const win=i===context,ink=win?green:pink,y=cy(i);
      box(969,y-26,187,52,ink,win);
      const label=tokenLabel(token.text);
      text(label,982,y-4,win?green:white,18,"left",116);
      text(percent(probability),1142,y-4,win?green:"#beb7b1",17,"right");
      c.fillStyle="#383431";c.fillRect(982,y+13,160,2.6);
      c.fillStyle=ink;c.fillRect(982,y+13,160*probability*(phase===3?unit(progress*2.5):1),2.6);
      areas.push({x:969,y:y-26,w:187,h:52,hit:{kind:"choice",index:i}});
    });
    c.globalAlpha=1;
  }
  function hit(px:number,py:number){
    const x=(px*dpr-ox)/s,y=(py*dpr-oy)/s;
    return areas.find(a=>x>=a.x&&x<=a.x+a.w&&y>=a.y&&y<=a.y+a.h)?.hit;
  }
  return {size,draw,hit};
}