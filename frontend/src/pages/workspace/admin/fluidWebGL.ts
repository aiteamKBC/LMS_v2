type Surface = { texture: WebGLTexture; framebuffer: WebGLFramebuffer; width: number; height: number };
type Pair = { read: Surface; write: Surface };

const vertexSource = `#version 300 es
precision highp float;
in vec2 position;
out vec2 uv;
void main() { uv = position * 0.5 + 0.5; gl_Position = vec4(position, 0.0, 1.0); }`;

const fragmentHeader = `#version 300 es
precision highp float;
in vec2 uv;
out vec4 result;
vec4 smoothSample(sampler2D tex, vec2 p) {
  vec2 size = vec2(textureSize(tex, 0));
  vec2 at = clamp(p, vec2(0.0), vec2(1.0)) * size - 0.5;
  vec2 base = floor(at), f = fract(at);
  vec2 a = (base + 0.5) / size;
  vec2 stepSize = 1.0 / size;
  return mix(mix(texture(tex, a), texture(tex, a + vec2(stepSize.x, 0.0)), f.x),
             mix(texture(tex, a + vec2(0.0, stepSize.y)), texture(tex, a + stepSize), f.x), f.y);
}
`;

const shaders = {
  splat: `uniform sampler2D inputTex; uniform vec2 point; uniform vec3 value; uniform float aspect; uniform float radius;
    void main() { vec2 d = uv - point; d.x *= aspect; float ink = exp(-dot(d,d) / radius); result = texture(inputTex, uv) + vec4(value * ink, 0.0); }`,
  advect: `uniform sampler2D source; uniform sampler2D velocity; uniform float dt; uniform float dissipation;
    void main() { vec2 v = smoothSample(velocity, uv).xy; result = smoothSample(source, uv - dt * v) * dissipation; }`,
  divergence: `uniform sampler2D velocity; uniform vec2 texel;
    void main() { float l=texture(velocity,uv-vec2(texel.x,0)).x, r=texture(velocity,uv+vec2(texel.x,0)).x;
      float b=texture(velocity,uv-vec2(0,texel.y)).y, t=texture(velocity,uv+vec2(0,texel.y)).y;
      result=vec4(0.5*(r-l+t-b),0,0,1); }`,
  pressure: `uniform sampler2D pressure; uniform sampler2D divergence; uniform vec2 texel;
    void main() { float l=texture(pressure,uv-vec2(texel.x,0)).x, r=texture(pressure,uv+vec2(texel.x,0)).x;
      float b=texture(pressure,uv-vec2(0,texel.y)).x, t=texture(pressure,uv+vec2(0,texel.y)).x;
      result=vec4((l+r+b+t-texture(divergence,uv).x)*0.25,0,0,1); }`,
  gradient: `uniform sampler2D pressure; uniform sampler2D velocity; uniform vec2 texel;
    void main() { float l=texture(pressure,uv-vec2(texel.x,0)).x, r=texture(pressure,uv+vec2(texel.x,0)).x;
      float b=texture(pressure,uv-vec2(0,texel.y)).x, t=texture(pressure,uv+vec2(0,texel.y)).x;
      result=vec4(texture(velocity,uv).xy-0.5*vec2(r-l,t-b),0,1); }`,
  curl: `uniform sampler2D velocity; uniform vec2 texel;
    void main() { float l=texture(velocity,uv-vec2(texel.x,0)).y, r=texture(velocity,uv+vec2(texel.x,0)).y;
      float b=texture(velocity,uv-vec2(0,texel.y)).x, t=texture(velocity,uv+vec2(0,texel.y)).x;
      result=vec4(0.5*(r-l-t+b),0,0,1); }`,
  vorticity: `uniform sampler2D velocity; uniform sampler2D curl; uniform vec2 texel; uniform float dt;
    void main() { float l=abs(texture(curl,uv-vec2(texel.x,0)).x), r=abs(texture(curl,uv+vec2(texel.x,0)).x);
      float b=abs(texture(curl,uv-vec2(0,texel.y)).x), t=abs(texture(curl,uv+vec2(0,texel.y)).x);
      vec2 force=vec2(t-b,l-r); force /= length(force)+0.0001;
      result=vec4(texture(velocity,uv).xy+dt*force*texture(curl,uv).x*16.0,0,1); }`,
  display: `uniform sampler2D dye;
    void main() { vec3 ink=max(smoothSample(dye,uv).rgb,vec3(0.0)); float density=max(max(ink.r,ink.g),ink.b);
      float alpha=clamp(sqrt(density) * 0.82,0.0,0.80); vec3 color=vec3(0.31,0.08,0.58)+min(density,1.0)*vec3(0.11,0.05,0.14);
      result=vec4(color*alpha,alpha); }`,
} as const;

type ShaderName = keyof typeof shaders;

/** GPU dye advection and pressure projection. All textures are local and disposable. */
export class FluidWebGL {
  private readonly gl: WebGL2RenderingContext;
  private readonly programs = new Map<ShaderName, WebGLProgram>();
  private readonly surfaces: Surface[] = [];
  private readonly quad: WebGLBuffer;
  private readonly velocity: Pair;
  private readonly dye: Pair;
  private readonly pressure: Pair;
  private readonly divergence: Surface;
  private readonly curl: Surface;
  private readonly texel: [number, number];
  private readonly aspect: number;

  constructor(canvas: HTMLCanvasElement, width: number, height: number) {
    const gl = canvas.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false });
    if (!gl || !gl.getExtension('EXT_color_buffer_float')) throw new Error('WebGL2 floating-point rendering is unavailable');
    this.gl = gl;
    this.aspect = width / height;
    canvas.width = Math.max(1, Math.min(1600, Math.round(width * Math.min(window.devicePixelRatio || 1, 1.5))));
    canvas.height = Math.max(1, Math.round(canvas.width / this.aspect));
    const quad = gl.createBuffer();
    if (!quad) throw new Error('Unable to initialize fluid geometry');
    this.quad = quad;
    gl.bindBuffer(gl.ARRAY_BUFFER, quad);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1, 1,-1, -1,1, 1,1]), gl.STATIC_DRAW);
    for (const name of Object.keys(shaders) as ShaderName[]) this.programs.set(name, this.createProgram(shaders[name]));
    const simWidth = this.aspect >= 1 ? Math.round(128 * this.aspect) : 128;
    const simHeight = this.aspect >= 1 ? 128 : Math.round(128 / this.aspect);
    const dyeWidth = this.aspect >= 1 ? Math.round(512 * this.aspect) : 512;
    const dyeHeight = this.aspect >= 1 ? 512 : Math.round(512 / this.aspect);
    this.texel = [1 / simWidth, 1 / simHeight];
    this.velocity = this.pair(simWidth, simHeight);
    this.pressure = this.pair(simWidth, simHeight);
    this.divergence = this.surface(simWidth, simHeight);
    this.curl = this.surface(simWidth, simHeight);
    this.dye = this.pair(dyeWidth, dyeHeight);
  }

  private createProgram(fragment: string) {
    const gl = this.gl;
    const compile = (type: number, source: string) => {
      const shader = gl.createShader(type);
      if (!shader) throw new Error('Unable to create fluid shader');
      gl.shaderSource(shader, source); gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
        const error = gl.getShaderInfoLog(shader); gl.deleteShader(shader);
        throw new Error(`Fluid shader compilation failed: ${error}`);
      }
      return shader;
    };
    const vertex = compile(gl.VERTEX_SHADER, vertexSource);
    const pixel = compile(gl.FRAGMENT_SHADER, fragmentHeader + fragment);
    const program = gl.createProgram();
    if (!program) throw new Error('Unable to create fluid program');
    gl.attachShader(program, vertex); gl.attachShader(program, pixel); gl.linkProgram(program);
    gl.deleteShader(vertex); gl.deleteShader(pixel);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      const error = gl.getProgramInfoLog(program); gl.deleteProgram(program);
      throw new Error(`Fluid shader linking failed: ${error}`);
    }
    return program;
  }

  private surface(width: number, height: number): Surface {
    const gl = this.gl;
    const texture = gl.createTexture(), framebuffer = gl.createFramebuffer();
    if (!texture || !framebuffer) throw new Error('Unable to create fluid texture');
    gl.bindTexture(gl.TEXTURE_2D, texture);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, width, height, 0, gl.RGBA, gl.HALF_FLOAT, null);
    gl.bindFramebuffer(gl.FRAMEBUFFER, framebuffer);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, texture, 0);
    if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) throw new Error('Fluid framebuffer is unavailable');
    gl.viewport(0, 0, width, height); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    const surface = { texture, framebuffer, width, height };
    this.surfaces.push(surface);
    return surface;
  }

  private pair(width: number, height: number): Pair { return { read: this.surface(width, height), write: this.surface(width, height) }; }
  private swap(pair: Pair) { [pair.read, pair.write] = [pair.write, pair.read]; }

  private draw(name: ShaderName, target: Surface | null, textures: Record<string, Surface>, values: Record<string, number | number[]>) {
    const gl = this.gl, program = this.programs.get(name)!;
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
    const position = gl.getAttribLocation(program, 'position');
    gl.enableVertexAttribArray(position); gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0);
    let unit = 0;
    for (const [key, surface] of Object.entries(textures)) {
      gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, surface.texture);
      gl.uniform1i(gl.getUniformLocation(program, key), unit++);
    }
    for (const [key, value] of Object.entries(values)) {
      const location = gl.getUniformLocation(program, key);
      if (typeof value === 'number') gl.uniform1f(location, value);
      else if (value.length === 2) gl.uniform2f(location, value[0], value[1]);
      else gl.uniform3f(location, value[0], value[1], value[2]);
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, target?.framebuffer ?? null);
    gl.viewport(0, 0, target?.width ?? gl.canvas.width, target?.height ?? gl.canvas.height);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }

  splat(x: number, y: number, dx: number, dy: number, amount = 1) {
    const point = [x, 1 - y];
    this.draw('splat', this.velocity.write, { inputTex: this.velocity.read }, { point, aspect: this.aspect, radius: 0.0012, value: [Math.max(-0.03, Math.min(0.03, dx)) * 15, -Math.max(-0.03, Math.min(0.03, dy)) * 15, 0] });
    this.swap(this.velocity);
    this.draw('splat', this.dye.write, { inputTex: this.dye.read }, { point, aspect: this.aspect, radius: 0.00045, value: [0.13 * amount, 0.06 * amount, 0.22 * amount] });
    this.swap(this.dye);
  }

  step(dt: number) {
    const texel = this.texel;
    this.draw('curl', this.curl, { velocity: this.velocity.read }, { texel });
    this.draw('vorticity', this.velocity.write, { velocity: this.velocity.read, curl: this.curl }, { texel, dt }); this.swap(this.velocity);
    this.draw('divergence', this.divergence, { velocity: this.velocity.read }, { texel });
    for (let i = 0; i < 14; i++) { this.draw('pressure', this.pressure.write, { pressure: this.pressure.read, divergence: this.divergence }, { texel }); this.swap(this.pressure); }
    this.draw('gradient', this.velocity.write, { pressure: this.pressure.read, velocity: this.velocity.read }, { texel }); this.swap(this.velocity);
    this.draw('advect', this.velocity.write, { source: this.velocity.read, velocity: this.velocity.read }, { dt, dissipation: 0.99 }); this.swap(this.velocity);
    this.draw('advect', this.dye.write, { source: this.dye.read, velocity: this.velocity.read }, { dt, dissipation: 0.992 }); this.swap(this.dye);
    this.draw('display', null, { dye: this.dye.read }, {});
  }

  dispose() {
    const gl = this.gl;
    gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    for (const surface of this.surfaces) { gl.deleteFramebuffer(surface.framebuffer); gl.deleteTexture(surface.texture); }
    for (const program of this.programs.values()) gl.deleteProgram(program);
    gl.deleteBuffer(this.quad);
  }
}
