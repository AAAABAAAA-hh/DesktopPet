/**
 * Held 3D Food Prop Controller with Dynamic Bite-Mask Canvas
 *
 * Manages the bite-by-bite canvas texture and 3D sprite placement locked to
 * either the analytical feeding IK hand position, VRM hand bone, or 2.5D anchor.
 */

import {
  CanvasTexture,
  SRGBColorSpace,
  Sprite,
  SpriteMaterial,
  Vector3,
} from 'three';
import { clamp, smoothstep } from './pose_engine.js';

const NOODLE_SCOOPS = [
  [0.42, 0.24, 0.20],
  [0.58, 0.28, 0.22],
  [0.50, 0.38, 0.26],
];

const SOLID_BITES = [
  [[0.28, 0.24, 0.16], [0.40, 0.20, 0.15], [0.22, 0.36, 0.14]],
  [[0.46, 0.34, 0.18], [0.58, 0.26, 0.17], [0.34, 0.44, 0.16]],
  [[0.56, 0.48, 0.20], [0.42, 0.58, 0.19], [0.68, 0.40, 0.18]],
  [[0.50, 0.50, 0.72]],
];

export class FoodPropController {
  constructor(scene) {
    this.imgCache = new Map();
    this.loadingUrls = new Set();
    this.currentFoodUrl = '';
    this.lastFoodBiteStep = -1;
    this.lastFoodKind = '';
    this._posScratch = new Vector3();

    this.canvas = document.createElement('canvas');
    this.canvas.width = 128;
    this.canvas.height = 128;
    this.texture = new CanvasTexture(this.canvas);
    this.texture.colorSpace = SRGBColorSpace;
    const mat = new SpriteMaterial({
      map: this.texture,
      transparent: true,
      depthTest: false,
      depthWrite: false,
      opacity: 0,
    });
    this.sprite = new Sprite(mat);
    this.sprite.visible = false;
    this.sprite.renderOrder = 999;
    scene.add(this.sprite);
  }

  hide() {
    this.sprite.visible = false;
  }

  get visible() {
    return this.sprite.visible;
  }

  _renderBittenCanvas(img, kind, biteStep) {
    const ctx = this.canvas.getContext('2d');
    if (!ctx || !img) return;
    const W = this.canvas.width;
    const H = this.canvas.height;
    ctx.clearRect(0, 0, W, H);
    ctx.globalCompositeOperation = 'source-over';
    ctx.drawImage(img, 0, 0, W, H);

    if (biteStep <= 0) {
      this.texture.needsUpdate = true;
      return;
    }

    if (kind === 'milktea') {
      const drainFrac = clamp(biteStep / 4, 0, 0.92);
      const drainY = H * 0.34;
      const drainH = H * 0.54 * drainFrac;
      ctx.globalCompositeOperation = 'destination-out';
      ctx.fillStyle = 'rgba(0,0,0,0.68)';
      ctx.fillRect(W * 0.24, drainY, W * 0.52, drainH);
    } else if (kind === 'noodles') {
      ctx.globalCompositeOperation = 'destination-out';
      for (let i = 0; i < Math.min(biteStep, NOODLE_SCOOPS.length); i++) {
        const [cx, cy, rad] = NOODLE_SCOOPS[i];
        ctx.beginPath();
        ctx.arc(W * cx, H * cy, W * rad, 0, Math.PI * 2);
        ctx.fill();
      }
    } else {
      ctx.globalCompositeOperation = 'destination-out';
      for (let b = 0; b < Math.min(biteStep, SOLID_BITES.length); b++) {
        for (const [cx, cy, rad] of SOLID_BITES[b]) {
          ctx.beginPath();
          ctx.arc(W * cx, H * cy, W * rad, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    }

    ctx.globalCompositeOperation = 'source-over';
    this.texture.needsUpdate = true;
  }

  update(state, vrm, anime25d, anim, ikFoodPos = null, ikBiteStep = null) {
    const foodUrl = state.foodUrl || '';
    const kind = String(state.foodId || '').toLowerCase();
    const prog = clamp(state.eatProgress || 0, 0, 1);
    const isChiliPanic = (kind === 'chili' || state.foodSpicy) && prog > 0.34;
    if (anim.mode !== 'eat' || !foodUrl || isChiliPanic) {
      this.sprite.visible = false;
      return;
    }

    if (this.currentFoodUrl !== foodUrl) {
      this.currentFoodUrl = foodUrl;
      this.lastFoodBiteStep = -1;
      this.lastFoodKind = kind;
      if (!this.imgCache.has(foodUrl) && !this.loadingUrls.has(foodUrl)) {
        this.loadingUrls.add(foodUrl);
        const img = new Image();
        img.crossOrigin = 'anonymous';
        img.onload = () => {
          this.loadingUrls.delete(foodUrl);
          this.imgCache.set(foodUrl, img);
          if (this.currentFoodUrl === foodUrl) {
            this.lastFoodBiteStep = -1;
          }
        };
        img.onerror = () => {
          this.loadingUrls.delete(foodUrl);
        };
        img.src = foodUrl;
      }
    }

    const img = this.imgCache.get(foodUrl);
    if (!img) {
      this.sprite.visible = false;
      return;
    }

    const biteStep = ikBiteStep !== null ? ikBiteStep : Math.min(4, Math.floor(prog * 4.2));
    if (biteStep !== this.lastFoodBiteStep || kind !== this.lastFoodKind) {
      this.lastFoodBiteStep = biteStep;
      this.lastFoodKind = kind;
      this._renderBittenCanvas(img, kind, biteStep);
    }

    const pos = this._posScratch;
    pos.set(0.06, 1.24, 0.24);
    if (ikFoodPos) {
      pos.copy(ikFoodPos);
    } else if (vrm) {
      const hum = vrm.humanoid;
      const rHand = hum?.getNormalizedBoneNode('rightHand') || hum?.getRawBoneNode('rightHand');
      if (rHand) {
        rHand.getWorldPosition(pos);
        pos.z += 0.05;
      }
    } else if (anime25d) {
      anime25d.getFoodAnchorWorld(pos);
    }

    const appear = smoothstep(0.0, 0.08, prog);
    const fadeOut = biteStep >= 4 ? 0.0 : clamp((1.0 - prog) * 6.0, 0.0, 1.0);
    const sz = 0.175 * (0.82 + 0.18 * appear);
    this.sprite.position.copy(pos);
    this.sprite.scale.set(sz, sz, 1);
    this.sprite.material.opacity = appear * fadeOut;
    this.sprite.visible = this.sprite.material.opacity > 0.02;
  }

  dispose() {
    this.imgCache.clear();
    this.loadingUrls.clear();
    if (this.texture) {
      this.texture.dispose();
      this.texture = null;
    }
    if (this.sprite?.material) {
      this.sprite.material.dispose();
    }
  }
}
