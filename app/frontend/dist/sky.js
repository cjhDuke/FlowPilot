// Paint once into the marked canvas. Glisse samples the same pixels the user sees.
export function paintSky(canvas){
  const {width:w,height:h}=canvas
  const ctx=canvas.getContext('2d',{alpha:false})
  const image=ctx.createImageData(w,h)
  let seed=317
  const noise=Float32Array.from({length:65536},()=>(seed=seed*16807%2147483647)/2147483647)
  function mist(x,y){
    const i=Math.floor(x)+256*Math.floor(y)
    let u=x%1,v=y%1
    u*=u*(3-2*u)
    v*=v*(3-2*v)
    const a=j=>noise[j&65535]*(1-u)+noise[(j+1)&65535]*u
    return a(i)*(1-v)+a(i+256)*v
  }
  const layers=[1,2,4,8,16,32,64].map(scale=>[scale,scale**(-.78)])
  for(let y=0;y<h;y++)for(let x=0;x<w;x++){
    let cloud=0
    const u=x/w,v=y/h
    for(const [s,weight] of layers)cloud+=(mist(u*s*5.3,v*s*7.2+12)-.5)*weight
    const light=Math.min(1,Math.max(0,.16+v*.88+cloud*.86+Math.abs(u-.5)*.32))
    const i=(y*w+x)*4
    image.data[i]=153+99*light
    image.data[i+1]=190+63*light
    image.data[i+2]=239+16*light
    image.data[i+3]=255
  }
  ctx.putImageData(image,0,0)
  const haze=ctx.createLinearGradient(0,0,0,h)
  haze.addColorStop(0,'#c5d8fa22')
  haze.addColorStop(.6,'#f9fafed9')
  haze.addColorStop(1,'#e0eafc')
  ctx.fillStyle=haze
  ctx.fillRect(0,0,w,h)
  // Soft, asymmetric folds give the rim distinct changes in luminance to bend.
  function fold(start,y1,y2,end,top,bottom){
    const path=new Path2D()
    path.moveTo(0,start*h)
    path.bezierCurveTo(w*.28,y1*h,w*.69,y2*h,w,end*h)
    path.lineTo(w,h);path.lineTo(0,h);path.closePath()
    const g=ctx.createLinearGradient(0,0,w,0)
    g.addColorStop(0,top);g.addColorStop(.45,'#ffffff14');g.addColorStop(1,bottom)
    ctx.fillStyle=g;ctx.fill(path)
    ctx.strokeStyle='#ffffff85';ctx.lineWidth=1.5;ctx.stroke(path)
  }
  fold(.25,.84,.61,.16,'#f8fbff99','#a7c7fd94')
  fold(.5,-.02,1.22,.55,'#8db8fa69','#ffffffbd')
  fold(.72,1.1,.63,.83,'#f8fcffb3','#adcafb7d')
  const grid=ctx.createLinearGradient(0,0,0,h)
  grid.addColorStop(0,'#ffffff45');grid.addColorStop(.76,'#ffffff03')
  ctx.strokeStyle=grid;ctx.lineWidth=1;ctx.beginPath()
  for(let x=16;x<w;x+=64){ctx.moveTo(x+.5,0);ctx.lineTo(x+.5,h)}
  for(let y=16;y<h;y+=64){ctx.moveTo(0,y+.5);ctx.lineTo(w,y+.5)}
  ctx.stroke()
}
