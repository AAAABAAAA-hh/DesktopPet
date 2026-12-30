/**
 * 2.5D Deformable Anime Silhouette Mesh
 *
 * Renders high-resolution 2D anime artwork or local AI recreations as a
 * soft-body articulated 2.5D mesh with silhouette-derived head/arm/torso/leg
 * pivots and proper GPU resource disposal.
 */

import {
  BufferAttribute,
  CanvasTexture,
  Color,
  DoubleSide,
  Group,
  LinearFilter,
  LinearMipmapLinearFilter,
  MathUtils,
  Mesh,
  MeshBasicMaterial,
  PlaneGeometry,
  SRGBColorSpace,
  Vector3,
} from 'three';
import { clamp, damp, smoothstep } from './pose_engine.js';

function normalizeFaceRig(rig) {
  if (!rig || typeof rig !== 'object') return null;
  const le = rig.leftEye;
  const re = rig.rightEye;
  const lc = rig.leftCheek;
  const rc = rig.rightCheek;
  if (!le || !re || !lc || !rc) return null;
  const validPt = (p) =>
    Number.isFinite(p.x) && Number.isFinite(p.y) && Number.isFinite(p.rx) && Number.isFinite(p.ry);
  if (!validPt(le) || !validPt(re) || !validPt(lc) || !validPt(rc)) return null;
  const skin = Array.isArray(rig.skinColor) && rig.skinColor.length >= 3
    ? rig.skinColor.slice(0, 3).map((v) => clamp(Math.round(Number(v) || 0), 0, 255))
    : [250, 226, 212];
  const lash = Array.isArray(rig.lashColor) && rig.lashColor.length >= 3
    ? rig.lashColor.slice(0, 3).map((v) => clamp(Math.round(Number(v) || 0), 0, 255))
    : [54, 42, 50];
  const lip = Array.isArray(rig.lipColor) && rig.lipColor.length >= 3
    ? rig.lipColor.slice(0, 3).map((v) => clamp(Math.round(Number(v) || 0), 0, 255))
    : [214, 118, 128];
  // Derive graceful fallback mouth landmark for v1 cached face rigs
  const eyeMidX = (le.x + re.x) * 0.5;
  const eyeSep = Math.max(0.02, Math.abs(re.x - le.x));
  const cheekY = (lc.y + rc.y) * 0.5;
  const rawMouth = rig.mouth;
  const mouth = rawMouth && validPt(rawMouth)
    ? { x: rawMouth.x, y: rawMouth.y, rx: rawMouth.rx, ry: rawMouth.ry }
    : {
        x: eyeMidX,
        y: clamp(cheekY + Math.max(lc.ry, rc.ry) * 0.65, 0.05, 0.95),
        rx: clamp(eyeSep * 0.24, 0.010, 0.055),
        ry: clamp(eyeSep * 0.15, 0.006, 0.036),
      };
  return {
    confidence: Number.isFinite(rig.confidence) ? Number(rig.confidence) : 0.7,
    leftEye: { x: le.x, y: le.y, rx: le.rx, ry: le.ry },
    rightEye: { x: re.x, y: re.y, rx: re.rx, ry: re.ry },
    leftCheek: { x: lc.x, y: lc.y, rx: lc.rx, ry: lc.ry },
    rightCheek: { x: rc.x, y: rc.y, rx: rc.rx, ry: rc.ry },
    mouth,
    skinColor: skin,
    lashColor: lash,
    lipColor: lip,
  };
}

export class Anime25DMesh {
  constructor(texture, faceRig = null) {
    this.root = new Group();
    this.texture = texture;
    this.faceRig = normalizeFaceRig(faceRig);
    const img = texture.image;
    const aspect = img && img.height ? img.width / img.height : 0.67;

    // First probe opaque silhouette bounds so we normalize the *visible* character
    // height to 1.52 world units (1:1 parity with VRM models) and pin feet to y = 0.
    const probeRig = this._analyzeSilhouette(img, 1.50 * aspect, 1.50);
    const visH = Math.max(0.35, probeRig.charV * 1.50);
    const normScale = clamp(1.52 / visH, 0.90, 1.38);
    const height = 1.50 * normScale;
    const width = height * aspect;

    this.geo = new PlaneGeometry(width, height, 36, 52);
    this.basePos = new Float32Array(this.geo.attributes.position.array);
    this.halfH = height / 2;
    this.halfW = width / 2;
    this.width = width;
    this.height = height;

    texture.colorSpace = SRGBColorSpace;
    texture.anisotropy = 8;
    texture.minFilter = LinearMipmapLinearFilter;
    texture.magFilter = LinearFilter;
    texture.generateMipmaps = true;
    texture.needsUpdate = true;

    this.mat = new MeshBasicMaterial({
      map: texture,
      color: new Color(0xffffff),
      vertexColors: true,
      transparent: true,
      alphaTest: 0.02,
      side: DoubleSide,
    });
    this.mesh = new Mesh(this.geo, this.mat);
    this.rig = this._analyzeSilhouette(img, width, height);
    this.mesh.position.set(
      -this.rig.centerX,
      height * (0.5 - this.rig.vMin),
      0
    );
    this.root.add(this.mesh);
    this._precomputeWeights();
    this._initSculpturalVertexLighting();
    this._foodAnchorScratch = new Vector3();
    this._bookAnchorScratch = new Vector3();

    // Shared-geometry dynamic facial overlay (blinking eyelids + blush deform 1:1 with the mesh)
    this.faceCanvas = null;
    this.faceCtx = null;
    this.faceTex = null;
    this.faceMat = null;
    this.faceMesh = null;
    this.blushAlpha = 0;
    this.happyEyesAlpha = 0;
    this.angryBrowAlpha = 0;
    this.sparkleEyeAlpha = 0;
    this.dizzyAlpha = 0;
    this.mouthOpenVal = 0;
    this.mouthWidthVal = 1.0;
    this._lastDrawnBlink = -1;
    this._lastDrawnBlush = -1;
    this._lastDrawnHappy = -1;
    this._lastDrawnAngry = -1;
    this._lastDrawnSparkle = -1;
    this._lastDrawnDizzy = -1;
    this._lastDrawnMouth = -1;
    this._lastDrawnMouthW = -1;
    this._initFaceOverlay();

    this.dragWeight = 0;
    this.torsoLag = 0;
    this.torsoVel = 0;
    this.legLag = 0;
    this.legVel = 0;
    this.vyStretch = 0;

    this.pose = {
      lArmRot: 0,
      rArmRot: 0,
      lArmZ: 0,
      rArmZ: 0,
      lArmIn: 0,
      rArmIn: 0,
      headRot: 0,
      headNodY: 0,
      headFwdZ: 0,
      torsoRot: 0,
      torsoBow: 0,
      torsoStretch: 0,
      hipShiftX: 0,
      hipShiftY: 0,
      sitBlend: 0,
      legSwingL: 0,
      legSwingR: 0,
      legLiftL: 0,
      legLiftR: 0,
      rootYaw: 0,
      rootPitch: 0,
    };
  }

  _initSculpturalVertexLighting() {
    // Gentle sculptural depth shading baked into vertex colors:
    // softly lifts upper-front anime lighting & gives subtle 2.5D volume without distorting art hues
    const count = this.geo.attributes.position.count;
    const colors = new Float32Array(count * 3);
    const w = this.w;
    if (!w) return;
    for (let i = 0; i < count; i++) {
      const cx = w.cx[i];
      const cy = w.cy[i];
      const radial = Math.max(0, 1 - (cx * cx * 0.42 + (cy - 0.62) * (cy - 0.62) * 1.15));
      const topWarm = smoothstep(0.18, 0.92, cy) * 0.032;
      const sideShade = Math.abs(cx) * 0.038;
      const rimLift = smoothstep(0.55, 0.96, Math.abs(cx)) * smoothstep(0.25, 0.85, cy) * 0.028;
      const lum = clamp(0.965 + radial * 0.045 + topWarm - sideShade + rimLift, 0.91, 1.03);
      colors[i * 3] = Math.min(1.04, lum * (1.0 + topWarm * 0.25));
      colors[i * 3 + 1] = Math.min(1.03, lum);
      colors[i * 3 + 2] = Math.min(1.04, lum * (1.0 + rimLift * 0.6));
    }
    this.geo.setAttribute('color', new BufferAttribute(colors, 3));
  }

  _initFaceOverlay() {
    if (!this.faceRig || typeof document === 'undefined') return;
    const cw = 360;
    const ch = 540;
    const canvas = document.createElement('canvas');
    canvas.width = cw;
    canvas.height = ch;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const tex = new CanvasTexture(canvas);
    tex.colorSpace = SRGBColorSpace;
    const mat = new MeshBasicMaterial({
      map: tex,
      transparent: true,
      depthWrite: false,
      polygonOffset: true,
      polygonOffsetFactor: -1,
      polygonOffsetUnits: -1,
      side: DoubleSide,
    });
    const overlay = new Mesh(this.geo, mat);
    overlay.position.copy(this.mesh.position);
    overlay.position.z += 0.004;
    overlay.renderOrder = 2;
    this.root.add(overlay);
    this.faceCanvas = canvas;
    this.faceCtx = ctx;
    this.faceTex = tex;
    this.faceMat = mat;
    this.faceMesh = overlay;
  }

  setFaceRig(faceRig) {
    this.faceRig = normalizeFaceRig(faceRig);
    if (this.faceRig && !this.faceMesh) {
      this._initFaceOverlay();
    }
    this._lastDrawnBlink = -1;
    this._lastDrawnBlush = -1;
    this._lastDrawnHappy = -1;
    this._lastDrawnMouth = -1;
    this._lastDrawnMouthW = -1;
    if (!this.faceRig && this.faceMesh) {
      this.faceMesh.visible = false;
    }
  }

  setAmbientTint(color) {
    if (this.mat && color) {
      this.mat.color.copy(color);
    }
    if (this.faceMat && color) {
      this.faceMat.color.copy(color);
    }
  }

  _updateFaceOverlay(dt, anim) {
    if (!this.faceRig) return;
    const mode = anim.mode || 'idle';
    const expr = anim.expression || 'normal';
    const pat = anim.patIntensity || 0;
    const zPulse = anim.interactionPulse || 0;
    const zName = anim.interactionZone || '';

    // Target blush intensity from patting, shyness, cheek poke, belly tickle, happy mood
    let targetBlush = 0.0;
    if (anim.performName === 'shy' || (zName === 'cheek' && zPulse > 0.05)) {
      targetBlush = Math.max(targetBlush, 0.78 * (anim.performName === 'shy' ? 1.0 : zPulse));
    }
    if (pat > 0.05 || (zName === 'head_top' && zPulse > 0.05)) {
      targetBlush = Math.max(targetBlush, 0.68 * Math.max(pat, zPulse));
    }
    if (zName === 'belly' && zPulse > 0.05) {
      targetBlush = Math.max(targetBlush, 0.62 * zPulse);
    }
    if (expr === 'happy' || expr === 'pat' || mode === 'eat') {
      targetBlush = Math.max(targetBlush, 0.44);
    } else if (expr === 'angry' || mode === 'rage') {
      targetBlush = Math.max(targetBlush, 0.34);
    }
    this.blushAlpha = damp(this.blushAlpha, clamp(targetBlush, 0, 0.85), 8.5, dt);

    const wantHappyEyes =
      mode !== 'sleep' &&
      (pat > 0.32 || (zName === 'head_top' && zPulse > 0.32) || (zName === 'belly' && zPulse > 0.45));
    this.happyEyesAlpha = damp(this.happyEyesAlpha, wantHappyEyes ? 1.0 : 0.0, 14.0, dt);

    const wantAngry = mode !== 'sleep' && (expr === 'angry' || expr === 'rage' || mode === 'rage');
    this.angryBrowAlpha = damp(this.angryBrowAlpha, wantAngry ? 1.0 : 0.0, 12.0, dt);

    const wantSparkle =
      mode !== 'sleep' &&
      !wantAngry &&
      (expr === 'happy' || anim.musicActive || anim.performName === 'dance' || anim.performName === 'jump');
    this.sparkleEyeAlpha = damp(this.sparkleEyeAlpha, wantSparkle ? 0.88 : 0.0, 9.5, dt);

    const wantDizzy = mode !== 'sleep' && zName === 'dizzy' && zPulse > 0.05 ? zPulse : 0.0;
    this.dizzyAlpha = damp(this.dizzyAlpha, wantDizzy, 12.0, dt);

    const blinkVal = mode === 'sleep' ? 1.0 : clamp(Math.max(anim.blink || 0, this.happyEyesAlpha), 0, 1);

    // 2.5D lip-sync mouth openness (real audio energy / speaking rhythm / eating chew)
    const targetMouthOpen =
      mode === 'sleep'
        ? 0.0
        : clamp(Math.max(anim.mouthOpen || 0, anim.lipOpen || 0, this.dizzyAlpha * 0.45), 0, 1.0);
    const targetMouthW = clamp(this.dizzyAlpha > 0.2 ? 0.78 : (anim.lipWidth || 1.0), 0.72, 1.28);
    this.mouthOpenVal = damp(this.mouthOpenVal, targetMouthOpen, 22.0, dt);
    this.mouthWidthVal = damp(this.mouthWidthVal, targetMouthW, 18.0, dt);

    if (!this.faceCtx || !this.faceCanvas || !this.faceTex) return;
    if (
      Math.abs(blinkVal - this._lastDrawnBlink) < 0.015 &&
      Math.abs(this.blushAlpha - this._lastDrawnBlush) < 0.015 &&
      Math.abs(this.happyEyesAlpha - this._lastDrawnHappy) < 0.02 &&
      Math.abs(this.angryBrowAlpha - this._lastDrawnAngry) < 0.02 &&
      Math.abs(this.sparkleEyeAlpha - this._lastDrawnSparkle) < 0.02 &&
      Math.abs(this.dizzyAlpha - this._lastDrawnDizzy) < 0.02 &&
      Math.abs(this.mouthOpenVal - this._lastDrawnMouth) < 0.018 &&
      Math.abs(this.mouthWidthVal - this._lastDrawnMouthW) < 0.03
    ) {
      return;
    }
    this._lastDrawnBlink = blinkVal;
    this._lastDrawnBlush = this.blushAlpha;
    this._lastDrawnHappy = this.happyEyesAlpha;
    this._lastDrawnAngry = this.angryBrowAlpha;
    this._lastDrawnSparkle = this.sparkleEyeAlpha;
    this._lastDrawnDizzy = this.dizzyAlpha;
    this._lastDrawnMouth = this.mouthOpenVal;
    this._lastDrawnMouthW = this.mouthWidthVal;

    const ctx = this.faceCtx;
    const W = this.faceCanvas.width;
    const H = this.faceCanvas.height;
    ctx.clearRect(0, 0, W, H);
    if (
      blinkVal < 0.015 &&
      this.blushAlpha < 0.015 &&
      this.angryBrowAlpha < 0.02 &&
      this.sparkleEyeAlpha < 0.02 &&
      this.dizzyAlpha < 0.02 &&
      this.mouthOpenVal < 0.03
    ) {
      this.faceMesh.visible = false;
      this.faceTex.needsUpdate = true;
      return;
    }
    this.faceMesh.visible = true;

    const rig = this.faceRig;

    // 1. Soft feathered anime cheek blush + subtle diagonal hatch lines
    if (this.blushAlpha > 0.015) {
      for (const cheek of [rig.leftCheek, rig.rightCheek]) {
        const cx = cheek.x * W;
        const cy = cheek.y * H;
        const rx = Math.max(4, cheek.rx * W * 1.25);
        const ry = Math.max(3, cheek.ry * H * 1.35);
        ctx.save();
        ctx.translate(cx, cy);
        ctx.scale(1, ry / rx);
        const grad = ctx.createRadialGradient(0, 0, rx * 0.12, 0, 0, rx);
        grad.addColorStop(0.0, `rgba(255, 112, 142, ${(this.blushAlpha * 0.56).toFixed(3)})`);
        grad.addColorStop(0.55, `rgba(255, 132, 158, ${(this.blushAlpha * 0.28).toFixed(3)})`);
        grad.addColorStop(1.0, 'rgba(255, 132, 158, 0)');
        ctx.fillStyle = grad;
        ctx.beginPath();
        ctx.arc(0, 0, rx, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();

        if (this.blushAlpha > 0.28) {
          ctx.save();
          ctx.strokeStyle = `rgba(232, 84, 118, ${((this.blushAlpha - 0.25) * 0.42).toFixed(3)})`;
          ctx.lineWidth = 1.25;
          ctx.lineCap = 'round';
          for (let s = -1; s <= 1; s++) {
            const ox = cx + s * rx * 0.28;
            ctx.beginPath();
            ctx.moveTo(ox + 1.5, cy - ry * 0.34);
            ctx.lineTo(ox - 1.5, cy + ry * 0.34);
            ctx.stroke();
          }
          ctx.restore();
        }
      }
    }

    // 2. Silky skin-matched eyelid curtain + curved eyelash arc (when eye confidence is solid)
    if (blinkVal > 0.02 && rig.confidence >= 0.45) {
      const [sr, sg, sb] = rig.skinColor;
      const [lr, lg, lb] = rig.lashColor;
      const happyCurve = this.happyEyesAlpha;

      for (const eye of [rig.leftEye, rig.rightEye]) {
        const ex = eye.x * W;
        const ey = eye.y * H;
        const rx = Math.max(4.5, eye.rx * W * 1.18);
        const ry = Math.max(3.5, eye.ry * H * 1.28);

        // Soft feathered skin eyelid sweeping smoothly top-to-bottom
        const lidBottom = ey - ry + (ry * 2.15) * blinkVal;
        ctx.save();
        ctx.beginPath();
        ctx.ellipse(ex, ey, rx * 1.12, ry * 1.18, 0, 0, Math.PI * 2);
        ctx.clip();

        const lidGrad = ctx.createLinearGradient(ex, ey - ry * 1.25, ex, lidBottom + 3.0);
        lidGrad.addColorStop(0.0, `rgba(${sr},${sg},${sb},${(0.95 * blinkVal).toFixed(3)})`);
        lidGrad.addColorStop(0.82, `rgba(${sr},${sg},${sb},${(0.96 * blinkVal).toFixed(3)})`);
        lidGrad.addColorStop(1.0, `rgba(${sr},${sg},${sb},0)`);
        ctx.fillStyle = lidGrad;
        ctx.fillRect(ex - rx * 1.25, ey - ry * 1.30, rx * 2.5, (lidBottom - (ey - ry * 1.30)) + 3.5);
        ctx.restore();

        // Delicate curved anime eyelash arc along the closing lid edge
        if (blinkVal > 0.22) {
          const lashAlpha = smoothstep(0.22, 0.72, blinkVal) * 0.92;
          const lashY = MathUtils.lerp(ey - ry * 0.65, ey + ry * 0.18, blinkVal);
          const archOffset = happyCurve > 0.35
            ? -ry * (0.65 * happyCurve) // Cheerful ^ ^ smiling eye arc
            : ry * 0.32 * blinkVal;     // Serene soft closed eyelid arc
          ctx.save();
          ctx.strokeStyle = `rgba(${lr},${lg},${lb},${lashAlpha.toFixed(3)})`;
          ctx.lineWidth = Math.max(1.5, rx * 0.13);
          ctx.lineCap = 'round';
          ctx.beginPath();
          ctx.moveTo(ex - rx * 0.88, lashY - archOffset * 0.25);
          ctx.quadraticCurveTo(ex, lashY + archOffset, ex + rx * 0.88, lashY - archOffset * 0.25);
          ctx.stroke();
          ctx.restore();
        }
      }
    }

    // 3. Soft anime lip-sync mouth micro-animation (speaking, TTS audio, eating)
    if (this.mouthOpenVal > 0.03 && rig.mouth && rig.confidence >= 0.42) {
      const m = rig.mouth;
      const mx = m.x * W;
      const my = m.y * H;
      const open = this.mouthOpenVal;
      const mRx = Math.max(3.2, m.rx * W * (0.72 + 0.34 * open) * this.mouthWidthVal);
      const mRy = Math.max(1.8, m.ry * H * (0.28 + 1.05 * open));
      const [sr, sg, sb] = rig.skinColor;
      const [lr, lg, lb] = rig.lipColor;
      const [dr, dg, db] = rig.lashColor;
      const alpha = smoothstep(0.03, 0.22, open) * 0.94;

      // Subtle feathered skin cushion so static painted lip line blends cleanly
      ctx.save();
      const padR = Math.max(mRx, mRy) * 1.48;
      const skinGrad = ctx.createRadialGradient(mx, my, padR * 0.22, mx, my, padR);
      skinGrad.addColorStop(0.0, `rgba(${sr},${sg},${sb},${(alpha * 0.88).toFixed(3)})`);
      skinGrad.addColorStop(0.62, `rgba(${sr},${sg},${sb},${(alpha * 0.56).toFixed(3)})`);
      skinGrad.addColorStop(1.0, `rgba(${sr},${sg},${sb},0)`);
      ctx.fillStyle = skinGrad;
      ctx.beginPath();
      ctx.ellipse(mx, my, mRx * 1.42, mRy * 1.42 + 2.2, 0, 0, Math.PI * 2);
      ctx.fill();

      // Inner warm anime mouth cavity
      const cavGrad = ctx.createLinearGradient(mx, my - mRy, mx, my + mRy);
      cavGrad.addColorStop(0.0, `rgba(${Math.round(dr * 0.65 + 78)},${Math.round(dg * 0.45 + 24)},${Math.round(db * 0.45 + 36)},${alpha.toFixed(3)})`);
      cavGrad.addColorStop(0.68, `rgba(${Math.min(255, Math.round(lr * 0.85))},${Math.round(lg * 0.55)},${Math.round(lb * 0.62)},${alpha.toFixed(3)})`);
      cavGrad.addColorStop(1.0, `rgba(${Math.min(255, lr + 24)},${Math.min(255, lg + 34)},${Math.min(255, lb + 34)},${alpha.toFixed(3)})`);
      ctx.fillStyle = cavGrad;
      ctx.beginPath();
      ctx.ellipse(mx, my + mRy * 0.12, mRx, mRy, 0, 0, Math.PI * 2);
      ctx.fill();

      // Delicate upper lip arc
      ctx.strokeStyle = `rgba(${dr},${dg},${db},${(alpha * 0.82).toFixed(3)})`;
      ctx.lineWidth = Math.max(1.1, mRx * 0.14);
      ctx.lineCap = 'round';
      ctx.beginPath();
      ctx.moveTo(mx - mRx * 0.92, my - mRy * 0.08);
      ctx.quadraticCurveTo(mx, my - mRy * 0.86, mx + mRx * 0.92, my - mRy * 0.08);
      ctx.stroke();
      ctx.restore();
    }

    // 4. Anime comic emotion accents (furrowed angry brows, happy eye sparkles, dizzy swirls)
    if (rig.confidence >= 0.45) {
      const [lr, lg, lb] = rig.lashColor;
      if (this.angryBrowAlpha > 0.03) {
        const a = this.angryBrowAlpha * 0.90;
        const eyes = [
          [rig.leftEye, 1],
          [rig.rightEye, -1],
        ];
        for (const [eye, slopeDir] of eyes) {
          const ex = eye.x * W;
          const ey = eye.y * H - Math.max(5.5, eye.ry * H * 1.45);
          const rx = Math.max(4.5, eye.rx * W * 0.95);
          ctx.save();
          ctx.strokeStyle = `rgba(${lr},${lg},${lb},${a.toFixed(3)})`;
          ctx.lineWidth = Math.max(1.8, rx * 0.16);
          ctx.lineCap = 'round';
          ctx.beginPath();
          ctx.moveTo(ex - rx * 0.85, ey - slopeDir * 3.2);
          ctx.lineTo(ex + rx * 0.85, ey + slopeDir * 3.2);
          ctx.stroke();
          ctx.restore();
        }
      }
      if (this.sparkleEyeAlpha > 0.04 && blinkVal < 0.45) {
        const sa = this.sparkleEyeAlpha * (1.0 - blinkVal * 1.8);
        for (const eye of [rig.leftEye, rig.rightEye]) {
          const sx = eye.x * W + Math.max(4, eye.rx * W * 0.72);
          const sy = eye.y * H - Math.max(2.5, eye.ry * H * 0.55);
          const r = Math.max(2.4, eye.rx * W * 0.28);
          ctx.save();
          ctx.fillStyle = `rgba(255,252,224,${clamp(sa, 0, 0.95).toFixed(3)})`;
          ctx.beginPath();
          ctx.moveTo(sx, sy - r);
          ctx.quadraticCurveTo(sx + r * 0.2, sy - r * 0.2, sx + r, sy);
          ctx.quadraticCurveTo(sx + r * 0.2, sy + r * 0.2, sx, sy + r);
          ctx.quadraticCurveTo(sx - r * 0.2, sy + r * 0.2, sx - r, sy);
          ctx.quadraticCurveTo(sx - r * 0.2, sy - r * 0.2, sx, sy - r);
          ctx.fill();
          ctx.restore();
        }
      }
      if (this.dizzyAlpha > 0.05) {
        const da = this.dizzyAlpha * 0.88;
        const rot = (anim.time || 0) * 7.5;
        for (const eye of [rig.leftEye, rig.rightEye]) {
          const ex = eye.x * W;
          const ey = eye.y * H;
          const maxR = Math.max(4.5, Math.min(eye.rx * W, eye.ry * H) * 0.88);
          ctx.save();
          ctx.translate(ex, ey);
          ctx.rotate(rot);
          ctx.strokeStyle = `rgba(${lr},${lg},${lb},${da.toFixed(3)})`;
          ctx.lineWidth = 1.4;
          ctx.beginPath();
          for (let step = 0; step <= 26; step++) {
            const ang = (step / 26) * Math.PI * 3.5;
            const rad = (step / 26) * maxR;
            const px = Math.cos(ang) * rad;
            const py = Math.sin(ang) * rad;
            if (step === 0) ctx.moveTo(px, py);
            else ctx.lineTo(px, py);
          }
          ctx.stroke();
          ctx.restore();
        }
      }
    }

    this.faceTex.needsUpdate = true;
  }

  dispose() {
    if (this.geo) {
      this.geo.dispose();
      this.geo = null;
    }
    if (this.texture) {
      this.texture.dispose();
      this.texture = null;
    }
    if (this.mat) {
      this.mat.dispose();
      this.mat = null;
    }
    if (this.faceTex) {
      this.faceTex.dispose();
      this.faceTex = null;
    }
    if (this.faceMat) {
      this.faceMat.dispose();
      this.faceMat = null;
    }
    this.faceMesh = null;
    this.faceCanvas = null;
    this.faceCtx = null;
  }

  _analyzeSilhouette(img, meshW, meshH) {
    let uMin = 0.20, uMax = 0.80, vMin = 0.02, vMax = 0.96;
    const imgW = img?.naturalWidth || img?.width || 720;
    const imgH = img?.naturalHeight || img?.height || 1080;
    const cw = 96;
    const ch = 144;
    let alphaGrid = null;
    try {
      const canvas = document.createElement('canvas');
      canvas.width = cw;
      canvas.height = ch;
      const ctx = canvas.getContext('2d', { willReadFrequently: true });
      if (ctx && img) {
        ctx.clearRect(0, 0, cw, ch);
        ctx.drawImage(img, 0, 0, cw, ch);
        const data = ctx.getImageData(0, 0, cw, ch).data;
        alphaGrid = new Uint8Array(cw * ch);
        let minX = cw, maxX = 0, minY = ch, maxY = 0;
        let found = false;
        for (let y = 0; y < ch; y++) {
          for (let x = 0; x < cw; x++) {
            const a = data[(y * cw + x) * 4 + 3];
            alphaGrid[y * cw + x] = a;
            if (a > 36) {
              found = true;
              if (x < minX) minX = x;
              if (x > maxX) maxX = x;
              if (y < minY) minY = y;
              if (y > maxY) maxY = y;
            }
          }
        }
        if (found && maxX > minX + 4 && maxY > minY + 6) {
          uMin = minX / cw;
          uMax = (maxX + 1) / cw;
          vMax = 1.0 - minY / ch;
          vMin = 1.0 - (maxY + 1) / ch;
        }
      }
    } catch (_) {
      // Fallback to default full-body bounds if canvas readback is unavailable
      alphaGrid = null;
    }

    const charU = Math.max(0.18, uMax - uMin);
    const charV = Math.max(0.25, vMax - vMin);
    const uCenter = (uMin + uMax) * 0.5;
    const physAspect = (charV * imgH) / Math.max(1, charU * imgW);
    const tallness = clamp((physAspect - 1.35) / 1.10, 0, 1);

    const neckCy = MathUtils.lerp(0.46, 0.76, tallness);
    const shoulderCy = MathUtils.lerp(0.43, 0.73, tallness);
    const hipCy = MathUtils.lerp(0.24, 0.44, tallness);
    // Keep the arm zone strictly above thighs/lower skirt so wide skirts and
    // legs never inherit shoulder rotation weights and balloon sideways.
    const armBottomCy = Math.max(hipCy + 0.04, MathUtils.lerp(0.32, 0.48, tallness));

    // Segment detached arm/sleeve pixels from the central torso/skirt core
    // using per-row alpha connectivity on the 96x144 silhouette grid.
    let detachedArmL = null;
    let detachedArmR = null;
    if (alphaGrid) {
      detachedArmL = new Float32Array(cw * ch);
      detachedArmR = new Float32Array(cw * ch);
      const centerCol = clamp(Math.round(uCenter * cw), 0, cw - 1);
      for (let y = 0; y < ch; y++) {
        const v = 1.0 - (y + 0.5) / ch;
        const cy = clamp((v - vMin) / charV, 0, 1);
        if (cy < armBottomCy - 0.04 || cy > shoulderCy + 0.04) continue;
        const rowOff = y * cw;
        let seed = centerCol;
        if (alphaGrid[rowOff + seed] <= 24) {
          for (let d = 1; d <= 10; d++) {
            if (seed - d >= 0 && alphaGrid[rowOff + seed - d] > 24) {
              seed = seed - d;
              break;
            }
            if (seed + d < cw && alphaGrid[rowOff + seed + d] > 24) {
              seed = seed + d;
              break;
            }
          }
        }
        if (alphaGrid[rowOff + seed] <= 24) continue;

        let coreLeft = seed;
        while (coreLeft > 0 && alphaGrid[rowOff + coreLeft - 1] > 24) coreLeft--;
        let coreRight = seed;
        while (coreRight < cw - 1 && alphaGrid[rowOff + coreRight + 1] > 24) coreRight++;

        // Only pixels strictly separated from the central torso/skirt core by a
        // transparent gap belong to detached sleeves/arms.
        for (let x = 0; x < coreLeft - 1; x++) {
          if (alphaGrid[rowOff + x] > 24) {
            detachedArmR[rowOff + x] = 1.0;
          }
        }
        for (let x = coreRight + 2; x < cw; x++) {
          if (alphaGrid[rowOff + x] > 24) {
            detachedArmL[rowOff + x] = 1.0;
          }
        }
      }
      // 1-pass 3x3 box blur for smooth deformation transitions across arm edges
      const blur = (src) => {
        const dst = new Float32Array(cw * ch);
        for (let y = 1; y < ch - 1; y++) {
          for (let x = 1; x < cw - 1; x++) {
            let sum = 0;
            for (let dy = -1; dy <= 1; dy++) {
              const rOff = (y + dy) * cw;
              sum += src[rOff + x - 1] + src[rOff + x] + src[rOff + x + 1];
            }
            dst[y * cw + x] = sum / 9;
          }
        }
        return dst;
      };
      detachedArmL = blur(detachedArmL);
      detachedArmR = blur(detachedArmR);
    }

    const uvToX = (u) => (u - 0.5) * meshW;
    const uvToY = (v) => (v - 0.5) * meshH;
    const cyToY = (cy) => uvToY(vMin + cy * charV);

    const centerX = uvToX(uCenter);
    const halfCharW = charU * meshW * 0.5;
    const shoulderY = cyToY(shoulderCy);
    const neckY = cyToY(neckCy);
    const hipY = cyToY(hipCy);
    const armBottomY = cyToY(armBottomCy);
    const headCenterY = cyToY(MathUtils.lerp(0.72, 0.86, tallness));

    return {
      uMin, uMax, vMin, vMax, uCenter, charU, charV, tallness,
      neckCy, shoulderCy, armBottomCy, hipCy,
      centerX, halfCharW,
      neckPivotX: centerX,
      neckPivotY: neckY,
      hipPivotX: centerX,
      hipPivotY: hipY,
      rShoulderX: centerX - halfCharW * 0.36,
      lShoulderX: centerX + halfCharW * 0.36,
      shoulderY,
      armBottomY,
      headCenterY,
      maskW: cw,
      maskH: ch,
      detachedArmL,
      detachedArmR,
    };
  }

  _precomputeWeights() {
    const pos = this.geo.attributes.position;
    const base = this.basePos;
    const n = pos.count;
    const r = this.rig;

    this.w = {
      cy: new Float32Array(n),
      cx: new Float32Array(n),
      rArm: new Float32Array(n),
      lArm: new Float32Array(n),
      armDist: new Float32Array(n),
      head: new Float32Array(n),
      torso: new Float32Array(n),
      rLeg: new Float32Array(n),
      lLeg: new Float32Array(n),
      legDist: new Float32Array(n),
      hair: new Float32Array(n),
    };

    const sampleMask = (mask, u, v) => {
      if (!mask) return -1;
      const gx = clamp(Math.round(u * (r.maskW - 1)), 0, r.maskW - 1);
      const gy = clamp(Math.round((1.0 - v) * (r.maskH - 1)), 0, r.maskH - 1);
      return mask[gy * r.maskW + gx];
    };

    for (let i = 0; i < n; i++) {
      const bx = base[i * 3];
      const by = base[i * 3 + 1];
      const u = bx / Math.max(0.01, this.width) + 0.5;
      const v = by / Math.max(0.01, this.height) + 0.5;
      const cy = clamp((v - r.vMin) / r.charV, 0, 1);
      const cx = (u - r.uCenter) / Math.max(0.08, r.charU * 0.5);

      this.w.cy[i] = cy;
      this.w.cx[i] = cx;

      const armVert =
        smoothstep(r.armBottomCy - 0.03, r.armBottomCy + 0.04, cy) *
        (1.0 - smoothstep(r.shoulderCy - 0.01, r.shoulderCy + 0.06, cy));
      const armDist = clamp((r.shoulderCy - cy) / Math.max(0.12, r.shoulderCy - r.armBottomCy), 0, 1);
      const torsoHalf = MathUtils.lerp(0.46, 0.50, r.tallness);
      const armFull = MathUtils.lerp(0.72, 0.78, r.tallness);
      // Upper-shoulder region (well above waist/skirt) allows subtle sleeve sway;
      // below upper-arm band, ONLY alpha-detached arm/hand pixels receive arm weights
      // so wide skirts and thighs stay 100% distortion-free.
      const upperBand = smoothstep(r.shoulderCy - 0.16, r.shoulderCy - 0.05, cy);
      const fallbackR = smoothstep(torsoHalf, armFull, -cx) * armVert * upperBand * 0.65;
      const fallbackL = smoothstep(torsoHalf, armFull, cx) * armVert * upperBand * 0.65;
      const maskR = sampleMask(r.detachedArmR, u, v);
      const maskL = sampleMask(r.detachedArmL, u, v);
      this.w.rArm[i] = maskR >= 0 ? Math.max(maskR * armVert, fallbackR) : fallbackR;
      this.w.lArm[i] = maskL >= 0 ? Math.max(maskL * armVert, fallbackL) : fallbackL;
      this.w.armDist[i] = armDist;

      this.w.head[i] = smoothstep(r.neckCy - 0.03, r.neckCy + 0.06, cy);
      this.w.torso[i] = smoothstep(r.hipCy - 0.04, r.shoulderCy, cy);

      const legVert = 1.0 - smoothstep(r.hipCy - 0.06, r.hipCy + 0.04, cy);
      const legDist = clamp((r.hipCy - cy) / Math.max(0.12, r.hipCy), 0, 1);
      this.w.rLeg[i] = legVert * smoothstep(-0.04, 0.14, -cx);
      this.w.lLeg[i] = legVert * smoothstep(-0.04, 0.14, cx);
      this.w.legDist[i] = legDist;

      this.w.hair[i] =
        smoothstep(r.armBottomCy + 0.06, r.shoulderCy + 0.16, cy) *
        smoothstep(0.32, 0.80, Math.abs(cx));
    }
  }

  getFoodAnchorWorld(out = null) {
    const r = this.rig;
    const local = out || this._foodAnchorScratch;
    local.set(
      r.centerX - r.halfCharW * 0.24,
      MathUtils.lerp(r.shoulderY, r.headCenterY, 0.42),
      0.16
    );
    this.mesh.localToWorld(local);
    return local;
  }

  getStudyBookAnchorWorld(out = null) {
    const r = this.rig;
    const local = out || this._bookAnchorScratch;
    local.set(
      r.centerX,
      MathUtils.lerp(r.hipPivotY, r.shoulderY, 0.52),
      0.24
    );
    this.mesh.localToWorld(local);
    return local;
  }

  update(dt, anim) {
    const pos = this.geo.attributes.position;
    const base = this.basePos;
    const w = this.w;
    const r = this.rig;
    const t = anim.time;
    const breath = Math.sin(t * 2.2);
    const sway = Math.sin(t * 1.85);
    const vx = anim.vx || 0;
    const vy = anim.vy || 0;
    const mode = anim.mode || 'idle';
    const isDrag = mode === 'drag' || mode === 'fall';

    this.dragWeight = damp(this.dragWeight, isDrag ? 1.0 : 0.0, 10.0, dt);

    const targetTorso = clamp(-vx * 0.00038, -0.26, 0.26);
    const tAcc = (targetTorso - this.torsoLag) * 34.0 - this.torsoVel * 6.0;
    this.torsoVel += tAcc * dt;
    this.torsoLag = clamp(this.torsoLag + this.torsoVel * dt, -0.32, 0.32);

    const targetLeg = this.torsoLag * 1.45 + (isDrag ? Math.sin(t * 4.4) * 0.045 : 0);
    const lAcc = (targetLeg - this.legLag) * 20.0 - this.legVel * 4.2;
    this.legVel += lAcc * dt;
    this.legLag = clamp(this.legLag + this.legVel * dt, -0.42, 0.42);

    const targetStretch = isDrag ? clamp(-vy * 0.00008, -0.04, 0.06) + 0.025 : 0;
    this.vyStretch = damp(this.vyStretch, targetStretch, 10.0, dt);

    let tLArmRot = Math.sin(t * 1.6) * 0.035;
    let tRArmRot = -Math.sin(t * 1.6) * 0.035;
    let tLArmZ = 0;
    let tRArmZ = 0;
    let tLArmIn = 0;
    let tRArmIn = 0;
    let tHeadRot = Math.sin(t * 1.05 + 0.6) * 0.035 + anim.lookX * 0.08;
    let tHeadNodY = anim.lookY * 0.014;
    let tHeadFwdZ = 0;
    let tTorsoRot = sway * 0.018;
    let tTorsoBow = 0;
    let tTorsoStretch = 0;
    let tHipShiftX = 0;
    let tHipShiftY = 0;
    let tSitBlend = 0;
    let tLegSwingL = 0;
    let tLegSwingR = 0;
    let tLegLiftL = 0;
    let tLegLiftR = 0;
    let tRootYaw = anim.lookX * 0.16;
    let tRootPitch = -anim.lookY * 0.10;
    let actionRootY = 0;

    if (mode === 'walk') {
      const gait = Number.isFinite(anim.walkPhase) ? anim.walkPhase : t * 6.4;
      const amp = Number.isFinite(anim.walkAmp) ? clamp(anim.walkAmp, 0, 1.25) : 1.0;
      const step = Math.sin(gait) * amp;
      const cosStep = Math.cos(gait) * amp;
      tRootYaw += anim.facingYaw * 0.42;
      tHipShiftY = Math.abs(step) * 0.018;
      tTorsoRot = cosStep * 0.035;
      tLArmRot = 0.08 * amp - step * 0.24;
      tRArmRot = 0.08 * amp + step * 0.24;
      tLArmZ = -step * 0.055;
      tRArmZ = step * 0.055;
      tLegSwingL = step * 0.16;
      tLegSwingR = -step * 0.16;
      tLegLiftL = Math.max(0, cosStep) * 0.025;
      tLegLiftR = Math.max(0, -cosStep) * 0.025;
    } else if (mode === 'drag') {
      tRootPitch = 0.06;
      tLArmRot = 0.16 + Math.sin(t * 3.6) * 0.04 - this.torsoLag * 0.18;
      tRArmRot = 0.16 - Math.sin(t * 3.6) * 0.04 + this.torsoLag * 0.18;
      tLArmIn = 0.05;
      tRArmIn = 0.05;
      tLArmZ = 0.05;
      tRArmZ = 0.05;
      tHeadRot = -this.torsoLag * 0.26 + Math.sin(t * 2.8) * 0.04;
      tHeadNodY = -0.010;
    } else if (mode === 'fall') {
      tRootPitch = 0.05;
      tLArmRot = 0.22 + Math.sin(t * 9.0) * 0.06;
      tRArmRot = 0.22 - Math.sin(t * 9.0) * 0.06;
      tLArmZ = 0.04;
      tRArmZ = 0.04;
    } else if (mode === 'sit') {
      tSitBlend = 1.0;
      if (anim.perched) {
        const kick = Math.sin(t * 2.45);
        tHipShiftY = -0.085;
        tRootYaw = 0.12 + anim.lookX * 0.12;
        tHeadRot = 0.11 + Math.sin(t * 1.1) * 0.04 + anim.lookX * 0.05;
        tHeadNodY = -0.008;
        tRArmRot = 0.48;
        tRArmIn = 0.18;
        tRArmZ = 0.10;
        tLArmIn = 0.08;
        tLArmZ = 0.04;
        tLegSwingL = kick * 0.14;
        tLegSwingR = -kick * 0.14;
        tLegLiftL = Math.max(0, kick) * 0.025;
        tLegLiftR = Math.max(0, -kick) * 0.025;
      } else {
        tHipShiftY = -0.10;
        tRootYaw = 0.16 + anim.lookX * 0.12;
        tLArmIn = 0.10;
        tRArmIn = 0.10;
        tLArmZ = 0.05;
        tRArmZ = 0.05;
        tLegSwingL = Math.sin(t * 2.2) * 0.06;
        tLegSwingR = -Math.sin(t * 2.2) * 0.06;
      }
    } else if (mode === 'study') {
      const period = 4.6;
      const cycle = ((t || 0) % period + period) % period;
      const turnLift = smoothstep(period - 1.15, period - 0.72, cycle) *
        (1.0 - smoothstep(period - 0.45, period - 0.08, cycle));
      const scan = Math.sin(t * 1.25);
      tSitBlend = anim.perched ? 0.90 : 0.0;
      tHipShiftY = anim.perched ? -0.085 : 0;
      tTorsoBow = 0.12;
      tHeadRot = scan * 0.065;
      tHeadNodY = -0.022 + Math.max(0, Math.sin(t * 0.85)) * 0.005;
      tHeadFwdZ = 0.036;
      tLArmRot = 0.42;
      tRArmRot = 0.42 + turnLift * 0.34;
      tLArmIn = 0.20;
      tRArmIn = 0.20 + turnLift * 0.10;
      tLArmZ = 0.10;
      tRArmZ = 0.11 + turnLift * 0.05;
      tRootYaw = 0.10 + anim.lookX * 0.06;
      tRootPitch = 0.05;
    } else if (mode === 'sleep') {
      tSitBlend = 0.85;
      tHipShiftY = -0.10 + Math.sin(t * 1.1) * 0.008;
      tHeadRot = 0.16;
      tHeadNodY = -0.025 + Math.sin(t * 1.1) * 0.006;
      tHeadFwdZ = 0.04;
      tTorsoBow = 0.15;
      tLArmIn = 0.12;
      tRArmIn = 0.12;
      tRootYaw = 0.14;
    } else if (mode === 'eat') {
      const kind = String(anim.foodId || '').toLowerCase();
      const prog = clamp(anim.eatProgress || 0, 0, 1);
      if (kind === 'milktea') {
        const s = Math.sin(t * 2.8);
        tRArmRot = 0.78;
        tLArmRot = 0.78;
        tRArmIn = 0.24;
        tLArmIn = 0.24;
        tRArmZ = 0.12;
        tLArmZ = 0.12;
        tHeadRot = s * 0.10;
        tHeadNodY = 0.010;
        tTorsoRot = s * 0.04;
      } else if (kind === 'noodles') {
        const lift = Math.sin(((t * 0.95) % 1.0) * Math.PI);
        tLArmRot = 0.56;
        tLArmIn = 0.22;
        tLArmZ = 0.10;
        tRArmRot = 0.84 + lift * 0.32;
        tRArmIn = 0.20;
        tRArmZ = 0.13;
        tTorsoBow = 0.12;
        tHeadNodY = -0.016 - lift * 0.010;
      } else if (kind === 'chili' || anim.foodSpicy) {
        if (prog < 0.32) {
          tRArmRot = 0.82;
          tRArmIn = 0.20;
          tRArmZ = 0.11;
          tHeadNodY = -0.012;
        } else {
          const fan = Math.sin(t * 17.5);
          tLArmRot = 0.96 + fan * 0.30;
          tRArmRot = 0.96 - fan * 0.30;
          tLArmIn = 0.18;
          tRArmIn = 0.18;
          tLArmZ = 0.12;
          tRArmZ = 0.12;
          tHeadRot = fan * 0.16;
          tHipShiftY = Math.abs(Math.sin(t * 10.5)) * 0.045;
        }
      } else {
        const nibble = Math.sin(t * 8.2);
        tRArmRot = 0.92 + nibble * 0.12;
        tRArmIn = 0.24;
        tRArmZ = 0.13;
        tLArmRot = 0.16;
        tLArmIn = 0.08;
        tHeadNodY = -0.012 + Math.sin(t * 5.2) * 0.014;
        tHeadRot = Math.sin(t * 3.0) * 0.08;
        tTorsoRot = 0.04;
      }
    } else if (mode === 'rage') {
      const stomp = Math.sin(t * 12.0);
      tHipShiftY = Math.abs(stomp) * 0.028;
      tLArmRot = 0.52 + stomp * 0.34;
      tRArmRot = 0.52 - stomp * 0.34;
      tLArmZ = 0.08;
      tRArmZ = 0.08;
      tHeadRot = Math.sin(t * 14.0) * 0.10;
      tTorsoBow = 0.14;
      tRootYaw = Math.sin(t * 14.0) * 0.10;
    }

    const landSquash = clamp(anim.landSquash || 0, 0, 0.2);
    if (landSquash > 0.005 && mode === 'idle') {
      const k = clamp(landSquash * 5.0, 0, 1);
      tHipShiftY -= k * 0.07;
      tTorsoBow += k * 0.18;
      tLArmRot += k * 0.22;
      tRArmRot += k * 0.22;
    }

    if ((anim.patIntensity || 0) > 0.05) {
      const p = anim.patIntensity;
      tHeadRot += Math.sin(t * 5.2) * 0.14 * p;
      tHeadNodY -= 0.015 * p;
      tHipShiftY += Math.abs(Math.sin(t * 5.2)) * 0.012 * p;
    }

    // Body-zone differentiated physical response (cheek poke / belly tickle / head top pat)
    const zPulse = clamp(anim.interactionPulse || 0, 0, 1);
    const zName = anim.interactionZone || '';
    if (zPulse > 0.02 && mode !== 'sleep' && mode !== 'drag') {
      const side = (anim.interactionSide || 1) >= 0 ? 1 : -1;
      if (zName === 'cheek') {
        tHeadRot += side * 0.16 * zPulse;
        tRootYaw += -side * 0.14 * zPulse;
        tTorsoRot += side * 0.04 * zPulse;
      } else if (zName === 'belly') {
        const gig = Math.sin(t * 14.0);
        tTorsoBow += 0.14 * zPulse;
        tTorsoRot += gig * 0.065 * zPulse;
        tHeadRot += gig * 0.10 * zPulse;
        tLArmIn += 0.12 * zPulse;
        tRArmIn += 0.12 * zPulse;
        tHipShiftY -= 0.018 * zPulse;
      } else if (zName === 'head_top') {
        tHeadRot += Math.sin(t * 4.8) * 0.11 * zPulse;
        tHeadNodY -= 0.012 * zPulse;
        tHipShiftY += 0.010 * zPulse;
      }
    }

    // Lively speaking micro-nod & expressive sway when chat bubble is open
    if (anim.speaking && mode === 'idle') {
      const sp = t * 5.2 + (anim.speakSeed || 0) * 0.13;
      tHeadNodY += Math.sin(sp) * 0.009;
      tHeadRot += Math.cos(sp * 0.55) * 0.045;
      tHipShiftY += Math.max(0, Math.sin(sp * 0.5)) * 0.008;
    }

    const pName = anim.performName || '';
    if (pName && anim.performDuration > 0) {
      const pt = anim.performTime || 0;
      const p = clamp(pt / anim.performDuration, 0, 1);
      const env =
        Math.sin(Math.min(1, p / 0.14) * Math.PI * 0.5) *
        Math.sin(Math.min(1, (1 - p) / 0.18) * Math.PI * 0.5);

      if (pName === 'wave') {
        const wv = Math.sin(pt * 12.0);
        tRArmRot = (1.18 + wv * 0.26) * env;
        tRArmZ = 0.11 * env;
        tLArmRot = 0.10 * env;
        tTorsoRot = 0.06 * env;
        tHipShiftX = 0.016 * env;
        tHeadRot = (-0.11 + Math.sin(pt * 4.5) * 0.06) * env;
        tHipShiftY = Math.abs(Math.sin(pt * 6.0)) * 0.012 * env;
      } else if (pName === 'dance') {
        const beat = pt * 8.5;
        const bs = Math.sin(beat);
        const bc = Math.cos(beat);
        tRootYaw = Math.sin(pt * 2.4) * 0.34 * env;
        tHipShiftX = bs * 0.042 * env;
        tHipShiftY = (Math.abs(bc) * 0.048 - 0.014) * env;
        tTorsoRot = -bs * 0.11 * env;
        tHeadRot = bs * 0.14 * env;
        tLArmRot = (0.72 + bs * 0.42) * env;
        tRArmRot = (0.72 - bs * 0.42) * env;
        tLArmZ = (0.06 + Math.max(0, bs) * 0.06) * env;
        tRArmZ = (0.06 + Math.max(0, -bs) * 0.06) * env;
        tLegSwingL = bs * 0.16 * env;
        tLegSwingR = -bs * 0.16 * env;
        tLegLiftL = Math.max(0, bs) * 0.032 * env;
        tLegLiftR = Math.max(0, -bs) * 0.032 * env;
      } else if (pName === 'stretch') {
        tLArmRot = 1.32 * env;
        tRArmRot = 1.32 * env;
        tLArmZ = 0.06 * env;
        tRArmZ = 0.06 * env;
        tTorsoStretch = 0.045 * env;
        tHeadNodY = 0.018 * env;
        tRootPitch = -0.10 * env;
        tHipShiftY = 0.024 * env;
      } else if (pName === 'jump') {
        if (p < 0.22) {
          const c = p / 0.22;
          tHipShiftY = -0.09 * c;
          tTorsoBow = 0.20 * c;
          tLArmRot = 0.28 * c;
          tRArmRot = 0.28 * c;
        } else if (p < 0.78) {
          const jp = (p - 0.22) / 0.56;
          const arc = Math.sin(jp * Math.PI);
          actionRootY = arc * 0.30;
          tLArmRot = 1.18 * arc;
          tRArmRot = 1.18 * arc;
          tLArmZ = 0.08 * arc;
          tRArmZ = 0.08 * arc;
          tLegLiftL = 0.055 * arc;
          tLegLiftR = 0.045 * arc;
          tLegSwingL = 0.14 * arc;
          tLegSwingR = -0.10 * arc;
          tHeadNodY = 0.015 * arc;
        } else {
          const lp = 1 - (p - 0.78) / 0.22;
          tHipShiftY = -0.07 * lp;
          tTorsoBow = 0.14 * lp;
        }
      } else if (pName === 'shy') {
        const sw = Math.sin(pt * 3.6);
        tLArmRot = -0.18 * env;
        tRArmRot = -0.18 * env;
        tLArmIn = 0.24 * env;
        tRArmIn = 0.24 * env;
        tLArmZ = 0.09 * env;
        tRArmZ = 0.09 * env;
        tHipShiftX = sw * 0.022 * env;
        tTorsoRot = sw * 0.08 * env;
        tHeadRot = sw * 0.15 * env;
        tHeadNodY = -0.020 * env;
        tRootYaw = sw * 0.14 * env;
        tRootPitch = 0.08 * env;
      } else if (pName === 'bow') {
        tTorsoBow = 0.65 * env;
        tHeadNodY = -0.045 * env;
        tHeadFwdZ = 0.14 * env;
        tRootPitch = 0.32 * env;
        tLArmIn = 0.12 * env;
        tRArmIn = 0.12 * env;
        tLArmZ = 0.06 * env;
        tRArmZ = 0.06 * env;
      }
    }

    // System audio music-rhythm sway for 2.5D characters
    if (
      anim.musicActive &&
      (anim.musicEnergy || 0) > 0.04 &&
      (mode === 'idle' || mode === 'sit') &&
      !anim.performName
    ) {
      const g = Math.min(1.0, (anim.musicEnergy || 0) * 1.15);
      const groove = Math.sin(t * 5.6);
      const beat = clamp(anim.musicBeat || 0, 0, 1);
      tTorsoRot += groove * 0.065 * g;
      tHeadRot += Math.sin(t * 5.6 - 0.5) * 0.095 * g;
      tHeadNodY -= beat * 0.018 * g;
      tHipShiftY += (-beat * 0.022 + Math.abs(Math.cos(t * 5.6)) * 0.012) * g;
      tLArmRot += (0.12 + groove * 0.14) * g;
      tRArmRot += (0.12 - groove * 0.14) * g;
    }

    // Typing companion rhythm & screen-edge peek for 2.5D characters
    if (
      anim.typingActive &&
      (mode === 'idle' || mode === 'sit' || mode === 'study') &&
      !anim.performName &&
      !anim.edgePeek
    ) {
      const k = Math.min(1.0, Math.max((anim.typingCadence || 0) * 1.15, (anim.typingPulse || 0) * 0.85));
      const tap = Math.sin(t * 13.5);
      tHeadNodY -= (anim.typingPulse || 0) * 0.014 * k;
      tLArmRot += (0.18 + Math.max(0, tap) * 0.18) * k;
      tRArmRot += (0.18 + Math.max(0, -tap) * 0.18) * k;
      tTorsoBow += 0.04 * k;
    }
    if (anim.edgePeek && mode !== 'drag' && mode !== 'fall' && !anim.performName) {
      const s = anim.edgePeek > 0 ? 1 : -1;
      tTorsoRot += -s * 0.18;
      tHeadRot += -s * 0.20;
      tHipShiftX += -s * 0.04;
    }

    const ps = this.pose;
    ps.lArmRot = damp(ps.lArmRot, tLArmRot, 12, dt);
    ps.rArmRot = damp(ps.rArmRot, tRArmRot, 12, dt);
    ps.lArmZ = damp(ps.lArmZ, tLArmZ, 12, dt);
    ps.rArmZ = damp(ps.rArmZ, tRArmZ, 12, dt);
    ps.lArmIn = damp(ps.lArmIn, tLArmIn, 12, dt);
    ps.rArmIn = damp(ps.rArmIn, tRArmIn, 12, dt);
    ps.headRot = damp(ps.headRot, tHeadRot, 12, dt);
    ps.headNodY = damp(ps.headNodY, tHeadNodY, 12, dt);
    ps.headFwdZ = damp(ps.headFwdZ, tHeadFwdZ, 12, dt);
    ps.torsoRot = damp(ps.torsoRot, tTorsoRot, 11, dt);
    ps.torsoBow = damp(ps.torsoBow, tTorsoBow, 11, dt);
    ps.torsoStretch = damp(ps.torsoStretch, tTorsoStretch, 11, dt);
    ps.hipShiftX = damp(ps.hipShiftX, tHipShiftX, 12, dt);
    ps.hipShiftY = damp(ps.hipShiftY, tHipShiftY, 12, dt);
    ps.sitBlend = damp(ps.sitBlend, tSitBlend, 10, dt);
    ps.legSwingL = damp(ps.legSwingL, tLegSwingL, 12, dt);
    ps.legSwingR = damp(ps.legSwingR, tLegSwingR, 12, dt);
    ps.legLiftL = damp(ps.legLiftL, tLegLiftL, 12, dt);
    ps.legLiftR = damp(ps.legLiftR, tLegLiftR, 12, dt);
    ps.rootYaw = damp(ps.rootYaw, tRootYaw, 9, dt);
    ps.rootPitch = damp(ps.rootPitch, tRootPitch, 9, dt);

    const headGain = clamp(anim.headTrackGain ?? 1.0, 0.0, 2.0);
    const spineGain = clamp(anim.spineSwayGain ?? 1.0, 0.0, 2.0);
    const windGain = clamp(anim.windStrength ?? 1.0, 0.0, 2.5);
    const wind = clamp(-vx * 0.00022, -0.09, 0.09) * windGain + Math.sin(t * 1.45) * 0.009 * windGain;
    const dw = this.dragWeight;

    for (let i = 0; i < pos.count; i++) {
      const bx = base[i * 3];
      const by = base[i * 3 + 1];
      const ny = (by + this.halfH) / (this.halfH * 2);
      const cy = w.cy[i];
      const cx = w.cx[i];

      let x = bx;
      let y = by;
      let z = 0;

      const radial = Math.max(0, 1 - (cx * cx * 0.55 + (cy - 0.56) * (cy - 0.56) * 1.35));
      z += radial * 0.085;

      const rW = w.rArm[i];
      if (rW > 0.001) {
        const ang = clamp(-ps.rArmRot * rW, -0.30, 0.30);
        const c = Math.cos(ang);
        const s = Math.sin(ang);
        const rx = x - r.rShoulderX;
        const ry = y - r.shoulderY;
        x = r.rShoulderX + rx * c - ry * s;
        y = r.shoulderY + rx * s + ry * c;
        const reach = (0.35 + 0.65 * w.armDist[i]) * rW;
        x += clamp(ps.rArmIn, -0.16, 0.16) * r.halfCharW * 0.30 * reach;
        z += ps.rArmZ * reach;
      }

      const lW = w.lArm[i];
      if (lW > 0.001) {
        const ang = clamp(ps.lArmRot * lW, -0.30, 0.30);
        const c = Math.cos(ang);
        const s = Math.sin(ang);
        const rx = x - r.lShoulderX;
        const ry = y - r.shoulderY;
        x = r.lShoulderX + rx * c - ry * s;
        y = r.shoulderY + rx * s + ry * c;
        const reach = (0.35 + 0.65 * w.armDist[i]) * lW;
        x -= clamp(ps.lArmIn, -0.16, 0.16) * r.halfCharW * 0.30 * reach;
        z += ps.lArmZ * reach;
      }

      const hW = w.head[i];
      if (hW > 0.001) {
        const ang = ps.headRot * headGain * hW;
        const c = Math.cos(ang);
        const s = Math.sin(ang);
        const rx = x - r.neckPivotX;
        const ry = y - r.neckPivotY;
        x = r.neckPivotX + rx * c - ry * s;
        y = r.neckPivotY + rx * s + ry * c + ps.headNodY * headGain * hW;
        // Subtle 2.5D forward depth relief on head so parallax feels genuinely layered
        z += (0.032 + ps.headFwdZ) * hW;
        x += anim.lookX * 0.022 * headGain * hW;
        y += anim.lookY * 0.012 * headGain * hW;
      }

      const tW = w.torso[i];
      if (tW > 0.001) {
        const ang = ps.torsoRot * spineGain * tW;
        const c = Math.cos(ang);
        const s = Math.sin(ang);
        const rx = x - r.hipPivotX;
        const ry = y - r.hipPivotY;
        x = r.hipPivotX + rx * c - ry * s;
        y = r.hipPivotY + rx * s + ry * c;
        y += ps.torsoStretch * spineGain * tW - ps.torsoBow * 0.08 * spineGain * tW;
        z += ps.torsoBow * 0.14 * spineGain * tW;
        x += wind * (1 - dw) * tW * tW;
      }

      const hairWIdle = w.hair[i];
      if (hairWIdle > 0.001 && dw <= 0.005 && windGain > 0.01) {
        x += Math.sin(t * 2.3 + ny * 4.2) * 0.006 * windGain * hairWIdle;
      }

      const chestWeight = Math.sin(clamp((cy - 0.34) / 0.42, 0, 1) * Math.PI);
      y += breath * 0.0045 * chestWeight;
      x += cx * breath * 0.004 * chestWeight;

      const bodyLift = smoothstep(0.04, 0.25, cy);
      x += ps.hipShiftX * bodyLift;
      y += ps.hipShiftY * bodyLift;

      const rLW = w.rLeg[i];
      const lLW = w.lLeg[i];
      const lDist = w.legDist[i];
      if (rLW > 0.001 || lLW > 0.001) {
        const legSpread = lDist * lDist;
        if (rLW > 0.001) {
          x += ps.legSwingR * 0.16 * legSpread * rLW;
          y += ps.legLiftR * legSpread * rLW;
          z += ps.legSwingR * 0.24 * lDist * rLW;
        }
        if (lLW > 0.001) {
          x += ps.legSwingL * 0.16 * legSpread * lLW;
          y += ps.legLiftL * legSpread * lLW;
          z += ps.legSwingL * 0.24 * lDist * lLW;
        }
        if (ps.sitBlend > 0.01) {
          const kneeZone = Math.sin(clamp(lDist, 0, 1) * Math.PI);
          z += kneeZone * 0.07 * ps.sitBlend * (rLW + lLW);
          y += lDist * 0.035 * ps.sitBlend * (rLW + lLW);
        }
      }

      if (dw > 0.005) {
        const belowCollar = clamp((0.82 - ny) / 0.82, 0, 1);
        const midCurve = belowCollar * belowCollar;
        const lowCurve = belowCollar * belowCollar * belowCollar;

        x += (this.torsoLag * midCurve * 0.34 + this.legLag * lowCurve * 0.42) * dw;
        y -= this.vyStretch * belowCollar * 0.35 * dw;

        if (rLW > 0.001 || lLW > 0.001) {
          const side = cx >= 0 ? 1 : -1;
          const kick = Math.sin(t * 4.8 + (side > 0 ? 0 : Math.PI));
          const spread = lDist * lDist;
          const lw = rLW + lLW;
          x += kick * 0.028 * spread * dw * lw;
          y += Math.max(0, kick) * 0.022 * spread * dw * lw;
          z += kick * 0.065 * spread * dw * lw;
        }

        const hairW = w.hair[i];
        if (hairW > 0.001) {
          x += (this.torsoLag * 0.16 + Math.sin(t * 6.5 + ny * 5.0) * 0.010) * hairW * dw;
          z -= Math.abs(this.torsoLag) * 0.08 * hairW * dw;
        }
      }

      pos.setXYZ(i, x, y, z);
    }
    pos.needsUpdate = true;

    const targetRotY = ps.rootYaw + this.torsoLag * 0.45 * dw;
    const targetRotX = ps.rootPitch;
    this.root.rotation.y = damp(this.root.rotation.y, targetRotY, 8, dt);
    this.root.rotation.x = damp(this.root.rotation.x, targetRotX, 8, dt);
    this.root.rotation.z = anim.bodyTiltZ;
    this.root.scale.set(anim.scaleX, anim.scaleY * (1 + this.vyStretch), 1);
    this.root.position.y = anim.rootY + actionRootY;
    this._updateFaceOverlay(dt, anim);
  }
}
