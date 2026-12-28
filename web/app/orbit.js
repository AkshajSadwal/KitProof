import { useEffect, useRef } from "react";

// Adapted from Particle Atlas's forms.ts and stage.ts. Generate the interleaved
// latitude rings on the GPU so one draw needs no mesh buffers or scene library.
const vertex = `#version 300 es
precision highp float;
uniform float clock, pixel, activity;
uniform vec2 cursor;
out vec3 tint;
out float opacity;
mat2 turn(float a) { return mat2(cos(a),sin(a),-sin(a),cos(a)); }

void main() {
  int i = gl_VertexID;
  vec3 p;
  if (i < 19000) {
    float row = float((i*31)%113);
    float lat = ((row+.5)/113.)*3.141593;
    float lng = float(i/113)*2.39996323 + row*.018;
    float seed = fract(float(i)*.618034);
    float r = 1.09 + .014*sin(7.*lng + 5.*lat);
    p = r*vec3(sin(lat)*cos(lng),cos(lat),sin(lat)*sin(lng));
    p += normalize(p)*.016*sin(clock*.55+seed*30.)*sin(seed*7.);
    float bands = sin(p.y*7.+p.x*3.+p.z*2.)+.78*sin(p.x*6.-p.y*4.+p.z*5.)+.28*sin(p.z*13.+p.x*4.);
    float land = smoothstep(-.15,.65,bands);
    p.xz = turn(clock*.14 + cursor.x*.3)*p.xz;
    p.yz = turn(.27 - cursor.y*.22)*p.yz;
    p.xy = turn(-.28)*p.xy;
    vec3 n = normalize(p);
    float light = max(0.,dot(n,normalize(vec3(.55,.61,1.))));
    float rim = pow(1.-abs(n.z),2.);
    float warm = smoothstep(.12,.72,sin(p.x*2.1-p.y*3.3+p.z*2.2)*.64-.85*p.x);
    vec3 blue = mix(vec3(.18,.39,.66),vec3(.59,.84,1.),light);
    vec3 orange = mix(vec3(.84,.28,.045),vec3(1.,.59,.26),light);
    float glint = pow(max(0.,dot(n,normalize(vec3(.68,.52,.67)))),9.);
    tint = mix(blue,orange,warm) + vec3(.37,.51,.72)*(glint*.59+rim*.42);
    float seam = exp(-13.*abs(p.y+.25*sin(p.x*3.+clock*.09)-.25*p.x-.14));
    tint += seam*mix(vec3(.55,.16,.015),vec3(.23,.46,.68),smoothstep(-.15,.5,p.x));
    opacity = (.36+.58*light+.30*rim)*(.68+.45*land)*(.66+.38*seed)+seam*.33;
    opacity *= .22+.78*smoothstep(-.35,.35,n.z);
    gl_PointSize = pixel*(1.78+seed*.92+rim*.39+glint*.44+seam*.63);
  } else {
    // Sample two tilted orbits. Hide their far sides behind the globe.
    float side = float(i%2);
    float phase = float((i-19000)/2)/1600.;
    float theta = phase*6.283185;
    p = vec3(2.25*cos(theta),.56*sin(theta),2.18*sin(theta));
    p.xy = turn(mix(-.38,.33,side)+.04*sin(clock*.28)+cursor.y*.07)*p.xy;
    float age = fract(clock*.045 + side*.5 - phase);
    float tail = exp(-age*23.);
    float spark = exp(-age*175.);
    vec3 tone = mix(vec3(1.,.39,.13),vec3(.44,.73,1.),side);
    tint = mix(tone,vec3(1.,.91,.79),spark*.8);
    opacity = .23+.21*smoothstep(-1.3,.9,p.z)+tail*.47+activity*.12;
    if (p.z<0.) opacity *= smoothstep(1.06,1.13,length(p.xy));
    gl_PointSize = pixel*(1.65+tail*1.6+spark*4.);
  }
  gl_Position = vec4(p.xy/vec2(2.45,1.47),0.,1.);
}`;

const fragment = `#version 300 es
precision mediump float;
in vec3 tint;
in float opacity;
out vec4 color;
void main() {
  float d = length(gl_PointCoord-.5)*2.;
  if (d>1.) discard;
  color = vec4(tint,(1.-smoothstep(.08,.79,d)+.18*(1.-d*d))*opacity);
}`;

function createProgram(gl) {
  const program = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    gl.deleteProgram(program);
    return null;
  }
  return program;
}

export default function Orbit({ active }) {
  const ref = useRef(null);
  useEffect(() => {
    const canvas = ref.current;
    const host = canvas.parentElement;
    const gl = canvas.getContext("webgl2", { alpha: true, depth: false, antialias: false });
    if (!gl) return;
    const program = createProgram(gl);
    if (!program) return;
    gl.useProgram(program);
    gl.enable(gl.BLEND);
    gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    const uniform = name => gl.getUniformLocation(program, name);
    const clock = uniform("clock"), cursor = uniform("cursor"), activity = uniform("activity");
    const reduce = matchMedia("(prefers-reduced-motion: reduce)");
    let visible = false, frame, last = 0, time = 0, x = 0, y = 0, tx = 0, ty = 0;

    function draw(now) {
      const dt = Math.min(.05, (now - last) / 1000);
      last = now;
      const working = canvas.dataset.active === "true";
      if (!reduce.matches) {
        time += dt * (working ? 1.65 : 1);
        x += (tx - x) * (1 - Math.exp(-dt * 8));
        y += (ty - y) * (1 - Math.exp(-dt * 8));
        frame = requestAnimationFrame(draw);
      }
      gl.uniform1f(clock, time);
      gl.uniform2f(cursor, x, y);
      gl.uniform1f(activity, working ? 1 : 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.drawArrays(gl.POINTS, 0, 22200);
      if (!canvas.classList.contains("ready")) canvas.classList.add("ready");
    }

    function schedule() {
      cancelAnimationFrame(frame);
      if (visible && !document.hidden && !gl.isContextLost()) frame = requestAnimationFrame(draw);
    }
    const resize = new ResizeObserver(([{ contentRect }]) => {
      canvas.width = Math.round(contentRect.width * Math.min(devicePixelRatio, 2));
      canvas.height = Math.round(canvas.width * .6);
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.uniform1f(uniform("pixel"), Math.max(.65, canvas.width / 665));
      schedule();
    });
    const view = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      schedule();
    });
    const controller = new AbortController();
    const { signal } = controller;
    resize.observe(host);
    view.observe(host);
    reduce.addEventListener("change", schedule, { signal });
    document.addEventListener("visibilitychange", schedule, { signal });
    canvas.addEventListener("webglcontextlost", () => {
      canvas.classList.remove("ready");
      cancelAnimationFrame(frame);
    }, { signal });
    host.addEventListener("pointermove", e => {
      if (reduce.matches || e.pointerType === "touch") return;
      const rect = host.getBoundingClientRect();
      tx = (e.clientX - rect.left) / rect.width * 2 - 1;
      ty = 1 - (e.clientY - rect.top) / rect.height * 2;
    }, { signal });
    host.addEventListener("pointerleave", () => { tx = ty = 0; }, { signal });
    return () => {
      controller.abort();
      view.disconnect();
      resize.disconnect();
      cancelAnimationFrame(frame);
      gl.deleteProgram(program);
    };
  }, []);
  return <canvas ref={ref} data-active={active} aria-hidden="true" />;
}
