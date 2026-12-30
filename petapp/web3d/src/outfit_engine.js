/**
 * Declarative 3D Outfit / Costume Engine for VRM & GLB Characters
 *
 * Supports:
 *   1. Crisp per-pixel HTML <canvas> texture restyling (HSL / luminance curve remapping)
 *      that transforms dark robes into bright ivory/pastel outfits (and tabby fur into
 *      ginger/tuxedo/snow coats) WITHOUT ever tinting skin, face, eyes, hair, or noses.
 *   2. Solid color & MToon shadeColorFactor overrides for untextured clothing/hat/collar materials.
 *   3. Mesh visibility toggles (e.g., Elaina hatless casual outfit, Moli collar swap for tuxedo,
 *      Tianyi hanfu wing toggle) with automatic notification to AffectionAccessoriesController.
 *   4. Outfit-bundled 3D props (e.g., Moli's sculpted `tuxedo_bowtie.glb`).
 *   5. Magical rising light-ring & prism sparkle VFX synced with `change_outfit.vrma` mid-spin!
 */

import {
  CanvasTexture,
  Color,
  Group,
  Mesh,
  MeshBasicMaterial,
  OctahedronGeometry,
  SRGBColorSpace,
  TorusGeometry,
  Vector3,
} from 'three';
import { clamp, EASE } from './pose_engine.js';

const PROTECTED_MAT_RE =
  /(_SKIN|_FACE|_EYE|_HAIR|EyeIris|EyeHighlight|EyeWhite|Eyeline|Eyelash|FaceBrow|FaceMouth|NaturalEye|LashLine|NoseLeather|Nostrils|ToeBeans|Claws|Whiskers)/i;
const HAT_MESH_RE = /hat|beret|cap|hood/i;

const _tmpPos = new Vector3();

function rgbToHsl(r, g, b) {
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const l = (max + min) * 0.5;
  if (max === min) return [0, 0, l];
  const d = max - min;
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  let h;
  if (max === r) h = (g - b) / d + (g < b ? 6 : 0);
  else if (max === g) h = (b - r) / d + 2;
  else h = (r - g) / d + 4;
  return [h * 60, s, l];
}

function hue2rgb(p, q, t) {
  let tt = t;
  if (tt < 0) tt += 1;
  if (tt > 1) tt -= 1;
  if (tt < 1 / 6) return p + (q - p) * 6 * tt;
  if (tt < 1 / 2) return q;
  if (tt < 2 / 3) return p + (q - p) * (2 / 3 - tt) * 6;
  return p;
}

function hslToRgb(hDeg, s, l) {
  const h = (((hDeg % 360) + 360) % 360) / 360;
  if (s <= 1e-4) return [l, l, l];
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
  const p = 2 * l - q;
  return [hue2rgb(p, q, h + 1 / 3), hue2rgb(p, q, h), hue2rgb(p, q, h - 1 / 3)];
}

function extractImageSource(tex) {
  const img = tex?.image;
  if (!img) return null;
  const w = Number(img.naturalWidth || img.videoWidth || img.width || 0);
  const h = Number(img.naturalHeight || img.videoHeight || img.height || 0);
  if (w < 2 || h < 2) return null;
  return { img, w, h };
}

function restyleTexture(srcTex, rule) {
  const info = extractImageSource(srcTex);
  if (!info) return null;
  // Cap working canvas at 1024px so even 2048px fur/cloth maps restyle in <25ms with crisp quality
  const maxDim = 1024;
  const scale = Math.min(1, maxDim / Math.max(info.w, info.h));
  const cw = Math.max(2, Math.round(info.w * scale));
  const ch = Math.max(2, Math.round(info.h * scale));

  const canvas = document.createElement('canvas');
  canvas.width = cw;
  canvas.height = ch;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  if (!ctx) return null;
  ctx.drawImage(info.img, 0, 0, cw, ch);

  let imgData;
  try {
    imgData = ctx.getImageData(0, 0, cw, ch);
  } catch (err) {
    console.warn('Outfit restyleTexture getImageData skipped:', err);
    return null;
  }

  const data = imgData.data;
  const mode = String(rule.mode || 'recolor').toLowerCase();
  const targetHue = Number(rule.targetHue ?? 340);
  const satScale = Number(rule.satScale ?? 0.9);
  const satFloor = Number(rule.satFloor ?? 0.0);
  const lightBias = Number(rule.lightBias ?? 0.0);
  const lightScale = Number(rule.lightScale ?? 1.0);
  const lightMin = Number(rule.lightMin ?? 0.0);
  const preserveGold = Boolean(rule.preserveGold);
  const preserveWhite = Boolean(rule.preserveWhite);

  for (let i = 0; i < data.length; i += 4) {
    const a = data[i + 3];
    if (a < 6) continue;
    const r = data[i] / 255;
    const g = data[i + 1] / 255;
    const b = data[i + 2] / 255;
    const [h, s, l] = rgbToHsl(r, g, b);

    // Keep gleaming metallic gold embroidery, brooches, and buckles intact!
    if (preserveGold && h >= 24 && h <= 60 && s > 0.34 && l > 0.24 && l < 0.85) {
      continue;
    }
    // Keep snow-white collars, lace, paws, and white belly patches pristine!
    if (preserveWhite && s < 0.17 && l > 0.68) {
      continue;
    }

    let nh = h;
    let ns = s;
    let nl = l;

    if (mode === 'invert_light') {
      // Transform dark velvet/black robes into luminous ivory, sakura, or wine-red fabric
      // while preserving crisp seam folds and shading depth!
      nl = clamp(1.0 - l * 0.84 + lightBias, 0.14, 0.96);
      nh = targetHue;
      ns = clamp(Math.max(s * 0.55, 0.42) * satScale, 0.0, 0.92);
    } else if (mode === 'darken') {
      nl = clamp(l * lightScale + lightBias, 0.035, 0.92);
      nh = targetHue;
      ns = clamp(Math.max(s, 0.20) * satScale, 0.0, 0.85);
    } else if (mode === 'lighten') {
      nl = clamp(Math.max(lightMin || 0.72, l * 0.42 + 0.54 + lightBias * 0.25), 0.08, 0.97);
      nh = targetHue;
      ns = clamp(s * satScale, 0.0, 0.55);
    } else if (mode === 'fur_shift') {
      // Transform silver/grey-brown tabby fur into rich warm orange tabby while preserving stripes!
      nh = targetHue + (l - 0.45) * 14.0;
      ns = clamp(Math.max(s * satScale, satFloor || 0.54), 0.14, 0.88);
      nl = clamp(l * 0.92 + lightBias, 0.09, 0.91);
    } else {
      // 'recolor': shift colorful garments cleanly to targetHue while keeping fabric shading
      nh = targetHue;
      ns = clamp(Math.max(s, 0.26) * satScale, 0.0, 0.95);
      nl = clamp(l + lightBias, 0.06, 0.95);
    }

    const [nr, ng, nb] = hslToRgb(nh, ns, nl);
    data[i] = Math.round(clamp(nr, 0, 1) * 255);
    data[i + 1] = Math.round(clamp(ng, 0, 1) * 255);
    data[i + 2] = Math.round(clamp(nb, 0, 1) * 255);
  }

  ctx.putImageData(imgData, 0, 0);
  const outTex = new CanvasTexture(canvas);
  outTex.flipY = srcTex.flipY;
  outTex.colorSpace = srcTex.colorSpace || SRGBColorSpace;
  outTex.wrapS = srcTex.wrapS;
  outTex.wrapT = srcTex.wrapT;
  outTex.anisotropy = srcTex.anisotropy || 8;
  outTex.minFilter = srcTex.minFilter;
  outTex.magFilter = srcTex.magFilter;
  if ('channel' in srcTex) outTex.channel = srcTex.channel;
  outTex.needsUpdate = true;
  return outTex;
}

function disposeGroup(group) {
  if (!group) return;
  group.traverse((obj) => {
    if (obj.geometry && typeof obj.geometry.dispose === 'function') obj.geometry.dispose();
    if (obj.material && typeof obj.material.dispose === 'function') obj.material.dispose();
  });
}

export class OutfitController {
  constructor(scene, { onOutfitChanged = null } = {}) {
    this.scene = scene;
    this.onOutfitChanged = onOutfitChanged;
    this.root = null;
    this.vrm = null;

    this._meshes = [];
    this._materials = [];
    this._texCache = new Map();

    this.activeOutfitId = 'default';
    this.activeSpec = null;
    this.hatHidden = false;
    this.activePropId = '';
    this.activePropSlot = 'neck';
    this._backWingActive = false;
    this._manualMeshOverrides = {};

    // Pending animated transformation state (swaps outfit mid-spin!)
    this._pendingSpec = null;
    this._vfxTimer = -1;
    this._vfxSwapped = false;

    // Magical rising transformation rings + 12 diamond prism sparkles
    this._vfxGroup = new Group();
    this._vfxGroup.visible = false;
    this._ringMatA = new MeshBasicMaterial({
      color: 0xffe482,
      transparent: true,
      opacity: 0,
      depthWrite: false,
    });
    this._ringMatB = new MeshBasicMaterial({
      color: 0xffa6e8,
      transparent: true,
      opacity: 0,
      depthWrite: false,
    });
    this._ringA = new Mesh(new TorusGeometry(0.46, 0.016, 10, 48), this._ringMatA);
    this._ringA.rotation.x = Math.PI * 0.5;
    this._ringB = new Mesh(new TorusGeometry(0.36, 0.012, 10, 42), this._ringMatB);
    this._ringB.rotation.x = Math.PI * 0.5;
    this._vfxGroup.add(this._ringA, this._ringB);

    this._sparks = [];
    const sGeo = new OctahedronGeometry(0.026, 0);
    const palette = [0xfff0a0, 0xff9bd8, 0x7ce8ff, 0xc7a4ff];
    for (let i = 0; i < 12; i++) {
      const mat = new MeshBasicMaterial({
        color: palette[i % palette.length],
        transparent: true,
        opacity: 0,
        depthWrite: false,
      });
      const mesh = new Mesh(sGeo, mat);
      this._vfxGroup.add(mesh);
      this._sparks.push({
        mesh,
        mat,
        angle: (i / 12) * Math.PI * 2,
        heightOffset: (i % 4) * 0.22,
        radius: 0.34 + (i % 3) * 0.09,
      });
    }
    if (scene) {
      scene.add(this._vfxGroup);
    }
  }

  detach() {
    this._restoreOriginals();
    this._clearTexCache();
    this.root = null;
    this.vrm = null;
    this._meshes = [];
    this._materials = [];
    this._pendingSpec = null;
    this._vfxTimer = -1;
    this._vfxSwapped = false;
    this._vfxGroup.visible = false;
    this.hatHidden = false;
    this.activePropId = '';
    this._backWingActive = false;
    this._manualMeshOverrides = {};
  }

  attachModel(root, vrm = null) {
    this.detach();
    this.root = root;
    this.vrm = vrm;
    if (!root) return;

    const seenMats = new Set();
    root.traverse((obj) => {
      if (!obj.isMesh) return;
      this._meshes.push({ mesh: obj, name: String(obj.name || ''), origVisible: obj.visible });
      const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
      for (const mat of mats) {
        if (!mat || seenMats.has(mat.uuid)) continue;
        seenMats.add(mat.uuid);
        this._materials.push({
          mat,
          name: String(mat.name || ''),
          origColor: mat.color ? mat.color.clone() : null,
          origShadeColor: mat.shadeColorFactor ? mat.shadeColorFactor.clone() : null,
          origEmissive: mat.emissive ? mat.emissive.clone() : null,
          origMap: mat.map || null,
          origShadeTex: mat.shadeMultiplyTexture || null,
        });
      }
    });

    // If an outfit spec was queued before the model finished loading, apply it immediately!
    if (this.activeSpec && this.activeSpec.id && this.activeSpec.id !== 'default') {
      this._applySpecNow(this.activeSpec);
    } else {
      this._applyMeshVisibility();
    }
  }

  setBackWingActive(active) {
    const next = Boolean(active);
    if (this._backWingActive === next) return;
    this._backWingActive = next;
    this._applyMeshVisibility();
  }

  setMeshOverrides(overrides) {
    const next = overrides && typeof overrides === 'object' ? overrides : {};
    const prevKeys = Object.keys(this._manualMeshOverrides);
    const nextKeys = Object.keys(next);
    let changed = prevKeys.length !== nextKeys.length;
    if (!changed) {
      for (const k of nextKeys) {
        if (Boolean(this._manualMeshOverrides[k]) !== Boolean(next[k])) {
          changed = true;
          break;
        }
      }
    }
    if (!changed) return;
    this._manualMeshOverrides = {};
    for (const k of nextKeys) {
      this._manualMeshOverrides[k] = Boolean(next[k]);
    }
    this._applyMeshVisibility();
  }

  _applyMeshVisibility() {
    const spec = this.activeSpec || {};
    const hidePatterns = (spec.hideMeshes || []).filter(Boolean);
    let hatHidden = false;
    for (const entry of this._meshes) {
      if (!entry.mesh) continue;
      let vis = entry.origVisible;
      if (hidePatterns.length > 0) {
        const matched = hidePatterns.some((pat) => {
          if (entry.name === pat) return true;
          try {
            return new RegExp(pat, 'i').test(entry.name);
          } catch (_) {
            return entry.name.toLowerCase().includes(String(pat).toLowerCase());
          }
        });
        if (matched) {
          vis = false;
        }
      }
      // Automatically tuck built-in shawl mesh (`LT5_CrystalWings`) when equipping back wings (e.g. `idol_wings`)
      if (this._backWingActive && /^LT5_CrystalWings$/i.test(entry.name)) {
        vis = false;
      }
      // Respect explicit user toggle overrides from WardrobePopup
      if (Object.prototype.hasOwnProperty.call(this._manualMeshOverrides, entry.name)) {
        vis = Boolean(this._manualMeshOverrides[entry.name]);
      }
      entry.mesh.visible = vis;
      if (!vis && HAT_MESH_RE.test(entry.name)) {
        hatHidden = true;
      }
    }
    this.hatHidden = hatHidden;
    return hatHidden;
  }

  setOutfit(spec, { animate = false } = {}) {
    const normalized =
      spec && typeof spec === 'object'
        ? {
            id: String(spec.id || 'default'),
            label: String(spec.label || ''),
            materials: Array.isArray(spec.materials) ? spec.materials : [],
            hideMeshes: Array.isArray(spec.hideMeshes) ? spec.hideMeshes : [],
            equipProp: String(spec.equipProp || ''),
            propSlot: String(spec.propSlot || 'neck'),
          }
        : { id: 'default', label: '', materials: [], hideMeshes: [], equipProp: '', propSlot: 'neck' };

    const sameId = normalized.id === this.activeOutfitId;
    this.activeSpec = normalized;

    if (!this.root) {
      this.activeOutfitId = normalized.id;
      return;
    }

    if (animate && !sameId) {
      // Launch radiant transformation light-pillar VFX & swap visual outfit right at mid-spin!
      this._pendingSpec = normalized;
      this._vfxTimer = 0.0;
      this._vfxSwapped = false;
      this._vfxGroup.visible = true;
      return;
    }

    this._pendingSpec = null;
    this._vfxTimer = -1;
    this._vfxGroup.visible = false;
    this._applySpecNow(normalized);
  }

  _restoreOriginals() {
    for (const entry of this._meshes) {
      if (entry.mesh) entry.mesh.visible = entry.origVisible;
    }
    for (const rec of this._materials) {
      const m = rec.mat;
      if (!m) continue;
      if (rec.origColor && m.color) m.color.copy(rec.origColor);
      if (rec.origShadeColor && m.shadeColorFactor) m.shadeColorFactor.copy(rec.origShadeColor);
      if (rec.origEmissive && m.emissive) m.emissive.copy(rec.origEmissive);
      if (m.map !== rec.origMap) {
        m.map = rec.origMap;
        m.needsUpdate = true;
      }
      if ('shadeMultiplyTexture' in m && m.shadeMultiplyTexture !== rec.origShadeTex) {
        m.shadeMultiplyTexture = rec.origShadeTex;
        m.needsUpdate = true;
      }
    }
  }

  _getOrBuildTexture(srcTex, rule) {
    if (!srcTex) return null;
    const key = `${srcTex.uuid}|${JSON.stringify(rule)}`;
    if (this._texCache.has(key)) {
      return this._texCache.get(key);
    }
    const built = restyleTexture(srcTex, rule);
    if (built) {
      this._texCache.set(key, built);
    }
    return built;
  }

  _applySpecNow(spec) {
    this._restoreOriginals();
    this.activeOutfitId = spec.id || 'default';
    const hatHidden = this._applyMeshVisibility();

    // 2. Material & texture restyling rules (never touches protected skin/face/eye/hair mats)
    const rules = Array.isArray(spec.materials) ? spec.materials : [];
    for (const rule of rules) {
      if (!rule || !rule.match) continue;
      let re = null;
      try {
        re = new RegExp(String(rule.match), 'i');
      } catch (_) {
        continue;
      }
      const mode = String(rule.mode || 'recolor').toLowerCase();

      for (const rec of this._materials) {
        if (!re.test(rec.name)) continue;
        if (PROTECTED_MAT_RE.test(rec.name)) continue;
        const m = rec.mat;

        if (mode === 'solid') {
          if (rule.color && m.color) {
            m.color.set(rule.color);
          }
          if (m.shadeColorFactor) {
            if (rule.shadeColor) {
              m.shadeColorFactor.set(rule.shadeColor);
            } else if (rule.color) {
              const sc = new Color(rule.color).multiplyScalar(0.78);
              m.shadeColorFactor.copy(sc);
            }
          }
          if (rule.emissive && m.emissive) {
            m.emissive.set(rule.emissive);
          }
          m.needsUpdate = true;
          continue;
        }

        // Textured material: per-pixel canvas restyle on BOTH base map & MToon shade map
        if (rec.origMap) {
          const restyled = this._getOrBuildTexture(rec.origMap, rule);
          if (restyled) {
            m.map = restyled;
            m.needsUpdate = true;
          }
          if (rec.origShadeTex) {
            if (rec.origShadeTex === rec.origMap) {
              m.shadeMultiplyTexture = m.map;
            } else {
              const restyledShade = this._getOrBuildTexture(rec.origShadeTex, rule);
              if (restyledShade) m.shadeMultiplyTexture = restyledShade;
            }
            m.needsUpdate = true;
          }
        } else if (m.color) {
          // Fallback for untextured clothing material matched by a texture rule
          const hsl = {};
          m.color.getHSL(hsl);
          const targetHue = ((Number(rule.targetHue ?? 340) % 360) + 360) % 360 / 360;
          const nl =
            mode === 'invert_light'
              ? clamp(1.0 - hsl.l * 0.84 + Number(rule.lightBias ?? 0), 0.14, 0.94)
              : mode === 'darken'
                ? clamp(hsl.l * Number(rule.lightScale ?? 0.35), 0.05, 0.85)
                : mode === 'lighten'
                  ? clamp(Math.max(Number(rule.lightMin ?? 0.75), hsl.l + 0.35), 0.1, 0.96)
                  : clamp(hsl.l + Number(rule.lightBias ?? 0), 0.08, 0.94);
          const ns = clamp(Math.max(hsl.s, 0.32) * Number(rule.satScale ?? 0.8), 0, 0.9);
          m.color.setHSL(targetHue, ns, nl);
          if (m.shadeColorFactor) {
            m.shadeColorFactor.setHSL(targetHue, clamp(ns * 1.05, 0, 0.95), clamp(nl * 0.78, 0.04, 0.9));
          }
          m.needsUpdate = true;
        }
      }
    }

    this.hatHidden = hatHidden;
    this.activePropId = spec.equipProp || '';
    this.activePropSlot = spec.propSlot || 'neck';

    if (typeof this.onOutfitChanged === 'function') {
      this.onOutfitChanged({
        outfitId: this.activeOutfitId,
        hatHidden: this.hatHidden,
        equipProp: this.activePropId,
        propSlot: this.activePropSlot,
      });
    }
  }

  update(dt, modelRoot = null) {
    if (this._vfxTimer < 0) return;
    this._vfxTimer += dt / 1.25;

    // Trigger the crisp visual outfit swap right at mid-spin (40% into the light-pillar burst)
    if (!this._vfxSwapped && this._vfxTimer >= 0.36 && this._pendingSpec) {
      this._vfxSwapped = true;
      const spec = this._pendingSpec;
      this._pendingSpec = null;
      this._applySpecNow(spec);
    }

    if (this._vfxTimer >= 1.0) {
      this._vfxTimer = -1;
      this._vfxGroup.visible = false;
      if (!this._vfxSwapped && this._pendingSpec) {
        this._vfxSwapped = true;
        const spec = this._pendingSpec;
        this._pendingSpec = null;
        this._applySpecNow(spec);
      }
      return;
    }

    const u = this._vfxTimer;
    const fade = Math.sin(u * Math.PI);
    const rise = EASE.outCubic(u);

    if (modelRoot) {
      modelRoot.getWorldPosition(_tmpPos);
      this._vfxGroup.position.set(_tmpPos.x, _tmpPos.y, _tmpPos.z);
    } else {
      this._vfxGroup.position.set(0, 0, 0);
    }

    // Two counter-sweeping luminous rings ascending from feet to crown!
    this._ringA.position.y = 0.08 + rise * 1.38;
    this._ringA.scale.setScalar(0.85 + Math.sin(u * Math.PI) * 0.42);
    this._ringA.rotation.z = u * Math.PI * 3.0;
    this._ringMatA.opacity = fade * 0.92;

    this._ringB.position.y = 0.32 + rise * 1.15;
    this._ringB.scale.setScalar(1.18 - Math.sin(u * Math.PI) * 0.25);
    this._ringB.rotation.z = -u * Math.PI * 3.5;
    this._ringMatB.opacity = fade * 0.78;

    for (let i = 0; i < this._sparks.length; i++) {
      const sp = this._sparks[i];
      const ang = sp.angle + u * Math.PI * 3.2;
      const r = sp.radius * (0.75 + Math.sin(u * Math.PI) * 0.48);
      const y = ((sp.heightOffset + u * 1.45) % 1.48) + 0.06;
      sp.mesh.position.set(Math.cos(ang) * r, y, Math.sin(ang) * r);
      sp.mesh.rotation.y = ang * 2.0;
      sp.mesh.rotation.x = u * 5.0;
      sp.mesh.scale.setScalar(0.45 + fade * 1.05);
      sp.mat.opacity = fade * 0.95;
    }
  }

  _clearTexCache() {
    for (const tex of this._texCache.values()) {
      if (tex && typeof tex.dispose === 'function') tex.dispose();
    }
    this._texCache.clear();
  }

  dispose() {
    this.detach();
    if (this.scene && this._vfxGroup) {
      this.scene.remove(this._vfxGroup);
    }
    disposeGroup(this._vfxGroup);
    this._sparks = [];
  }
}
