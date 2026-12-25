import { useEffect, useRef } from 'react'

const sky = `
precision highp float;
uniform vec2 size;
uniform float time;
uniform float dawn;
uniform float orbit;
uniform float lift;
uniform float journal;
uniform vec4 mood;

float hash(vec2 p) {
  vec3 v = fract(vec3(p.xyx) * vec3(.1031, .1030, .0973));
  v += dot(v, v.yzx + 33.33);
  return fract((v.x + v.y) * v.z);
}
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f*f*(3.-2.*f);
  return mix(mix(hash(i),hash(i+vec2(1,0)),f.x),
             mix(hash(i+vec2(0,1)),hash(i+1.),f.x), f.y);
}
float clouds(vec2 p) {
  float n = 0., a = .5;
  for (int i=0; i<5; i++) {
    if (i==3 && size.x<720.) break;
    n += a*noise(p);
    p = mat2(1.6,1.2,-1.2,1.6)*p;
    a *= .52;
  }
  return n;
}
// The same ridges stay in place as the sun rises.
float ridge(float x, float seed) {
  return clouds(vec2(x * 5.,seed)) * .14 + .021*sin(17.*x+seed)
    + .024*noise(vec2(x*56.,seed)) + .009*noise(vec2(x*194.,seed));
}
vec3 earth(vec2 uv, vec2 p, float stars) {
  float y = uv.y + lift * .29;
  float x = p.x;
  float day = smoothstep(.12,1.,dawn);
  float night = 1.-smoothstep(.0,.68,dawn);
  float air = exp(-abs(y-.19)*5.);
  float haze = clouds(vec2(x*2.,y*8.) + vec2(time*.009,0.));
  float lane = y-.64-.48*x+.21*(haze-.5);
  float galaxy = exp(-abs(lane)*6.) * clouds(vec2(x*4.,lane*13.));
  vec3 sky = mix(vec3(.026,.048,.12),vec3(.20,.36,.56),air);
  sky += vec3(.34,.32,.54)*galaxy + vec3(.08,.27,.39)*haze*air;
  sky += night*stars*(.7+galaxy);
  float tick = mod(time+14.,63.);
  vec2 streak = vec2(x+.08,y-.84)-vec2(-.52,-.25)*tick;
  float tail = dot(streak,vec2(.90,.43));
  sky += night * exp(-500.*abs(streak.y-.48*streak.x)-16.*abs(tail))
    * smoothstep(0.,.12,tick)*(1.-smoothstep(.25,.68,tick))*step(0.,tail);
  vec3 morning = mix(vec3(1.,.75,.57),vec3(.83,.78,.88),smoothstep(.21,.5,y));
  morning = mix(morning,vec3(.48,.69,.87),smoothstep(.42,1.,y));
  sky = mix(sky,morning,day);
  float sun = length(vec2(x,y-.07-.185*dawn));
  sky += vec3(1.,.53,.21)*exp(-sun*4.)*(.09+dawn);
  sky += vec3(1.,.94,.76)*(1.-smoothstep(.031,.035,sun))*day;
  sky += vec3(.98,.65,.38)*air*sin(dawn*3.14159)*.48;
  sky += smoothstep(.48,.83,haze)*mix(vec3(.055,.078,.115),vec3(.26,.22,.21),day);
  vec3 signal = vec3(.14,.43,.58)*mood.x + vec3(.11,.31,.51)*mood.y*(.5+.5*sin(x*6.-time*.7))
    + vec3(.96,.43,.09)*mood.z + vec3(.06,.68,.59)*mood.w;
  sky += air*(signal*.54+lift*.46);
  if (y < .36) {
    for (int i=0; i<3; i++) {
      float layer = float(i);
      float edge = .103-.048*layer+ridge(x,12.+layer*21.);
      vec3 land = mix(vec3(.085,.15,.25),vec3(.46,.54,.66),day)*(1.-.26*layer);
      land += exp(-abs(x)*3.)*day*vec3(.36,.22,.14)*exp(-abs(edge-y)*51.);
      land += vec3(.22,.24,.31)*(.19+day)*exp(-abs(y-.084)*19.);
      sky = mix(sky,land,1.-smoothstep(edge-.001,edge+.001,y));
    }
  }
  return sky;
}

// Anchor the gas to the viewport so the left sky stays active on wide boards.
vec3 nebula(vec2 uv, float dust) {
  float x = uv.x;
  float drift = time*.035;
  float warp = clouds(uv*vec2(3.2,2.) + vec2(drift,.42*drift));
  float arc = uv.y - .37 + .16*sin(x*5.4+.22*sin(time*.18))
    + .36*(warp-.5) + .13*(dust-.5);
  float gas = clouds(vec2(x*4.+2.4*drift,arc*9.-drift));
  float fold = arc + .18*(gas-.5);
  float veil = exp(-abs(fold)*6.)*(.16+.86*gas)
    + .24*exp(-abs(fold-.085)*27.);
  vec3 mist = mix(vec3(.48,.25,.92),vec3(.04,.69,.92),smoothstep(.06,.68,x));
  return mist*veil*(.77+.23*mood.x)*(1.-smoothstep(.38,.93,x));
}

void main() {
  vec2 uv = gl_FragCoord.xy / size;
  vec2 p = (uv - vec2(.87,0.)) * vec2(size.x/size.y,1.);
  float r = max(1.35, size.x/size.y*.87);
  float h = mix(.19,.42,smoothstep(.8,2.4,size.x/size.y));
  h *= mix(.88,1.,journal);
  float d = length(p+vec2(0.,r-h))-r;
  vec2 cell = (gl_FragCoord.xy + vec2(.85,-.22)*time)/29.;
  float seed = hash(floor(cell));
  float star = length(fract(cell)-.1-.8*vec2(seed,hash(floor(cell)+7.)));
  float stars = (.55+.43*sin(seed*500.+time*(1.15+seed)))*exp(-star*(71.-seed*46.));
  vec2 farCell = (gl_FragCoord.xy + vec2(.31,-.08)*time)/13.;
  float point = hash(floor(farCell));
  stars += smoothstep(.72,1.,point)*.48*exp(-length(fract(farCell)-.12-point*.75)*21.);
  vec3 ground = vec3(0.);
  if (orbit < 1.) {
    ground = earth(uv,p,stars);
    if (orbit <= 0.) {
      gl_FragColor = vec4(ground,1.);
      return;
    }
  }
  float glow = .5+.5*sin(time*.45);
  float sun = exp(-abs(p.x+.32+.1*sin(time*.08))*3.);
  vec3 tint = mix(vec3(.35,.29,.8),vec3(.11,.87,1.),smoothstep(-1.3,-.25,p.x));
  tint = mix(tint, vec3(1.,.51,.19),mood.z*.65);
  tint = mix(tint, vec3(.14,.92,.78),mood.w*.46);
  float dust = clouds(p*vec2(2.,4.)+vec2(time*.009,time*.005));
  vec3 color = vec3(.018,.048,.106) + tint*dust*.24*exp(-abs(d-.18)*2.) + stars;
  color += tint*(.15+.12*glow+sun*.5)*exp(-abs(d)*(11.-4.*glow));
  color += (tint+.3)*(.5+sun)*exp(-abs(d)*70.);
  float terrain = clouds(vec2(p.x*7.+time*.009,sqrt(abs(d))*16.));
  vec3 surface = vec3(.012,.036,.08) + tint*(.05+terrain*terrain)*(.38+sun)*exp(-abs(d)*7.);
  color = mix(surface,color,smoothstep(-.009,.0,d));
  color += vec3(.63,.91,1.)*exp(-abs(d)*290.)*(.44+sun);
  vec3 day = vec3(.91,.952,.985) + (color-vec3(.24,.25,.27))*.42;
  day -= vec3(.14,.10,.01)*dust;
  day += vec3(.25,.13,.04)*exp(-abs(d)*11.);
  day = mix(vec3(.55,.74,.9)+surface*.48+vec3(.24,.16,.09)*terrain,day,smoothstep(-.02,0.,d));
  if (journal > .5) {
    color = mix(color,day,dawn);
  } else {
    float wave = .5+.5*sin(p.x*6.-time*.72);
    float rim = exp(-abs(d)*9.);
    float lit = smoothstep(-.05,.44,dawn-.26+.22*sun+.16*p.x+.32*d);
    vec3 ocean = mix(vec3(.035,.21,.42),vec3(.13,.74,.82),terrain);
    vec3 planet = mix(ocean,vec3(.98,.99,1.),smoothstep(.39,.73,terrain));
    float cities = smoothstep(.55,.78,terrain)*smoothstep(.89,.99,noise(p*350.));
    color += vec3(1.,.62,.24)*cities*(1.-smoothstep(-.018,0.,d));
    color = mix(color,planet*(.55+.45*rim),lit*(1.-smoothstep(-.04,0.,d)));
    color += vec3(.09,.26,.58)*dust*dust*(.75+mood.x*.34);
    color += nebula(uv,dust)*smoothstep(.02,.22,d);
    color += tint*rim*(mood.x*.19+mood.y*wave*.34);
    color += vec3(.49,.74,1.)*rim*dawn*(.20+sun*.54);
    color = mix(ground,color,orbit);
  }
  gl_FragColor = vec4(color,1.);
}`

// Brightness, analysis wave, warm edge, teal edge.
const moods: Record<string, number[]> = {
  queued: [.18, 0, 0, 0], cancelled: [-.45, 0, 0, 0],
  planning: [.45, .2, 0, 0], researching: [1, .2, 0, .35],
  analyzing: [.6, 1, 0, 0], awaiting_approval: [.1, 0, 1, 0],
  done: [.05, 0, 0, 1], failed: [-.32, 0, 0, 0], stopped: [-.45, 0, 0, 0],
}

export function Horizon({ stage, scene = 'journal', ascending }: {
  stage?: string; scene?: 'earth' | 'orbit' | 'journal'; ascending?: boolean
}) {
  const ref = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const canvas = ref.current!
    const gl = canvas.getContext('webgl', { antialias: false, depth: false })
    if (!gl) return
    const program = gl.createProgram()!
    function attach(type: number, code: string) {
      const shader = gl!.createShader(type)!
      gl!.shaderSource(shader, code)
      gl!.compileShader(shader)
      gl!.attachShader(program, shader)
      gl!.deleteShader(shader)
    }
    attach(gl.VERTEX_SHADER, 'attribute vec2 p; void main(){gl_Position=vec4(p,0.,1.);}')
    attach(gl.FRAGMENT_SHADER, sky)
    gl.linkProgram(program)
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      gl.deleteProgram(program)
      return
    }
    canvas.dataset.ready = 'true'
    gl.useProgram(program)
    const buffer = gl.createBuffer()
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1, 3,-1, -1,3]), gl.STATIC_DRAW)
    const point = gl.getAttribLocation(program, 'p')
    gl.enableVertexAttribArray(point)
    gl.vertexAttribPointer(point, 2, gl.FLOAT, false, 0, 0)
    const size = gl.getUniformLocation(program, 'size')
    const time = gl.getUniformLocation(program, 'time')
    const root = document.documentElement
    const cover = canvas.dataset.scene === 'journal'
    gl.uniform1f(gl.getUniformLocation(program, 'journal'), cover ? 1 : 0)
    const mood = gl.getUniformLocation(program, 'mood')
    const dawn = gl.getUniformLocation(program, 'dawn')
    const target = () => moods[canvas.dataset.stage ?? ''] ?? [0,0,0,0]
    let current = target()
    const orbit = gl.getUniformLocation(program, 'orbit')
    const lift = gl.getUniformLocation(program, 'lift')
    const daylight = () => Number(root.dataset.theme === 'light')
    const orbital = () => Number(canvas.dataset.scene !== 'earth')
    let light = daylight()
    let position = orbital()
    let liftAmount = 0
    let ascent = false
    let destination = position
    let lastDraw = performance.now()
    const approach = (value: number, end: number, step: number) =>
      value + Math.sign(end - value) * Math.min(step, Math.abs(end - value))
    let elapsed = 0
    const motion = matchMedia('(prefers-reduced-motion: reduce)')
    let visible = false
    let frame = 0
    let last = -Infinity
    function draw(now: number) {
      const still = motion.matches || root.dataset.background === 'still'
      if (now - last >= 41) {
        const delta = (now - lastDraw) / 1000
        lastDraw = now
        const dt = Math.min(.1, delta)
        const blend = still ? 1 : 1 - Math.exp(-dt * 1.3)
        const goal = target()
        current = current.map((v, i) => v + (goal[i] - v) * blend)
        if (destination !== orbital()) {
          // Keep the current blend when navigation interrupts the delayed ascent.
          if (ascent) position = Math.max(0, (position - .24) / .76)
          destination = orbital()
          ascent = canvas.dataset.ascent === 'true' && position === 0
        }
        light = still ? daylight() : approach(light, daylight(), delta / 1.5)
        position = still ? destination : approach(position, destination, delta / (ascent ? 1.1 : .35))
        const blendScene = ascent ? Math.max(0, (position - .24) / .76) : position
        gl!.uniform1f(orbit, blendScene * blendScene * (3 - 2 * blendScene))
        liftAmount = still ? 0 : ascent ? Math.sin(position * Math.PI) : approach(liftAmount, 0, delta / .25)
        gl!.uniform1f(lift, liftAmount)
        elapsed += dt * (cover ? .45 : 1 + current[0] * .6)
        gl!.uniform4fv(mood, current)
        gl!.uniform1f(dawn, light)
        gl!.uniform1f(time, still ? 0 : elapsed)
        gl!.drawArrays(gl!.TRIANGLES, 0, 3)
        last = now
      }
      if (!still) frame = requestAnimationFrame(draw)
    }
    function refresh() {
      cancelAnimationFrame(frame)
      if (!visible || document.hidden || root.dataset.background === 'off' || (!cover && document.querySelector('.journal[open]'))) return
      const scale = Math.min(devicePixelRatio, (cover ? 1600 : 1320) / canvas.clientWidth, 850 / canvas.clientHeight)
      const width = Math.round(canvas.clientWidth * scale)
      const height = Math.round(canvas.clientHeight * scale)
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width
        canvas.height = height
      }
      gl!.viewport(0, 0, canvas.width, canvas.height)
      gl!.uniform2f(size, canvas.width, canvas.height)
      last = -Infinity
      draw(performance.now())
    }
    const changes = new MutationObserver(refresh)
    changes.observe(root, { attributes: true, attributeFilter: ['data-theme', 'data-background'] })
    changes.observe(canvas, { attributes: true, attributeFilter: ['data-stage', 'data-scene', 'data-ascent'] })
    if (!cover) changes.observe(document.body, { childList: true })
    const resize = new ResizeObserver(refresh)
    const view = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; refresh() })
    resize.observe(canvas)
    view.observe(canvas)
    motion.addEventListener('change', refresh)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      delete canvas.dataset.ready
      cancelAnimationFrame(frame)
      changes.disconnect()
      view.disconnect()
      resize.disconnect()
      motion.removeEventListener('change', refresh)
      document.removeEventListener('visibilitychange', refresh)
      gl.deleteBuffer(buffer)
      gl.deleteProgram(program)
    }
  }, [])
  return <canvas aria-hidden="true" data-scene={scene} data-ascent={ascending} data-stage={stage} ref={ref}/>
}
