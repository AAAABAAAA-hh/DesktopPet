/**
 * Native WebGL2 Live2D Cubism 3/4/5 Renderer for Deskling (``.model3.json``)
 *
 * Zero PixiJS bloat! Directly drives ``window.Live2DCubismCore`` with:
 *   - Hardware WebGL2 rendering (premultiplied alpha, additive/multiply blend,
 *     stencil-buffer clipping masks + inverted masks, draw-order sorting)
 *   - Built-in ``.motion3.json`` curve evaluator (Linear / Bezier / Stepped / InvStepped)
 *   - Built-in ``.exp3.json`` expression blender (Add / Multiply / Overwrite)
 *   - Built-in ``.physics3.json`` spring pendulum solver driven by head/body motion
 *     AND Deskling's live ``windStrength`` slider + desktop movement velocity!
 *   - Full live parameter binding: Head tracking (``headTrackGain``), Spine/Body sway
 *     (``spineSwayGain``), Blink + Eye Saccades, Real-time Lip-Sync, Blush, Music groove,
 *     Typing rhythm, Edge peek, and Affection hidden actions!
 *   - Automatic graceful fallback to Anime25D if Cubism Core JS is not yet installed.
 */

import { clamp, damp, lerp } from './pose_engine.js';

// ---------------------------------------------------------------------------
// Pure testable Live2D math helpers (.motion3.json & .physics3.json)
// ---------------------------------------------------------------------------

/**
 * Evaluate a single Live2D Cubism 3/4 ``.motion3.json`` curve at time ``t``.
 * Segments format: `[t0, v0, segType, ..., t1, v1, ...]` where segType is:
 *   0 = Linear, 1 = Cubic Bezier (cx1, cy1, cx2, cy2), 2 = Stepped, 3 = InverseStepped.
 */
export function evaluateMotionCurve(segments, t) {
  if (!Array.isArray(segments) || segments.length < 2) return 0;
  if (t <= segments[0]) return segments[1];

  let i = 0;
  let lastT = segments[0];
  let lastV = segments[1];
  while (i + 2 < segments.length) {
    const segType = segments[i + 2];
    if (segType === 1) {
      // Cubic Bezier: t0, v0, 1, cx1, cy1, cx2, cy2, t1, v1
      if (i + 8 >= segments.length) break;
      const t0 = lastT;
      const v0 = lastV;
      const cy1 = segments[i + 4];
      const cy2 = segments[i + 6];
      const t1 = segments[i + 7];
      const v1 = segments[i + 8];
      if (t <= t1) {
        const u = clamp((t - t0) / Math.max(1e-5, t1 - t0), 0, 1);
        const inv = 1 - u;
        return (
          inv * inv * inv * v0 +
          3 * inv * inv * u * cy1 +
          3 * inv * u * u * cy2 +
          u * u * u * v1
        );
      }
      lastT = t1;
      lastV = v1;
      i += 7;
    } else if (segType === 0 || segType === 2 || segType === 3) {
      // Linear / Stepped / InverseStepped: t0, v0, type, t1, v1
      if (i + 4 >= segments.length) break;
      const t0 = lastT;
      const v0 = lastV;
      const t1 = segments[i + 3];
      const v1 = segments[i + 4];
      if (t <= t1) {
        if (segType === 2) return v0;
        if (segType === 3) return v1;
        const u = clamp((t - t0) / Math.max(1e-5, t1 - t0), 0, 1);
        return lerp(v0, v1, u);
      }
      lastT = t1;
      lastV = v1;
      i += 3;
    } else {
      break;
    }
  }
  return lastV;
}

export function parseMotion3(json) {
  if (!json || typeof json !== 'object') return null;
  const meta = json.Meta || {};
  const curves = Array.isArray(json.Curves) ? json.Curves : [];
  return {
    duration: Math.max(0.1, Number(meta.Duration) || 2.0),
    loop: Boolean(meta.Loop),
    curves: curves
      .filter((c) => c && c.Target === 'Parameter' && typeof c.Id === 'string' && Array.isArray(c.Segments))
      .map((c) => ({ id: c.Id, segments: c.Segments })),
  };
}

/**
 * Create a lightweight pendulum physics rig from ``.physics3.json`` settings.
 */
export function createPhysics3Rig(json) {
  const settings = Array.isArray(json?.PhysicsSettings) ? json.PhysicsSettings : [];
  const rigs = [];
  for (const s of settings) {
    const vertices = Array.isArray(s.Vertices) ? s.Vertices : [];
    if (vertices.length < 2) continue;
    rigs.push({
      inputs: Array.isArray(s.Input) ? s.Input : [],
      outputs: Array.isArray(s.Output) ? s.Output : [],
      particles: vertices.map((v) => ({
        x: Number(v.Position?.X) || 0,
        y: Number(v.Position?.Y) || 0,
        vx: 0,
        vy: 0,
        mobility: Number.isFinite(v.Mobility) ? v.Mobility : 1.0,
        delay: Math.max(0.05, Number(v.Delay) || 0.8),
        accel: Number.isFinite(v.Acceleration) ? v.Acceleration : 1.0,
        radius: Math.max(0.05, Number(v.Radius) || 1.0),
      })),
    });
  }
  return rigs;
}

/**
 * Advance ``.physics3.json`` spring pendulums with head/body motion + live wind force.
 * ``getParam(id)`` / ``setParam(id, val, weight)`` bridge directly into the model.
 */
export function stepPhysics3Rig(rigs, dt, getParam, addParam, { windX = 0, windY = 0 } = {}) {
  if (!Array.isArray(rigs) || rigs.length === 0) return;
  const stepDt = clamp(dt, 1 / 120, 1 / 24);
  for (const rig of rigs) {
    let totalX = 0;
    let totalAngle = 0;
    for (const inp of rig.inputs) {
      const id = inp?.Source?.Id;
      if (!id) continue;
      const v = getParam(id);
      const w = (Number(inp.Weight) || 0) * 0.01;
      const sign = inp.Reflect ? -1 : 1;
      if (inp.Type === 'X') totalX += v * w * sign;
      else if (inp.Type === 'Angle') totalAngle += v * w * sign;
    }

    const root = rig.particles[0];
    root.x = totalX * 0.08;
    root.y = 0;

    for (let i = 1; i < rig.particles.length; i++) {
      const prev = rig.particles[i - 1];
      const cur = rig.particles[i];
      const gravityAngle = totalAngle * 0.035 + windX * 0.35;
      const targetX = prev.x + Math.sin(gravityAngle) * cur.radius;
      const targetY = prev.y + Math.cos(gravityAngle) * cur.radius + windY * 0.15;
      const stiffness = 18.0 * cur.accel / cur.delay;
      const damping = 5.2 / Math.sqrt(cur.delay);
      cur.vx += ((targetX - cur.x) * stiffness - cur.vx * damping) * stepDt;
      cur.vy += ((targetY - cur.y) * stiffness - cur.vy * damping) * stepDt;
      cur.x += cur.vx * stepDt * cur.mobility;
      cur.y += cur.vy * stepDt * cur.mobility;
      // Keep pendulum distance bounded
      const dx = cur.x - prev.x;
      const dy = cur.y - prev.y;
      const dist = Math.hypot(dx, dy);
      if (dist > 1e-4) {
        const scale = cur.radius / dist;
        cur.x = prev.x + dx * scale;
        cur.y = prev.y + dy * scale;
      }
    }

    const tip = rig.particles[rig.particles.length - 1];
    const base = rig.particles[rig.particles.length - 2];
    const swingAngle = Math.atan2(tip.x - base.x, Math.max(0.01, tip.y - base.y));
    for (const out of rig.outputs) {
      const id = out?.Destination?.Id;
      if (!id) continue;
      const scale = Number(out.Scale) || 1.0;
      const w = (Number(out.Weight) || 100) * 0.01;
      const sign = out.Reflect ? -1 : 1;
      addParam(id, clamp(swingAngle * scale * 0.28 * sign, -1.5, 1.5), w);
    }
  }
}

// ---------------------------------------------------------------------------
// WebGL2 Shaders (Premultiplied Alpha + Hardware Stencil Masking)
// ---------------------------------------------------------------------------

const VERT_SRC = `#version 300 es
precision mediump float;
in vec2 aPos;
in vec2 aUv;
uniform vec2 uScale;
uniform vec2 uOffset;
uniform float uCos;
uniform float uSin;
out vec2 vUv;
void main() {
  vec2 p = aPos * uScale;
  vec2 r = vec2(p.x * uCos - p.y * uSin, p.x * uSin + p.y * uCos);
  gl_Position = vec4(r + uOffset, 0.0, 1.0);
  vUv = vec2(aUv.x, 1.0 - aUv.y);
}
`;

const FRAG_SRC = `#version 300 es
precision mediump float;
in vec2 vUv;
uniform sampler2D uTex;
uniform float uOpacity;
uniform vec3 uTint;
uniform float uMaskOnly;
out vec4 outColor;
void main() {
  vec4 c = texture(uTex, vUv);
  if (uMaskOnly > 0.5) {
    if (c.a < 0.02) discard;
    outColor = vec4(1.0);
    return;
  }
  c.rgb *= uTint;
  outColor = c * uOpacity;
}
`;

let _cubismCorePromise = null;

function ensureCubismCoreLoaded(coreUrl) {
  if (typeof window !== 'undefined' && window.Live2DCubismCore) {
    return Promise.resolve(window.Live2DCubismCore);
  }
  if (!coreUrl || typeof document === 'undefined') {
    return Promise.resolve(null);
  }
  if (_cubismCorePromise) return _cubismCorePromise;
  _cubismCorePromise = new Promise((resolve) => {
    const script = document.createElement('script');
    script.src = coreUrl;
    script.async = true;
    script.onload = () => resolve(window.Live2DCubismCore || null);
    script.onerror = () => {
      _cubismCorePromise = null;
      resolve(null);
    };
    document.head.appendChild(script);
  });
  return _cubismCorePromise;
}

function compileShader(gl, type, src) {
  const sh = gl.createShader(type);
  gl.shaderSource(sh, src);
  gl.compileShader(sh);
  if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
    const info = gl.getShaderInfoLog(sh);
    gl.deleteShader(sh);
    throw new Error(`Live2D shader error: ${info}`);
  }
  return sh;
}

export class Live2DStageController {
  constructor(canvas) {
    this.canvas = canvas;
    this.gl = null;
    this.program = null;
    this.loc = {};
    this.coreModel = null;
    this.moc = null;
    this.textures = [];
    this.drawBuffers = [];
    this.paramIndex = new Map();
    this.physicsRig = [];
    this.expressions = new Map();
    this.motions = new Map();
    this.activeMotion = null;
    this.activeMotionTime = 0;
    this.eyeBlinkIds = ['ParamEyeLOpen', 'ParamEyeROpen'];
    this.lipSyncIds = ['ParamMouthOpenY'];
    this.active = false;
    this.mode = 'none'; // 'none' | 'cubism' | 'fallback'
    this.tint = [1, 1, 1];
    this._saccade = { x: 0, y: 0, tx: 0, ty: 0, timer: 1.5 };
    this._smoothParams = new Map();
    this._loadGen = 0;
  }

  _initGL() {
    if (this.gl || !this.canvas) return Boolean(this.gl);
    const gl = this.canvas.getContext('webgl2', {
      alpha: true,
      premultipliedAlpha: true,
      antialias: true,
      stencil: true,
      preserveDrawingBuffer: false,
    });
    if (!gl) return false;
    const vs = compileShader(gl, gl.VERTEX_SHADER, VERT_SRC);
    const fs = compileShader(gl, gl.FRAGMENT_SHADER, FRAG_SRC);
    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      gl.deleteProgram(prog);
      return false;
    }
    this.gl = gl;
    this.program = prog;
    this.loc = {
      aPos: gl.getAttribLocation(prog, 'aPos'),
      aUv: gl.getAttribLocation(prog, 'aUv'),
      uScale: gl.getUniformLocation(prog, 'uScale'),
      uOffset: gl.getUniformLocation(prog, 'uOffset'),
      uCos: gl.getUniformLocation(prog, 'uCos'),
      uSin: gl.getUniformLocation(prog, 'uSin'),
      uTex: gl.getUniformLocation(prog, 'uTex'),
      uOpacity: gl.getUniformLocation(prog, 'uOpacity'),
      uTint: gl.getUniformLocation(prog, 'uTint'),
      uMaskOnly: gl.getUniformLocation(prog, 'uMaskOnly'),
    };
    return true;
  }

  resize(width, height, pixelRatio = 1) {
    if (!this.canvas) return;
    const w = Math.max(16, Math.round(width * pixelRatio));
    const h = Math.max(16, Math.round(height * pixelRatio));
    if (this.canvas.width !== w || this.canvas.height !== h) {
      this.canvas.width = w;
      this.canvas.height = h;
    }
    this.canvas.style.width = `${width}px`;
    this.canvas.style.height = `${height}px`;
    if (this.gl) {
      this.gl.viewport(0, 0, w, h);
    }
  }

  setCircadianTint(color) {
    if (!color) return;
    this.tint[0] = color.r ?? 1;
    this.tint[1] = color.g ?? 1;
    this.tint[2] = color.b ?? 1;
  }

  clear() {
    this._loadGen++;
    this.active = false;
    this.mode = 'none';
    this.activeMotion = null;
    this.activeMotionTime = 0;
    this.paramIndex.clear();
    this.expressions.clear();
    this.motions.clear();
    this.physicsRig = [];
    this._smoothParams.clear();

    if (this.gl) {
      const gl = this.gl;
      for (const tex of this.textures) gl.deleteTexture(tex);
      for (const db of this.drawBuffers) {
        gl.deleteBuffer(db.posBuf);
        gl.deleteBuffer(db.uvBuf);
        gl.deleteBuffer(db.idxBuf);
      }
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.STENCIL_BUFFER_BIT);
    }
    this.textures = [];
    this.drawBuffers = [];

    if (this.coreModel && typeof this.coreModel.release === 'function') {
      try { this.coreModel.release(); } catch (_) {}
    }
    if (this.moc && typeof this.moc.release === 'function') {
      try { this.moc.release(); } catch (_) {}
    }
    this.coreModel = null;
    this.moc = null;
    if (this.canvas) {
      this.canvas.style.display = 'none';
    }
  }

  async load(model3Url, { cubismCoreUrl = '' } = {}) {
    this.clear();
    const gen = this._loadGen;
    const Core = await ensureCubismCoreLoaded(cubismCoreUrl);
    if (gen !== this._loadGen) return false;
    if (!Core || !this._initGL()) {
      this.mode = 'fallback';
      return false;
    }

    const baseUrl = model3Url.slice(0, model3Url.lastIndexOf('/') + 1);
    const resolveRel = (rel) => new URL(rel, baseUrl).href;

    const model3Resp = await fetch(model3Url);
    if (!model3Resp.ok) throw new Error(`HTTP ${model3Resp.status} loading ${model3Url}`);
    const model3 = await model3Resp.json();
    if (gen !== this._loadGen) return false;

    const refs = model3.FileReferences || {};
    if (!refs.Moc || !Array.isArray(refs.Textures) || refs.Textures.length === 0) {
      throw new Error('Invalid .model3.json FileReferences');
    }

    // Load .moc3 binary
    const mocResp = await fetch(resolveRel(refs.Moc));
    if (!mocResp.ok) throw new Error(`HTTP ${mocResp.status} loading .moc3`);
    const mocBuf = await mocResp.arrayBuffer();
    if (gen !== this._loadGen) return false;

    const moc = Core.Moc.fromArrayBuffer(mocBuf);
    if (!moc) throw new Error('Live2DCubismCore failed to parse .moc3');
    const model = Core.Model.fromMoc(moc);
    if (!model) {
      moc.release();
      throw new Error('Live2DCubismCore failed to instantiate model');
    }

    // Load textures into WebGL2 with premultiplied alpha
    const gl = this.gl;
    const loadedTextures = [];
    for (const texRel of refs.Textures) {
      const img = await this._loadImage(resolveRel(texRel));
      if (gen !== this._loadGen) {
        model.release();
        moc.release();
        for (const t of loadedTextures) gl.deleteTexture(t);
        return false;
      }
      const tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
      gl.generateMipmap(gl.TEXTURE_2D);
      loadedTextures.push(tex);
    }

    this.moc = moc;
    this.coreModel = model;
    this.textures = loadedTextures;

    // Index all Cubism parameter IDs
    const ids = model.parameters.ids;
    for (let i = 0; i < ids.length; i++) {
      this.paramIndex.set(ids[i], i);
    }

    // Parse Groups (EyeBlink / LipSync)
    if (Array.isArray(model3.Groups)) {
      for (const g of model3.Groups) {
        if (g?.Name === 'EyeBlink' && Array.isArray(g.Ids) && g.Ids.length) {
          this.eyeBlinkIds = g.Ids;
        } else if (g?.Name === 'LipSync' && Array.isArray(g.Ids) && g.Ids.length) {
          this.lipSyncIds = g.Ids;
        }
      }
    }

    // Create GPU buffers per drawable
    const drawCount = model.drawables.count;
    for (let d = 0; d < drawCount; d++) {
      const posBuf = gl.createBuffer();
      const uvBuf = gl.createBuffer();
      const idxBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, uvBuf);
      gl.bufferData(gl.ARRAY_BUFFER, model.drawables.vertexUvs[d], gl.STATIC_DRAW);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, idxBuf);
      gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, model.drawables.indices[d], gl.STATIC_DRAW);
      this.drawBuffers.push({ posBuf, uvBuf, idxBuf });
    }

    // Optional physics, expressions, and motions (best-effort async)
    if (refs.Physics) {
      fetch(resolveRel(refs.Physics))
        .then((r) => (r.ok ? r.json() : null))
        .then((j) => {
          if (j && gen === this._loadGen) this.physicsRig = createPhysics3Rig(j);
        })
        .catch(() => {});
    }
    if (Array.isArray(refs.Expressions)) {
      for (const entry of refs.Expressions) {
        if (!entry?.Name || !entry?.File) continue;
        fetch(resolveRel(entry.File))
          .then((r) => (r.ok ? r.json() : null))
          .then((j) => {
            if (j && gen === this._loadGen) {
              this.expressions.set(String(entry.Name).toLowerCase(), j);
            }
          })
          .catch(() => {});
      }
    }
    if (refs.Motions && typeof refs.Motions === 'object') {
      for (const [group, list] of Object.entries(refs.Motions)) {
        if (!Array.isArray(list) || list.length === 0) continue;
        const first = list[0];
        if (!first?.File) continue;
        fetch(resolveRel(first.File))
          .then((r) => (r.ok ? r.json() : null))
          .then((j) => {
            const parsed = parseMotion3(j);
            if (parsed && gen === this._loadGen) {
              this.motions.set(group.toLowerCase(), parsed);
            }
          })
          .catch(() => {});
      }
    }

    this.active = true;
    this.mode = 'cubism';
    if (this.canvas) {
      this.canvas.style.display = 'block';
    }
    return true;
  }

  _loadImage(url) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.crossOrigin = 'anonymous';
      img.onload = () => resolve(img);
      img.onerror = (err) => reject(err);
      img.src = url;
    });
  }

  triggerAction(name) {
    const key = String(name || '').toLowerCase();
    const candidates = [key, key === 'wave' ? 'tap' : '', key === 'dance' ? 'tapbody' : '', 'idle'];
    for (const c of candidates) {
      if (c && this.motions.has(c)) {
        this.activeMotion = this.motions.get(c);
        this.activeMotionTime = 0;
        return;
      }
    }
  }

  _getParam(id) {
    const idx = this.paramIndex.get(id);
    if (idx === undefined || !this.coreModel) return 0;
    return this.coreModel.parameters.values[idx];
  }

  _setParam(id, value, blend = 1.0) {
    const idx = this.paramIndex.get(id);
    if (idx === undefined || !this.coreModel) return;
    const p = this.coreModel.parameters;
    const clamped = clamp(value, p.minimumValues[idx], p.maximumValues[idx]);
    p.values[idx] = lerp(p.values[idx], clamped, clamp(blend, 0, 1));
  }

  _addParam(id, delta, weight = 1.0) {
    const idx = this.paramIndex.get(id);
    if (idx === undefined || !this.coreModel) return;
    const p = this.coreModel.parameters;
    p.values[idx] = clamp(p.values[idx] + delta * weight, p.minimumValues[idx], p.maximumValues[idx]);
  }

  _dampParam(id, target, speed, dt) {
    const cur = this._smoothParams.has(id) ? this._smoothParams.get(id) : target;
    const next = damp(cur, target, speed, dt);
    this._smoothParams.set(id, next);
    this._setParam(id, next, 1.0);
  }

  update(dt, anim, viewPad = null) {
    if (!this.active || !this.coreModel || !this.gl) return;
    const model = this.coreModel;
    const params = model.parameters;
    // Reset to defaults before compositing live state + motion + physics
    for (let i = 0; i < params.count; i++) {
      params.values[i] = params.defaultValues[i];
    }

    const t = anim.time || 0;
    const headGain = clamp(anim.headTrackGain ?? 1.0, 0.0, 2.0);
    const spineGain = clamp(anim.spineSwayGain ?? 1.0, 0.0, 2.0);
    const windGain = clamp(anim.windStrength ?? 1.0, 0.0, 2.5);
    const isSleep = anim.mode === 'sleep';

    // 1. Optional .motion3.json playback
    if (this.activeMotion) {
      this.activeMotionTime += dt;
      if (this.activeMotionTime > this.activeMotion.duration) {
        if (this.activeMotion.loop) {
          this.activeMotionTime %= this.activeMotion.duration;
        } else {
          this.activeMotion = null;
        }
      }
      if (this.activeMotion) {
        for (const c of this.activeMotion.curves) {
          this._setParam(c.id, evaluateMotionCurve(c.segments, this.activeMotionTime), 0.85);
        }
      }
    }

    // 2. Head tracking (scaled by user's headTrackGain slider)
    const lookX = isSleep ? 0 : clamp(anim.lookX || 0, -1, 1);
    const lookY = isSleep ? -0.35 : clamp(anim.lookY || 0, -1, 1);
    const patWiggle = (anim.patIntensity || 0) * Math.sin(t * 7.5) * 14;
    const musicBeat = anim.musicActive ? clamp(anim.musicBeat || 0, 0, 1) : 0;
    const musicSway = anim.musicActive ? Math.sin(t * 5.2) * (anim.musicEnergy || 0) : 0;

    let actAngleX = 0;
    let actAngleY = 0;
    let actAngleZ = 0;
    let actBodyX = 0;
    let actBodyZ = 0;
    if (anim.performName === 'heart_pose' || anim.performName === 'equip_headwear') {
      actAngleZ = Math.sin(t * 4.5) * 14;
      actAngleY = 8;
    } else if (anim.performName === 'equip_eyewear') {
      actAngleX = -12;
      actAngleY = 7;
      actBodyX = 6;
    } else if (anim.performName === 'equip_aura') {
      actAngleY = 14;
      actBodyZ = Math.sin(t * 3.6) * 6;
    } else if (anim.performName === 'spin_twirl') {
      actAngleX = Math.sin(t * 6.5) * 28;
      actBodyX = Math.sin(t * 6.5) * 10;
    } else if (anim.performName === 'cheer_victory' || anim.performName === 'starlight_encore') {
      actAngleY = 8 + Math.abs(Math.sin(t * 6.0)) * 10;
      actBodyZ = Math.sin(t * 5.0) * 8;
    }

    this._dampParam(
      'ParamAngleX',
      (lookX * 26 + musicSway * 10 + actAngleX) * headGain,
      10,
      dt
    );
    this._dampParam(
      'ParamAngleY',
      (lookY * 22 - musicBeat * 9 + actAngleY) * headGain,
      10,
      dt
    );
    this._dampParam(
      'ParamAngleZ',
      (lookX * -9 + patWiggle + musicSway * 12 + actAngleZ) * headGain,
      10,
      dt
    );

    // 3. Spine / body sway + breath (scaled by user's spineSwayGain slider)
    const walkSway = anim.mode === 'walk' ? Math.sin(t * 7.2) * 5.5 : 0;
    const peekTilt = (Number(anim.edgePeek) || 0) * -9.0;
    this._dampParam(
      'ParamBodyAngleX',
      (lookX * 8.5 + musicSway * 6.5 + actBodyX) * spineGain,
      8,
      dt
    );
    this._dampParam('ParamBodyAngleY', (lookY * 4.5 - musicBeat * 4.0) * spineGain, 8, dt);
    this._dampParam(
      'ParamBodyAngleZ',
      (walkSway + musicSway * 6.0 + peekTilt + actBodyZ) * spineGain,
      8,
      dt
    );
    this._setParam('ParamBreath', (Math.sin(t * 2.1) * 0.5 + 0.5) * clamp(spineGain, 0.25, 1.8), 1.0);

    // 4. Eyes (blink, sleep, happy smile + micro-saccade eye balls)
    const sc = this._saccade;
    sc.timer -= dt;
    if (sc.timer <= 0) {
      sc.timer = 1.4 + Math.random() * 2.2;
      sc.tx = Math.random() < 0.35 ? 0 : (Math.random() * 2 - 1) * 0.25;
      sc.ty = Math.random() < 0.35 ? 0 : (Math.random() * 2 - 1) * 0.14;
    }
    sc.x = damp(sc.x, sc.tx, 9, dt);
    sc.y = damp(sc.y, sc.ty, 9, dt);
    const eyeOpen = isSleep ? 0.0 : clamp(1.0 - (anim.blink || 0), 0.0, 1.0);
    for (const eid of this.eyeBlinkIds) {
      this._setParam(eid, eyeOpen, 1.0);
    }
    this._setParam('ParamEyeBallX', clamp(lookX * 0.85 + sc.x, -1, 1), 1.0);
    this._setParam('ParamEyeBallY', clamp(lookY * 0.75 + sc.y, -1, 1), 1.0);

    const isHappy =
      anim.expression === 'happy' ||
      anim.expression === 'pat' ||
      anim.performName === 'heart_pose' ||
      anim.performName === 'cheer_victory' ||
      anim.performName === 'starlight_encore';
    this._dampParam('ParamEyeLSmile', isHappy ? 0.85 : (anim.patIntensity || 0) * 0.75, 10, dt);
    this._dampParam('ParamEyeRSmile', isHappy ? 0.85 : (anim.patIntensity || 0) * 0.75, 10, dt);
    this._dampParam('ParamCheek', isHappy || (anim.patIntensity || 0) > 0.2 ? 0.85 : 0.0, 8, dt);

    // 5. Real-time Lip-Sync
    const lipOpen = isSleep ? 0 : clamp(anim.lipOpen || anim.mouthOpen || 0, 0, 1);
    for (const lid of this.lipSyncIds) {
      this._setParam(lid, lipOpen, 1.0);
    }
    const mouthForm =
      anim.expression === 'angry' || anim.expression === 'rage'
        ? -0.8
        : isHappy
          ? 0.9
          : 0.25;
    this._dampParam('ParamMouthForm', mouthForm, 10, dt);

    // 6. Optional .exp3.json expression matching
    const exprJson = this.expressions.get(String(anim.expression || '').toLowerCase());
    if (exprJson && Array.isArray(exprJson.Parameters)) {
      for (const ep of exprJson.Parameters) {
        if (!ep?.Id) continue;
        if (ep.Blend === 'Add') this._addParam(ep.Id, Number(ep.Value) || 0, 0.8);
        else if (ep.Blend === 'Multiply') {
          this._setParam(ep.Id, this._getParam(ep.Id) * (Number(ep.Value) || 1), 0.8);
        } else {
          this._setParam(ep.Id, Number(ep.Value) || 0, 0.8);
        }
      }
    }

    // 7. Live .physics3.json hair/skirt pendulum solver + windStrength slider
    const windX = (clamp(-(anim.vx || 0) * 0.0018, -1.2, 1.2) + Math.sin(t * 1.1) * 0.22) * windGain;
    const windY = Math.cos(t * 0.85) * 0.12 * windGain;
    if (this.physicsRig.length > 0) {
      stepPhysics3Rig(
        this.physicsRig,
        dt,
        (id) => this._getParam(id),
        (id, delta, w) => this._addParam(id, delta, w),
        { windX, windY }
      );
    } else {
      // Gentle procedural hair sway fallback when model omits physics3.json
      const sway = Math.sin(t * 1.9) * 0.35 * windGain + clamp(-(anim.vx || 0) * 0.0009, -0.8, 0.8) * windGain;
      this._addParam('ParamHairFront', sway * 0.55, 1.0);
      this._addParam('ParamHairSide', sway * 0.85, 1.0);
      this._addParam('ParamHairBack', sway * 0.75, 1.0);
    }

    model.update();
    this._render(anim, viewPad);
  }

  _render(anim, viewPad) {
    const gl = this.gl;
    const model = this.coreModel;
    if (!gl || !model) return;

    gl.clearColor(0, 0, 0, 0);
    gl.clearStencil(0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.STENCIL_BUFFER_BIT);
    gl.useProgram(this.program);

    const cw = Math.max(1, this.canvas.width);
    const ch = Math.max(1, this.canvas.height);
    const padL = Math.max(0, Number(viewPad?.left) || 0);
    const padR = Math.max(0, Number(viewPad?.right) || 0);
    const padT = Math.max(0, Number(viewPad?.top) || 0);
    const padB = Math.max(0, Number(viewPad?.bottom) || 0);
    const logicalRatioW = 1.0 / (1.0 + padL + padR);
    const logicalRatioH = 1.0 / (1.0 + padT + padB);

    const canvasInfo = model.canvasinfo || { CanvasWidth: 2, CanvasHeight: 2, PixelsPerUnit: 1 };
    const modelW = Math.max(0.1, canvasInfo.CanvasWidth / Math.max(1e-4, canvasInfo.PixelsPerUnit));
    const modelH = Math.max(0.1, canvasInfo.CanvasHeight / Math.max(1e-4, canvasInfo.PixelsPerUnit));
    const aspect = cw / ch;
    const fitH = (1.72 * logicalRatioH) / modelH;
    const fitW = (1.72 * logicalRatioW * aspect) / modelW;
    const fit = Math.min(fitH, fitW);
    const sx = (fit / aspect) * (anim.scaleX || 1);
    const sy = fit * (anim.scaleY || 1);

    const centerOffX = (padL - padR) * logicalRatioW;
    const centerOffY = (padB - padT) * logicalRatioH + (anim.rootY || 0) * 0.35;
    const tilt = anim.bodyTiltZ || 0;

    gl.uniform2f(this.loc.uScale, sx, sy);
    gl.uniform2f(this.loc.uOffset, centerOffX, centerOffY);
    gl.uniform1f(this.loc.uCos, Math.cos(tilt));
    gl.uniform1f(this.loc.uSin, Math.sin(tilt));
    gl.uniform3f(this.loc.uTint, this.tint[0], this.tint[1], this.tint[2]);
    gl.uniform1i(this.loc.uTex, 0);

    // Sort drawables by renderOrder
    const draw = model.drawables;
    const order = [];
    for (let i = 0; i < draw.count; i++) order.push(i);
    order.sort((a, b) => draw.renderOrders[a] - draw.renderOrders[b]);

    gl.enable(gl.BLEND);
    gl.disable(gl.DEPTH_TEST);
    gl.enableVertexAttribArray(this.loc.aPos);
    gl.enableVertexAttribArray(this.loc.aUv);

    const drawOne = (idx, maskOnly) => {
      const db = this.drawBuffers[idx];
      const texIdx = draw.textureIndices[idx];
      if (!db || texIdx < 0 || texIdx >= this.textures.length) return;
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, this.textures[texIdx]);
      gl.bindBuffer(gl.ARRAY_BUFFER, db.posBuf);
      gl.bufferData(gl.ARRAY_BUFFER, draw.vertexPositions[idx], gl.DYNAMIC_DRAW);
      gl.vertexAttribPointer(this.loc.aPos, 2, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, db.uvBuf);
      gl.vertexAttribPointer(this.loc.aUv, 2, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, db.idxBuf);
      gl.uniform1f(this.loc.uMaskOnly, maskOnly ? 1.0 : 0.0);
      gl.uniform1f(this.loc.uOpacity, maskOnly ? 1.0 : draw.opacities[idx]);
      gl.drawElements(gl.TRIANGLES, draw.indices[idx].length, gl.UNSIGNED_SHORT, 0);
    };

    for (let k = 0; k < order.length; k++) {
      const idx = order[k];
      const dyn = draw.dynamicFlags[idx];
      // Bit 0 (0x01) is IsVisible in Cubism Core
      if ((dyn & 1) === 0) continue;
      if (draw.opacities[idx] <= 0.002) continue;

      const cflags = draw.constantFlags[idx];
      const masks = draw.masks[idx];
      const hasMasks = masks && masks.length > 0;
      if (hasMasks) {
        gl.enable(gl.STENCIL_TEST);
        gl.clearStencil(0);
        gl.clear(gl.STENCIL_BUFFER_BIT);
        gl.colorMask(false, false, false, false);
        gl.stencilFunc(gl.ALWAYS, 1, 0xff);
        gl.stencilOp(gl.KEEP, gl.KEEP, gl.REPLACE);
        for (let m = 0; m < masks.length; m++) {
          drawOne(masks[m], true);
        }
        gl.colorMask(true, true, true, true);
        const inverted = (cflags & 8) !== 0; // IsInvertedMask bit
        gl.stencilFunc(inverted ? gl.EQUAL : gl.NOTEQUAL, 0, 0xff);
        gl.stencilOp(gl.KEEP, gl.KEEP, gl.KEEP);
      } else {
        gl.disable(gl.STENCIL_TEST);
      }

      // ConstantFlags: bit 0 = BlendAdditive, bit 1 = BlendMultiplicative
      if (cflags & 1) {
        gl.blendFunc(gl.ONE, gl.ONE);
      } else if (cflags & 2) {
        gl.blendFunc(gl.DST_COLOR, gl.ONE_MINUS_SRC_ALPHA);
      } else {
        gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      }

      drawOne(idx, false);
    }
    gl.disable(gl.STENCIL_TEST);
  }

  dispose() {
    this.clear();
    if (this.gl && this.program) {
      this.gl.deleteProgram(this.program);
      this.program = null;
    }
    this.gl = null;
  }
}
