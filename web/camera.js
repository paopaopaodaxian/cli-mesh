"use strict";

// Coordinates in the diagram never depend on zoom or scroll position.
function meshCamera(surface, world, scene, element, button, previous, onFollow) {
  const {width, height, boxes, links} = scene;
  const w = surface.clientWidth, h = surface.clientHeight;
  const gutter = w<550 ? 62 : 88;
  const fitScale = Math.min(1, Math.max(1,w-64)/width, Math.max(1,h-gutter-38)/height);
  const cx = w/2, cy = Math.max(0,h-gutter)/2;
  let {x=0,y=0,z=1,follow=true,overview=false} = previous || {};
  let drag, pinch;
  const pointers = new Map();
  const controls = element("div","mesh-controls");
  const zoomLabel = button("mesh-percent","100%",()=>zoom(1,cx,cy));
  zoomLabel.title = "恢复实际大小";
  const followBtn = button("mesh-follow","跟随执行",()=>{
    follow = !follow;
    if (follow) onFollow();
    else paint();
  });
  const minus = button("mesh-step","−",()=>zoom(z/1.25,cx,cy));
  const plus = button("mesh-step","+",()=>zoom(z*1.25,cx,cy));
  minus.setAttribute("aria-label","缩小");
  plus.setAttribute("aria-label","放大");
  controls.append(minus,zoomLabel,plus,button("mesh-fit","全览",fit),
    button("mesh-home","主控",()=>focus(boxes[0])),followBtn);
  const map = element("canvas","mesh-map");
  map.width = 360;
  map.height = 184;
  map.title = "点击或拖动缩略图定位";
  map.setAttribute("aria-label","全局缩略图");
  surface.append(controls,map);
  const ctx = map.getContext("2d");
  const ratio = Math.min(336/width,160/height);
  const ox = (360-width*ratio)/2, oy = (184-height*ratio)/2;
  const base = document.createElement("canvas");
  base.width=360;
  base.height=184;
  const bg = base.getContext("2d");
  bg.setTransform(ratio,0,0,ratio,ox,oy);
  bg.lineWidth=1.8/ratio;
  for (const edge of links) {
    bg.strokeStyle=edge.dispatch?"#bdb7ec":"#b3c0d4";
    bg.stroke(new Path2D(edge.d));
  }
  for (const b of boxes) {
    bg.fillStyle=b.color;
    bg.fillRect(b.x,b.y,b.width,b.height);
  }
  function paint() {
    // Always leave some of the diagram in reach.
    x=Math.max(Math.min(60,cx)-width*z,Math.min(w-Math.min(60,cx),x));
    y=Math.max(Math.min(60,cy)-height*z,Math.min(h-Math.min(90,cy),y));
    world.classList.toggle("distant",z<.57);
    world.style.transform="translate("+x+"px,"+y+"px) scale("+z+")";
    surface.style.backgroundPosition=x+"px "+y+"px";
    for (const b of boxes) {
      if (b.head) b.head.style.left=Math.max(0,Math.min(b.width-298,(-x+10)/z-b.x))+"px";
    }
    zoomLabel.textContent=(z<.01?(z*100).toFixed(1):Math.round(z*100))+"%";
    followBtn.setAttribute("aria-pressed",String(follow));
    followBtn.title=follow?"正在跟随最新运行节点，点击关闭":"开启跟随最新运行节点";
    ctx.clearRect(0,0,360,184);
    ctx.drawImage(base,0,0);
    const left=Math.max(3,ox-x/z*ratio), top=Math.max(3,oy-y/z*ratio);
    const rw=Math.max(3,Math.min(357,ox+(w-x)/z*ratio)-left);
    const rh=Math.max(3,Math.min(181,oy+(h-y)/z*ratio)-top);
    ctx.fillStyle="#6454ed15";
    ctx.strokeStyle="#6356df";
    ctx.lineWidth=3;
    ctx.fillRect(left,top,rw,rh);
    ctx.strokeRect(left,top,rw,rh);
  }
  function manual() { follow=false; overview=false; }
  function fit() {
    follow=false;
    overview=true;
    z=fitScale;
    x=cx-width*z/2;
    y=cy-height*z/2;
    paint();
  }
  function focus(b, auto=false) {
    if (!auto) manual();
    overview=false;
    z=Math.max(z,Math.min(1,(w-32)/Math.min(320,b.width),(h-70)/Math.min(260,b.height)));
    z=Math.max(.12,z);
    x=cx-(b.x+b.width/2)*z;
    if (width*z>w-64) x=Math.min(32,Math.max(w-32-width*z,x));
    else if (auto) x=cx-width*z/2;
    y=cy-(b.y+b.height/2)*z;
    paint();
  }
  function track(node,group) {
    // Keep the group header and sibling branches visible when they fit.
    const scale=Math.min(1,(h-gutter-24)/group.height);
    if (scale<.68) return focus(node,true);
    overview=false;
    z=scale;
    x=cx-(node.x+node.width/2)*z;
    if (width*z>w-64) x=Math.min(32,Math.max(w-32-width*z,x));
    else x=cx-width*z/2;
    y=cy-(group.y+group.height/2)*z;
    paint();
  }
  function zoom(next,px,py) {
    manual();
    next=Math.max(Math.min(.12,fitScale),Math.min(2.5,next));
    x=px-(px-x)*next/z;
    y=py-(py-y)*next/z;
    z=next;
    paint();
  }
  function pan(dx,dy) {
    manual();
    x+=dx;
    y+=dy;
    paint();
  }
  surface.addEventListener("wheel",e=>{
    e.preventDefault();
    const r=surface.getBoundingClientRect();
    if (e.shiftKey || (!e.ctrlKey && !e.metaKey && Math.abs(e.deltaX)>0)) {
      pan(-(e.deltaX||e.deltaY),e.shiftKey?0:-e.deltaY);
    } else zoom(z*Math.exp(-Math.sign(e.deltaY)*Math.min(.3,Math.abs(e.deltaY)*(e.ctrlKey ? .012 : .003))),e.clientX-r.left,e.clientY-r.top);
  },{passive:false});
  surface.onpointerdown=e=>{
    if (e.button!==0 || e.target.closest("button,.mesh-controls,.mesh-map")) return;
    surface.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId,e);
    drag=e;
    surface.classList.add("dragging");
  };
  surface.onpointermove=e=>{
    if (!pointers.has(e.pointerId)) return;
    pointers.set(e.pointerId,e);
    if (pointers.size===2) {
      const [a,b]=[...pointers.values()], r=surface.getBoundingClientRect();
      const distance=Math.hypot(a.clientX-b.clientX,a.clientY-b.clientY);
      if (pinch) zoom(z*distance/pinch,(a.clientX+b.clientX)/2-r.left,(a.clientY+b.clientY)/2-r.top);
      pinch=distance;
    } else if (drag) pan(e.clientX-drag.clientX,e.clientY-drag.clientY);
    drag=e;
  };
  surface.onlostpointercapture=e=>{
    pointers.delete(e.pointerId);
    drag=pointers.values().next().value;
    pinch=0;
    if (!drag) surface.classList.remove("dragging");
  };
  surface.onkeydown=e=>{
    const step={ArrowLeft:[80,0],ArrowRight:[-80,0],ArrowUp:[0,80],ArrowDown:[0,-80]}[e.key];
    if (step) { e.preventDefault();pan(...step); }
    if (e.key==="+" || e.key==="=") plus.click();
    if (e.key==="-") minus.click();
    if (e.key==="0") fit();
  };
  function locate(e) {
    const r=map.getBoundingClientRect();
    manual();
    x=cx-((e.clientX-r.left)*360/r.width-ox)*z/ratio;
    y=cy-((e.clientY-r.top)*184/r.height-oy)*z/ratio;
    paint();
  }
  map.onpointerdown=e=>{map.setPointerCapture(e.pointerId);locate(e);};
  map.onpointermove=e=>{if(map.hasPointerCapture(e.pointerId)) locate(e);};
  function anchor(b,point) {
    manual();
    if (z<.57 || b.group.open) {
      const scale=Math.max(.58,Math.min(1,(w-36)/298,(h-gutter-22)/Math.min(540,b.height)));
      z=z<.57?scale:Math.min(z,scale);
    }
    point.x=Math.max(12,Math.min(point.x,w-298*z-12));
    point.y=Math.max(12,Math.min(point.y,h-gutter-b.height*z));
    x=point.x-b.x*z;
    y=point.y-b.y*z;
    paint();
  }
  function start(b) {
    if (previous) {
      if (overview) fit();
      else if (previous.follow && (previous.w!==w || previous.h!==h)) home(b);
      else paint();
    } else home(b);
  }
  function home(b) {
    z=Math.max(.5,Math.min(1,(w-52)/(Math.min(b.width,560)+b.x),(h-gutter-24)/Math.min(600,height)));
    x=width*z<w-32?cx-width*z/2:32;
    y=cy-(b.y+b.height/2)*z;
    paint();
  }
  return {focus,track,fit,anchor,start,state:()=>({x,y,z,follow,overview,w,h})};
}
