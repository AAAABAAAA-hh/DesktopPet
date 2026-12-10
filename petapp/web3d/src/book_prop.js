/**
 * Held 3D Open Book Prop Controller with Animated Page Turning
 *
 * Used during `study` mode across VRM 3D, GLB, and Anime25D characters.
 * Built from lightweight Three.js primitives + procedural CanvasTexture so it
 * requires zero external model downloads and disposes cleanly.
 */

import {
  BoxGeometry,
  CanvasTexture,
  DoubleSide,
  Group,
  Mesh,
  MeshStandardMaterial,
  PlaneGeometry,
  Quaternion,
  SRGBColorSpace,
  Vector3,
} from 'three';
import { clamp, damp, EASE, smoothstep } from './pose_engine.js';

export const STUDY_PAGE_PERIOD = 4.6;

/**
 * Compute page-turn progress `u` in `[0, 1]` for the current elapsed time.
 * Returns `0` while reading, then sweeps `0 -> 1` during the 0.85s turn window.
 */
export function computeStudyPageTurn(t) {
  const cycle = ((t || 0) % STUDY_PAGE_PERIOD + STUDY_PAGE_PERIOD) % STUDY_PAGE_PERIOD;
  const turnStart = STUDY_PAGE_PERIOD - 1.05;
  const turnEnd = STUDY_PAGE_PERIOD - 0.15;
  if (cycle < turnStart || cycle > turnEnd) return 0;
  return EASE.inOutCubic((cycle - turnStart) / (turnEnd - turnStart));
}

function createPageTexture(side) {
  if (typeof document === 'undefined') return null;
  const c = document.createElement('canvas');
  c.width = 160;
  c.height = 220;
  const ctx = c.getContext('2d');
  if (!ctx) return null;

  // Warm cream anime notebook paper
  const grad = ctx.createLinearGradient(side === 'left' ? 160 : 0, 0, side === 'left' ? 0 : 160, 0);
  grad.addColorStop(0.0, '#efe6d5');
  grad.addColorStop(0.14, '#fffaf0');
  grad.addColorStop(1.0, '#fffdf7');
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 160, 220);

  // Subtle horizontal notebook rules & handwritten strokes
  ctx.strokeStyle = 'rgba(130, 145, 175, 0.24)';
  ctx.lineWidth = 1.2;
  for (let y = 26; y < 200; y += 16) {
    ctx.beginPath();
    ctx.moveTo(16, y);
    ctx.lineTo(144, y);
    ctx.stroke();
  }

  ctx.fillStyle = 'rgba(72, 66, 88, 0.52)';
  const rows = side === 'left'
    ? [0.76, 0.88, 0.62, 0.82, 0.48, 0.85, 0.72, 0.90, 0.56]
    : [0.68, 0.84, 0.78, 0.52, 0.86, 0.74, 0.64, 0.80, 0.40];
  for (let i = 0; i < rows.length; i++) {
    const y = 20 + i * 16;
    const w = 120 * rows[i];
    ctx.fillRect(18, y, w, 3.2);
  }

  // Cute accent highlight bar + small diagram box on the right page
  ctx.fillStyle = 'rgba(155, 123, 214, 0.34)';
  ctx.fillRect(18, 20, 44, 5);
  if (side === 'right') {
    ctx.strokeStyle = 'rgba(138, 108, 200, 0.45)';
    ctx.lineWidth = 1.8;
    ctx.strokeRect(88, 140, 50, 42);
    ctx.beginPath();
    ctx.arc(113, 161, 12, 0, Math.PI * 2);
    ctx.stroke();
  }

  const tex = new CanvasTexture(c);
  tex.colorSpace = SRGBColorSpace;
  return tex;
}

export class BookPropController {
  constructor(scene) {
    this.root = new Group();
    this.root.visible = false;
    this._scaleWeight = 0;
    this._pL = new Vector3();
    this._pR = new Vector3();
    this._chestW = new Vector3();
    this._fwd = new Vector3();
    this._qRoot = new Quaternion();

    const coverMat = new MeshStandardMaterial({
      color: 0x6f5ea8,
      roughness: 0.62,
      metalness: 0.08,
    });
    const spineMat = new MeshStandardMaterial({
      color: 0x584691,
      roughness: 0.55,
      metalness: 0.14,
    });
    const ribbonMat = new MeshStandardMaterial({
      color: 0xf07898,
      roughness: 0.55,
      metalness: 0.05,
      side: DoubleSide,
    });

    this._leftPageTex = createPageTexture('left');
    this._rightPageTex = createPageTexture('right');
    const leftPageMat = new MeshStandardMaterial({
      map: this._leftPageTex || null,
      color: 0xffffff,
      roughness: 0.85,
      metalness: 0.0,
    });
    const rightPageMat = new MeshStandardMaterial({
      map: this._rightPageTex || null,
      color: 0xffffff,
      roughness: 0.85,
      metalness: 0.0,
    });
    const turnPageMat = new MeshStandardMaterial({
      map: this._rightPageTex || null,
      color: 0xfffcf5,
      roughness: 0.85,
      metalness: 0.0,
      side: DoubleSide,
    });

    const pageW = 0.135;
    const pageH = 0.185;
    const openAngle = 0.36; // Gentle V-open angle facing the character

    // Spine center strip
    const spine = new Mesh(new BoxGeometry(0.018, pageH + 0.012, 0.014), spineMat);
    spine.position.set(0, 0, -0.008);
    this.root.add(spine);

    // Left cover + page block
    const leftLeaf = new Group();
    leftLeaf.rotation.y = openAngle;
    const leftCover = new Mesh(new BoxGeometry(pageW + 0.012, pageH + 0.014, 0.008), coverMat);
    leftCover.position.set(-(pageW * 0.5 + 0.006), 0, -0.007);
    const leftPages = new Mesh(new BoxGeometry(pageW, pageH, 0.010), leftPageMat);
    leftPages.position.set(-(pageW * 0.5 + 0.003), 0, 0.002);
    leftLeaf.add(leftCover, leftPages);
    this.root.add(leftLeaf);

    // Right cover + page block
    const rightLeaf = new Group();
    rightLeaf.rotation.y = -openAngle;
    const rightCover = new Mesh(new BoxGeometry(pageW + 0.012, pageH + 0.014, 0.008), coverMat);
    rightCover.position.set(pageW * 0.5 + 0.006, 0, -0.007);
    const rightPages = new Mesh(new BoxGeometry(pageW, pageH, 0.010), rightPageMat);
    rightPages.position.set(pageW * 0.5 + 0.003, 0, 0.002);
    rightLeaf.add(rightCover, rightPages);
    this.root.add(rightLeaf);

    // Animated turning page hinged at the spine
    this.pagePivot = new Group();
    this.pagePivot.position.set(0, 0, 0.008);
    const turnPage = new Mesh(new PlaneGeometry(pageW - 0.004, pageH - 0.004), turnPageMat);
    turnPage.position.set(pageW * 0.5, 0, 0);
    this.pagePivot.add(turnPage);
    this.root.add(this.pagePivot);

    // Cute dangling bookmark ribbon from bottom of spine
    const ribbon = new Mesh(new PlaneGeometry(0.014, 0.055), ribbonMat);
    ribbon.position.set(0.006, -(pageH * 0.5 + 0.022), -0.002);
    ribbon.rotation.z = 0.14;
    this.root.add(ribbon);

    this._openAngle = openAngle;
    if (scene) {
      scene.add(this.root);
    }
  }

  get visible() {
    return this.root.visible;
  }

  hide() {
    this._scaleWeight = 0;
    this.root.visible = false;
  }

  update(dt, anim, vrm, anime25d, modelRoot) {
    const active = anim.mode === 'study';
    this._scaleWeight = damp(this._scaleWeight, active ? 1.0 : 0.0, 12.0, dt);
    if (this._scaleWeight < 0.02) {
      this.root.visible = false;
      return;
    }
    this.root.visible = true;

    const t = anim.time || 0;
    const turnU = computeStudyPageTurn(t);
    // Flip from right side (-openAngle) over the top to left side (PI - openAngle)
    const startAngle = -this._openAngle;
    const endAngle = -(Math.PI - this._openAngle);
    this.pagePivot.rotation.y = startAngle + (endAngle - startAngle) * turnU;
    this.pagePivot.visible = turnU > 0.005 && turnU < 0.995;

    // Determine world position & orientation cleanly per renderer type
    if (modelRoot) {
      modelRoot.getWorldQuaternion(this._qRoot);
      this._fwd.set(0, 0, 1).applyQuaternion(this._qRoot).normalize();
    } else {
      this._fwd.set(0, 0, 1);
    }

    if (vrm?.humanoid) {
      const hum = vrm.humanoid;
      const lHand = hum.getNormalizedBoneNode('leftHand');
      const rHand = hum.getNormalizedBoneNode('rightHand');
      const chest = hum.getNormalizedBoneNode('chest') || hum.getNormalizedBoneNode('spine');
      if (lHand && rHand) {
        lHand.getWorldPosition(this._pL);
        rHand.getWorldPosition(this._pR);
        this.root.position.copy(this._pL).lerp(this._pR, 0.5);
        this.root.position.addScaledVector(this._fwd, 0.065);
        this.root.position.y += 0.045;
      } else if (chest) {
        chest.getWorldPosition(this._chestW);
        this.root.position.copy(this._chestW).addScaledVector(this._fwd, 0.27);
        this.root.position.y -= 0.02;
      } else {
        this.root.position.set(0, 1.02, 0.28);
      }
      // Face pages toward the character's eyes (slightly tilted upward)
      this.root.rotation.set(
        -0.58 + Math.sin(t * 1.4) * 0.025,
        (anim.facingYaw || 0) + Math.PI,
        Math.sin(t * 0.9) * 0.03
      );
    } else if (anime25d && typeof anime25d.getStudyBookAnchorWorld === 'function') {
      anime25d.getStudyBookAnchorWorld(this.root.position);
      this.root.rotation.set(
        -0.46 + Math.sin(t * 1.4) * 0.02,
        Math.PI + (anime25d.root.rotation.y || 0) * 0.5,
        Math.sin(t * 0.9) * 0.025
      );
    } else {
      this.root.position.set(0, 0.98, 0.30);
      this.root.rotation.set(-0.52, (anim.facingYaw || 0) + Math.PI, 0);
    }

    const s = 0.85 + 0.15 * smoothstep(0.0, 1.0, this._scaleWeight);
    const visScale = clamp(this._scaleWeight, 0, 1) * s;
    this.root.scale.setScalar(visScale);
  }

  dispose() {
    if (this._leftPageTex) {
      this._leftPageTex.dispose();
      this._leftPageTex = null;
    }
    if (this._rightPageTex) {
      this._rightPageTex.dispose();
      this._rightPageTex = null;
    }
    this.root.traverse((obj) => {
      if (obj.geometry && typeof obj.geometry.dispose === 'function') {
        obj.geometry.dispose();
      }
      if (obj.material && typeof obj.material.dispose === 'function') {
        obj.material.dispose();
      }
    });
  }
}
