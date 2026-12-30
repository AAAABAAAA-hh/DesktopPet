/**
 * Dynamic 3D Stage & Handheld Prop Controller for Deskling VRM performances.
 *
 * Loads per-character GLB props from `<character>/props/*.glb` on demand and
 * animates them smoothly during exclusive performances:
 *   - `sing`:       Glowing Tianyi-Blue concert stage + front rose garland + handheld microphone
 *   - `idol_dance`: Glowing concert stage + front flowers + twin handheld concert glowsticks
 *   - `greet`:      Sculpted handheld rose bouquet + floral concert stage
 *   - `baozi`:      Steaming bamboo xiaolongbao steamer held between both hands (animated steam!)
 */

import { Group, Quaternion, Vector3 } from 'three';
import { clamp, damp } from './pose_engine.js';

const _vL = new Vector3();
const _vR = new Vector3();
const _vMid = new Vector3();
const _vAxisX = new Vector3(1, 0, 0);
const _qBone = new Quaternion();
const _qOff = new Quaternion();

function disposeObjectTree(root) {
  if (!root) return;
  root.traverse((obj) => {
    if (obj.geometry && typeof obj.geometry.dispose === 'function') {
      obj.geometry.dispose();
    }
    const mats = Array.isArray(obj.material) ? obj.material : obj.material ? [obj.material] : [];
    for (const m of mats) {
      if (!m) continue;
      for (const k of ['map', 'emissiveMap', 'normalMap', 'roughnessMap', 'metalnessMap']) {
        if (m[k] && typeof m[k].dispose === 'function') m[k].dispose();
      }
      if (typeof m.dispose === 'function') m.dispose();
    }
  });
}

export class StagePropsController {
  constructor(scene, loader) {
    this.scene = scene;
    this.loader = loader;
    this.propUrls = {};
    this._gen = 0;

    // Loaded templates & live instances
    this._loaded = new Map(); // key -> Group (template)
    this._loading = new Set();

    // Live scene wrappers
    this.stageRoot = new Group();
    this.stageRoot.visible = false;
    this.scene.add(this.stageRoot);

    this.micRoot = new Group();
    this.micRoot.visible = false;
    this.scene.add(this.micRoot);

    this.glowLRoot = new Group();
    this.glowLRoot.visible = false;
    this.scene.add(this.glowLRoot);

    this.glowRRoot = new Group();
    this.glowRRoot.visible = false;
    this.scene.add(this.glowRRoot);

    this.bouquetRoot = new Group();
    this.bouquetRoot.visible = false;
    this.scene.add(this.bouquetRoot);

    this.steamerRoot = new Group();
    this.steamerRoot.visible = false;
    this.scene.add(this.steamerRoot);

    // 3D Animal / Feline performance props (scaled 1:1 with glbRoot & aligned to modelRoot yaw!)
    this.catYarnRoot = new Group();
    this.catYarnRoot.visible = false;
    this.scene.add(this.catYarnRoot);

    this.catBoxRoot = new Group();
    this.catBoxRoot.visible = false;
    this.scene.add(this.catBoxRoot);

    this.catCushionRoot = new Group();
    this.catCushionRoot.visible = false;
    this.scene.add(this.catCushionRoot);

    this.catFishRoot = new Group();
    this.catFishRoot.visible = false;
    this.scene.add(this.catFishRoot);

    this.catLuckyRoot = new Group();
    this.catLuckyRoot.visible = false;
    this.scene.add(this.catLuckyRoot);

    // 3D Ashen-Witch (Elaina) bespoke performance props
    this.broomRoot = new Group();
    this.broomRoot.visible = false;
    this.scene.add(this.broomRoot);

    this.wandRoot = new Group();
    this.wandRoot.visible = false;
    this.scene.add(this.wandRoot);

    this.magicCircleRoot = new Group();
    this.magicCircleRoot.visible = false;
    this.scene.add(this.magicCircleRoot);

    this.teaCupRoot = new Group();
    this.teaCupRoot.visible = false;
    this.scene.add(this.teaCupRoot);

    // 3D DeepSeek Whale-Girl (大肥鱼娘) bespoke performance props
    this.riceBowlRoot = new Group();
    this.riceBowlRoot.visible = false;
    this.scene.add(this.riceBowlRoot);

    this.chopsticksRoot = new Group();
    this.chopsticksRoot.visible = false;
    this.scene.add(this.chopsticksRoot);

    this.thinkRingRoot = new Group();
    this.thinkRingRoot.visible = false;
    this.scene.add(this.thinkRingRoot);

    // Animated weights (0..1) for smooth spring-in / fade-out
    this.wStage = 0;
    this.wMic = 0;
    this.wGlow = 0;
    this.wBouquet = 0;
    this.wSteamer = 0;
    this.wCatYarn = 0;
    this.wCatBox = 0;
    this.wCatCushion = 0;
    this.wCatFish = 0;
    this.wCatLucky = 0;
    this.wBroom = 0;
    this.wWand = 0;
    this.wMagicCircle = 0;
    this.wTeaCup = 0;
    this.wRiceBowl = 0;
    this.wChopsticks = 0;
    this.wThinkRing = 0;
    this._stageAnimNodes = { notes: [], halo: null, beams: [] };
    this._steamPuffs = [];
    this._magicRings = [];
    this._teaSteamPuffs = [];
    this._riceSteamPuffs = [];
    this._thinkRings = [];
  }

  setPropsMap(map) {
    this.clear();
    if (map && typeof map === 'object') {
      this.propUrls = { ...map };
    }
    // Warm-preload available props quietly so first stage show has 0ms pop-in
    for (const key of Object.keys(this.propUrls)) {
      this._ensureLoaded(key);
    }
  }

  clear() {
    this._gen++;
    this.propUrls = {};
    this._loading.clear();
    for (const grp of [
      this.stageRoot,
      this.micRoot,
      this.glowLRoot,
      this.glowRRoot,
      this.bouquetRoot,
      this.steamerRoot,
      this.catYarnRoot,
      this.catBoxRoot,
      this.catCushionRoot,
      this.catFishRoot,
      this.catLuckyRoot,
      this.broomRoot,
      this.wandRoot,
      this.magicCircleRoot,
      this.teaCupRoot,
      this.riceBowlRoot,
      this.chopsticksRoot,
      this.thinkRingRoot,
    ]) {
      while (grp.children.length > 0) {
        const ch = grp.children[0];
        grp.remove(ch);
        disposeObjectTree(ch);
      }
      grp.visible = false;
    }
    for (const tpl of this._loaded.values()) {
      disposeObjectTree(tpl);
    }
    this._loaded.clear();
    this._stageAnimNodes = { notes: [], halo: null, beams: [] };
    this._steamPuffs = [];
    this._magicRings = [];
    this._teaSteamPuffs = [];
    this._riceSteamPuffs = [];
    this._thinkRings = [];
    this.wStage = 0;
    this.wMic = 0;
    this.wGlow = 0;
    this.wBouquet = 0;
    this.wSteamer = 0;
    this.wCatYarn = 0;
    this.wCatBox = 0;
    this.wCatCushion = 0;
    this.wCatFish = 0;
    this.wCatLucky = 0;
    this.wBroom = 0;
    this.wWand = 0;
    this.wMagicCircle = 0;
    this.wTeaCup = 0;
    this.wRiceBowl = 0;
    this.wChopsticks = 0;
    this.wThinkRing = 0;
  }

  _ensureLoaded(key) {
    const url = this.propUrls[key];
    if (!url || this._loaded.has(key) || this._loading.has(key)) return;
    this._loading.add(key);
    const gen = this._gen;
    this.loader.load(
      url,
      (gltf) => {
        this._loading.delete(key);
        if (gen !== this._gen || !gltf?.scene) {
          if (gltf?.scene) disposeObjectTree(gltf.scene);
          return;
        }
        const root = gltf.scene;
        this._loaded.set(key, root);
        this._mountLoadedProp(key, root);
      },
      undefined,
      () => {
        this._loading.delete(key);
      }
    );
  }

  _mountLoadedProp(key, root) {
    if (key === 'idol_stage') {
      this.stageRoot.add(root);
      this._stageAnimNodes = { notes: [], halo: null, beams: [] };
      root.traverse((obj) => {
        const n = String(obj.name || '');
        if (n.startsWith('StageNote_')) {
          obj.userData.baseY = obj.position.y;
          obj.userData.phase = this._stageAnimNodes.notes.length * 1.45;
          this._stageAnimNodes.notes.push(obj);
        } else if (n === 'Stage_FloatHaloLow') {
          obj.userData.baseY = obj.position.y;
          this._stageAnimNodes.halo = obj;
        } else if (n.startsWith('StageBeam_')) {
          this._stageAnimNodes.beams.push(obj);
        }
      });
    } else if (key === 'microphone') {
      this.micRoot.add(root);
    } else if (key === 'glowstick') {
      this.glowRRoot.add(root);
      this.glowLRoot.add(root.clone(true));
    } else if (key === 'bouquet') {
      this.bouquetRoot.add(root);
    } else if (key === 'baozi_steamer') {
      this.steamerRoot.add(root);
      this._steamPuffs = [];
      root.traverse((obj) => {
        if (String(obj.name || '').startsWith('SteamPuff_')) {
          obj.userData.baseY = obj.position.y;
          obj.userData.baseX = obj.position.x;
          obj.userData.phase = this._steamPuffs.length * 2.1;
          this._steamPuffs.push(obj);
        }
      });
    } else if (key === 'yarn_ball') {
      this.catYarnRoot.add(root);
    } else if (key === 'cat_box') {
      this.catBoxRoot.add(root);
    } else if (key === 'cat_cushion') {
      this.catCushionRoot.add(root);
    } else if (key === 'dried_fish') {
      this.catFishRoot.add(root);
    } else if (key === 'lucky_mat') {
      this.catLuckyRoot.add(root);
    } else if (key === 'witch_broom') {
      this.broomRoot.add(root);
    } else if (key === 'magic_wand') {
      this.wandRoot.add(root);
    } else if (key === 'magic_circle') {
      this.magicCircleRoot.add(root);
      this._magicRings = [];
      root.traverse((obj) => {
        const n = String(obj.name || '');
        if (n.startsWith('MagicRing_') || n.startsWith('MagicStar_')) {
          obj.userData.dir = this._magicRings.length % 2 === 0 ? 1 : -1;
          this._magicRings.push(obj);
        }
      });
    } else if (key === 'tea_cup') {
      this.teaCupRoot.add(root);
      this._teaSteamPuffs = [];
      root.traverse((obj) => {
        if (String(obj.name || '').startsWith('TeaSteam_')) {
          obj.userData.baseY = obj.position.y;
          obj.userData.baseX = obj.position.x;
          obj.userData.phase = this._teaSteamPuffs.length * 1.9;
          this._teaSteamPuffs.push(obj);
        }
      });
    } else if (key === 'rice_bowl_prop') {
      this.riceBowlRoot.add(root);
      this._riceSteamPuffs = [];
      root.traverse((obj) => {
        if (String(obj.name || '').startsWith('SteamPuff_')) {
          obj.userData.baseY = obj.position.y;
          obj.userData.baseX = obj.position.x;
          obj.userData.phase = this._riceSteamPuffs.length * 2.0;
          this._riceSteamPuffs.push(obj);
        }
      });
    } else if (key === 'chopsticks_prop') {
      this.chopsticksRoot.add(root);
    } else if (key === 'think_ring') {
      this.thinkRingRoot.add(root);
      this._thinkRings = [];
      root.traverse((obj) => {
        if (String(obj.name || '').startsWith('ThinkRing_')) {
          obj.userData.dir = this._thinkRings.length % 2 === 0 ? 1 : -1;
          obj.userData.baseY = obj.position.y;
          this._thinkRings.push(obj);
        }
      });
    }
  }

  update(dt, anim, vrm, activeAction, modelRoot, glbRoot = null) {
    const act = String(activeAction || '').toLowerCase();
    const mode = String(anim?.mode || '').toLowerCase();
    const wantStage = (act === 'sing' || act === 'idol_dance' || act === 'greet') && Boolean(this.propUrls.idol_stage);
    const wantMic = act === 'sing' && Boolean(this.propUrls.microphone);
    const wantGlow = act === 'idol_dance' && Boolean(this.propUrls.glowstick);
    const wantBouquet = act === 'greet' && Boolean(this.propUrls.bouquet);
    const wantSteamer = act === 'baozi' && Boolean(this.propUrls.baozi_steamer);

    const wantCatYarn = act === 'yarn_play' && Boolean(this.propUrls.yarn_ball);
    const wantCatBox = act === 'box_nap' && Boolean(this.propUrls.cat_box);
    const wantCatCushion = act === 'knead' && Boolean(this.propUrls.cat_cushion);
    const wantCatFish = mode === 'eat' && Boolean(this.propUrls.dried_fish);
    const wantCatLucky = act === 'beckon' && Boolean(this.propUrls.lucky_mat);

    const wantBroom = act === 'broom_ride' && Boolean(this.propUrls.witch_broom);
    const wantWand = act === 'magic_cast' && Boolean(this.propUrls.magic_wand);
    const wantMagicCircle =
      (act === 'magic_cast' || act === 'hat_bow' || act === 'broom_ride') &&
      Boolean(this.propUrls.magic_circle);
    const wantTeaCup = act === 'tea_sip' && Boolean(this.propUrls.tea_cup);
    const wantRiceBowl = act === 'eat_rice' && Boolean(this.propUrls.rice_bowl_prop);
    const wantChopsticks = act === 'eat_rice' && Boolean(this.propUrls.chopsticks_prop);
    const wantThinkRing = act === 'deep_think' && Boolean(this.propUrls.think_ring);

    this.wStage = damp(this.wStage, wantStage ? 1 : 0, wantStage ? 11 : 14, dt);
    this.wMic = damp(this.wMic, wantMic ? 1 : 0, wantMic ? 14 : 16, dt);
    this.wGlow = damp(this.wGlow, wantGlow ? 1 : 0, wantGlow ? 14 : 16, dt);
    this.wBouquet = damp(this.wBouquet, wantBouquet ? 1 : 0, wantBouquet ? 13 : 16, dt);
    this.wSteamer = damp(this.wSteamer, wantSteamer ? 1 : 0, wantSteamer ? 13 : 16, dt);
    this.wCatYarn = damp(this.wCatYarn, wantCatYarn ? 1 : 0, wantCatYarn ? 13 : 16, dt);
    this.wCatBox = damp(this.wCatBox, wantCatBox ? 1 : 0, wantCatBox ? 12 : 16, dt);
    this.wCatCushion = damp(this.wCatCushion, wantCatCushion ? 1 : 0, wantCatCushion ? 12 : 16, dt);
    this.wCatFish = damp(this.wCatFish, wantCatFish ? 1 : 0, wantCatFish ? 13 : 16, dt);
    this.wCatLucky = damp(this.wCatLucky, wantCatLucky ? 1 : 0, wantCatLucky ? 12 : 16, dt);
    this.wBroom = damp(this.wBroom, wantBroom ? 1 : 0, wantBroom ? 12 : 15, dt);
    this.wWand = damp(this.wWand, wantWand ? 1 : 0, wantWand ? 14 : 16, dt);
    this.wMagicCircle = damp(this.wMagicCircle, wantMagicCircle ? 1 : 0, wantMagicCircle ? 10 : 14, dt);
    this.wTeaCup = damp(this.wTeaCup, wantTeaCup ? 1 : 0, wantTeaCup ? 13 : 16, dt);
    this.wRiceBowl = damp(this.wRiceBowl, wantRiceBowl ? 1 : 0, wantRiceBowl ? 13 : 16, dt);
    this.wChopsticks = damp(this.wChopsticks, wantChopsticks ? 1 : 0, wantChopsticks ? 14 : 16, dt);
    this.wThinkRing = damp(this.wThinkRing, wantThinkRing ? 1 : 0, wantThinkRing ? 10 : 14, dt);

    const t = anim?.time || 0;
    const hum = vrm?.humanoid;
    const lHand = hum?.getNormalizedBoneNode('leftHand');
    const rHand = hum?.getNormalizedBoneNode('rightHand');

    // 1. Concert Stage Pedestal + Flowers + Floating Notes + Spotlights
    // Floor plane in scene space is y = 0.000 (right beneath the shoes where shadowMesh sits!)
    if (this.wStage > 0.015 && this.stageRoot.children.length > 0) {
      this.stageRoot.visible = true;
      const floorY = 0.002;
      // Gently rise from floor with crisp scale-in
      const s = 0.72 + 0.28 * this.wStage;
      this.stageRoot.position.set(0, floorY - (1 - this.wStage) * 0.06, 0);
      this.stageRoot.scale.set(s, s, s);
      // Animate floating musical notes & glowing ring!
      for (const note of this._stageAnimNodes.notes) {
        const ph = note.userData.phase || 0;
        note.position.y = (note.userData.baseY || 0.5) + Math.sin(t * 2.6 + ph) * 0.055;
        note.rotation.y = t * 1.1 + ph;
      }
      if (this._stageAnimNodes.halo) {
        this._stageAnimNodes.halo.rotation.y = t * 0.75;
        this._stageAnimNodes.halo.position.y =
          (this._stageAnimNodes.halo.userData.baseY || 0.14) + Math.sin(t * 2.0) * 0.018;
      }
      for (let i = 0; i < this._stageAnimNodes.beams.length; i++) {
        const b = this._stageAnimNodes.beams[i];
        b.rotation.z = (i === 0 ? -0.18 : 0.18) + Math.sin(t * 1.8 + i * 2.2) * 0.10;
      }
    } else {
      this.stageRoot.visible = false;
    }

    // 2. Handheld Wireless Microphone (attached to rightHand during `sing`)
    if (this.wMic > 0.015 && this.micRoot.children.length > 0 && rHand) {
      this.micRoot.visible = true;
      rHand.getWorldPosition(_vR);
      rHand.getWorldQuaternion(_qBone);
      // Slightly offset into palm grip and angle capsule neatly upward toward mouth
      this.micRoot.position.set(_vR.x + 0.015, _vR.y + 0.01, _vR.z + 0.025);
      _qOff.setFromAxisAngle(_vAxisX, 0.28);
      this.micRoot.quaternion.copy(_qOff);
      // Add subtle singing follow-through sway from hand orientation
      this.micRoot.rotation.z = clamp(-0.22 + Math.sin(t * 3.8) * 0.08, -0.45, 0.45);
      const s = 0.4 + 0.6 * this.wMic;
      this.micRoot.scale.set(s, s, s);
    } else {
      this.micRoot.visible = false;
    }

    // 3. Twin Concert Glowsticks (attached to BOTH hands during `idol_dance`)
    if (this.wGlow > 0.015 && this.glowRRoot.children.length > 0 && lHand && rHand) {
      const s = 0.4 + 0.6 * this.wGlow;
      lHand.getWorldPosition(_vL);
      rHand.getWorldPosition(_vR);
      this.glowLRoot.visible = true;
      this.glowRRoot.visible = true;
      this.glowLRoot.position.set(_vL.x + 0.01, _vL.y + 0.03, _vL.z + 0.035);
      this.glowRRoot.position.set(_vR.x - 0.01, _vR.y + 0.03, _vR.z + 0.035);
      this.glowLRoot.rotation.set(0.18, 0, -0.26 - Math.sin(t * 4.5) * 0.10);
      this.glowRRoot.rotation.set(0.18, 0, 0.26 + Math.sin(t * 4.5) * 0.10);
      this.glowLRoot.scale.set(s, s, s);
      this.glowRRoot.scale.set(s, s, s);
    } else {
      this.glowLRoot.visible = false;
      this.glowRRoot.visible = false;
    }

    // 4. Sculpted Rose Bouquet (cradled in leftHand during `greet`)
    if (this.wBouquet > 0.015 && this.bouquetRoot.children.length > 0 && lHand) {
      this.bouquetRoot.visible = true;
      lHand.getWorldPosition(_vL);
      this.bouquetRoot.position.set(_vL.x + 0.015, _vL.y + 0.015, _vL.z + 0.04);
      this.bouquetRoot.rotation.set(0.32, 0.12, -0.22);
      const s = 0.35 + 0.65 * this.wBouquet;
      this.bouquetRoot.scale.set(s, s, s);
    } else {
      this.bouquetRoot.visible = false;
    }

    // 5. Bamboo Xiaolongbao Steamer (held between BOTH hands during `baozi`)
    if (this.wSteamer > 0.015 && this.steamerRoot.children.length > 0 && lHand && rHand) {
      this.steamerRoot.visible = true;
      lHand.getWorldPosition(_vL);
      rHand.getWorldPosition(_vR);
      _vMid.copy(_vL).add(_vR).multiplyScalar(0.5);
      _vMid.y += 0.015;
      _vMid.z += 0.025;
      this.steamerRoot.position.copy(_vMid);
      this.steamerRoot.rotation.set(0.24, Math.sin(t * 2.2) * 0.08, 0);
      const s = 0.35 + 0.65 * this.wSteamer;
      this.steamerRoot.scale.set(s, s, s);
      for (const puff of this._steamPuffs) {
        const ph = puff.userData.phase || 0;
        const cyc = (t * 0.75 + ph) % 1.0;
        puff.position.y = (puff.userData.baseY || 0.08) + cyc * 0.11;
        puff.position.x = (puff.userData.baseX || 0) + Math.sin(t * 2.8 + ph) * 0.018;
        const ps = 0.75 + Math.sin(cyc * Math.PI) * 0.55;
        puff.scale.set(ps, ps, ps);
      }
    } else {
      this.steamerRoot.visible = false;
    }

    // 6. 3D Feline / Animal Props (scaled 1:1 with glbRoot & aligned with modelRoot yaw!)
    const gScale = glbRoot ? glbRoot.scale.x : 1.0;
    const gYaw = modelRoot ? modelRoot.rotation.y : 0.0;
    const sinY = Math.sin(gYaw);
    const cosY = Math.cos(gYaw);

    // 6A. Crimson Yarn Ball rolling & bouncing in front of paws during `yarn_play`
    if (this.wCatYarn > 0.015 && this.catYarnRoot.children.length > 0) {
      this.catYarnRoot.visible = true;
      const fwd = 0.42 * gScale;
      const sideRoll = Math.sin(t * 7.5) * 0.09 * gScale;
      const bounce = Math.abs(Math.sin(t * 7.5)) * 0.045 * gScale;
      this.catYarnRoot.position.set(
        sinY * fwd + cosY * sideRoll,
        0.002 + bounce,
        cosY * fwd - sinY * sideRoll
      );
      this.catYarnRoot.rotation.set(t * 3.8, gYaw, -Math.sin(t * 7.5) * 0.55);
      const s = gScale * (0.35 + 0.65 * this.wCatYarn);
      this.catYarnRoot.scale.set(s, s, s);
    } else {
      this.catYarnRoot.visible = false;
    }

    // 6B. Cozy Kraft Cardboard Cat Box around cat during `box_nap`
    if (this.wCatBox > 0.015 && this.catBoxRoot.children.length > 0) {
      this.catBoxRoot.visible = true;
      this.catBoxRoot.position.set(0, 0.002 - (1 - this.wCatBox) * 0.08, 0);
      this.catBoxRoot.rotation.set(0, gYaw, 0);
      const s = gScale * (0.65 + 0.35 * this.wCatBox);
      this.catBoxRoot.scale.set(s, s, s);
    } else {
      this.catBoxRoot.visible = false;
    }

    // 6C. Plump Quilted Cloud Cushion right under paws during `knead`
    if (this.wCatCushion > 0.015 && this.catCushionRoot.children.length > 0) {
      this.catCushionRoot.visible = true;
      const squish = 1.0 - Math.abs(Math.sin(t * 6.2)) * 0.06;
      this.catCushionRoot.position.set(0, 0.002, 0);
      this.catCushionRoot.rotation.set(0, gYaw, 0);
      const s = gScale * (0.60 + 0.40 * this.wCatCushion);
      this.catCushionRoot.scale.set(s, s * squish, s);
    } else {
      this.catCushionRoot.visible = false;
    }

    // 6D. Ceramic Cat Bowl + Golden Dried Fish right beneath muzzle during `eat`
    if (this.wCatFish > 0.015 && this.catFishRoot.children.length > 0) {
      this.catFishRoot.visible = true;
      const fwd = 0.36 * gScale;
      this.catFishRoot.position.set(sinY * fwd, 0.002, cosY * fwd);
      this.catFishRoot.rotation.set(0, gYaw, 0);
      const s = gScale * (0.45 + 0.55 * this.wCatFish);
      this.catFishRoot.scale.set(s, s, s);
    } else {
      this.catFishRoot.visible = false;
    }

    // 6E. Traditional Crimson & Gold Lucky Fortune Cat Mat during `beckon`
    if (this.wCatLucky > 0.015 && this.catLuckyRoot.children.length > 0) {
      this.catLuckyRoot.visible = true;
      this.catLuckyRoot.position.set(0, 0.002, 0);
      this.catLuckyRoot.rotation.set(0, gYaw, 0);
      const s = gScale * (0.65 + 0.35 * this.wCatLucky);
      this.catLuckyRoot.scale.set(s, s, s);
    } else {
      this.catLuckyRoot.visible = false;
    }

    // 7. Bespoke Ashen-Witch (Elaina) 3D Props
    const hipsNode = hum?.getNormalizedBoneNode('hips');

    // 7A. Carved Wooden Flying Witch Broom beneath Elaina during `broom_ride`
    if (this.wBroom > 0.015 && this.broomRoot.children.length > 0) {
      this.broomRoot.visible = true;
      let hy = 0.72;
      if (hipsNode) {
        hipsNode.getWorldPosition(_vMid);
        hy = _vMid.y - 0.14;
      }
      const hover = Math.sin(t * 2.8) * 0.032;
      this.broomRoot.position.set(0, hy + hover, 0.03);
      this.broomRoot.rotation.set(
        0.04 + Math.sin(t * 2.1) * 0.03,
        gYaw + Math.sin(t * 1.4) * 0.06,
        -0.14 + Math.sin(t * 2.8) * 0.04
      );
      const s = 0.45 + 0.55 * this.wBroom;
      this.broomRoot.scale.set(s, s, s);
    } else {
      this.broomRoot.visible = false;
    }

    // 7B. Ornate Starlight Magic Wand gripped in right hand during `magic_cast`
    if (this.wWand > 0.015 && this.wandRoot.children.length > 0 && rHand) {
      this.wandRoot.visible = true;
      rHand.getWorldPosition(_vR);
      this.wandRoot.position.set(_vR.x - 0.01, _vR.y + 0.02, _vR.z + 0.04);
      this.wandRoot.rotation.set(
        0.38 + Math.sin(t * 4.2) * 0.12,
        gYaw,
        -0.32 + Math.cos(t * 3.6) * 0.16
      );
      const s = 0.35 + 0.65 * this.wWand;
      this.wandRoot.scale.set(s, s, s);
    } else {
      this.wandRoot.visible = false;
    }

    // 7C. Glowing Rotating 3D Arcane Rune Magic Circle during `magic_cast`, `hat_bow`, `broom_ride`
    if (this.wMagicCircle > 0.015 && this.magicCircleRoot.children.length > 0) {
      this.magicCircleRoot.visible = true;
      const pulse = 1.0 + Math.sin(t * 3.4) * 0.04;
      const s = (0.55 + 0.45 * this.wMagicCircle) * pulse;
      this.magicCircleRoot.position.set(0, 0.025 + Math.sin(t * 2.2) * 0.012, 0);
      this.magicCircleRoot.rotation.set(0, t * 0.65, 0);
      this.magicCircleRoot.scale.set(s, s, s);
      for (const ring of this._magicRings) {
        const dir = ring.userData.dir || 1;
        ring.rotation.y = t * 0.9 * dir;
      }
    } else {
      this.magicCircleRoot.visible = false;
    }

    // 7D. Gold-Rimmed Travel Porcelain Teacup & Saucer + Animated Steam during `tea_sip`
    if (this.wTeaCup > 0.015 && this.teaCupRoot.children.length > 0 && rHand) {
      this.teaCupRoot.visible = true;
      rHand.getWorldPosition(_vR);
      this.teaCupRoot.position.set(_vR.x + 0.01, _vR.y + 0.02, _vR.z + 0.045);
      this.teaCupRoot.rotation.set(0.08 + Math.sin(t * 2.0) * 0.05, gYaw + 0.25, 0);
      const s = 0.40 + 0.60 * this.wTeaCup;
      this.teaCupRoot.scale.set(s, s, s);
      for (const puff of this._teaSteamPuffs) {
        const ph = puff.userData.phase || 0;
        const cyc = (t * 0.8 + ph) % 1.0;
        puff.position.y = (puff.userData.baseY || 0.06) + cyc * 0.095;
        puff.position.x = (puff.userData.baseX || 0) + Math.sin(t * 2.6 + ph) * 0.014;
        const ps = 0.65 + Math.sin(cyc * Math.PI) * 0.55;
        puff.scale.set(ps, ps, ps);
      }
    } else {
      this.teaCupRoot.visible = false;
    }

    // 8A. DeepSeek Whale-Girl Steaming Porcelain Rice Bowl (held in leftHand during `eat_rice`)
    if (this.wRiceBowl > 0.015 && this.riceBowlRoot.children.length > 0 && lHand) {
      this.riceBowlRoot.visible = true;
      lHand.getWorldPosition(_vL);
      const hasHandheldChopsticks = Boolean(this.propUrls.chopsticks_prop);
      if (hasHandheldChopsticks) {
        // Nestled directly inside sculpted left palm & fingers (zero floating gap!)
        this.riceBowlRoot.position.set(_vL.x + 0.004, _vL.y - 0.010, _vL.z + 0.012);
        this.riceBowlRoot.rotation.set(0.08, gYaw + 0.12, -0.05);
        const s = (0.40 + 0.60 * this.wRiceBowl) * 0.94;
        this.riceBowlRoot.scale.set(s, s, s);
      } else {
        this.riceBowlRoot.position.set(_vL.x - 0.015, _vL.y - 0.015, _vL.z + 0.055);
        this.riceBowlRoot.rotation.set(0.14, gYaw + 0.25 + Math.sin(t * 3.0) * 0.06, 0);
        const s = 0.40 + 0.60 * this.wRiceBowl;
        this.riceBowlRoot.scale.set(s, s, s);
      }
      for (const puff of this._riceSteamPuffs) {
        const ph = puff.userData.phase || 0;
        const cyc = (t * 0.85 + ph) % 1.0;
        puff.position.y = (puff.userData.baseY || 0.14) + cyc * 0.11;
        puff.position.x = (puff.userData.baseX || 0) + Math.sin(t * 3.0 + ph) * 0.016;
        const ps = 0.70 + Math.sin(cyc * Math.PI) * 0.55;
        puff.scale.set(ps, ps, ps);
      }
    } else {
      this.riceBowlRoot.visible = false;
    }

    // 8A2. Handheld Right-Hand Chopsticks + Rice Bite (gripped inside rightHand palm/thumb during `eat_rice`)
    if (this.wChopsticks > 0.015 && this.chopsticksRoot.children.length > 0 && rHand) {
      this.chopsticksRoot.visible = true;
      rHand.getWorldPosition(_vR);
      this.chopsticksRoot.position.set(_vR.x + 0.008, _vR.y + 0.004, _vR.z + 0.014);
      // Angle chopstick tips cleanly inward-upward toward the mouth/bowl centerline!
      this.chopsticksRoot.rotation.set(0.12, gYaw - 0.22, 0.28 + Math.sin(t * 3.2) * 0.08);
      const s = 0.45 + 0.55 * this.wChopsticks;
      this.chopsticksRoot.scale.set(s, s, s);
    } else {
      this.chopsticksRoot.visible = false;
    }

    // 8B. DeepSeek-R1 Holographic Neural Reasoning Rings during `deep_think`
    if (this.wThinkRing > 0.015 && this.thinkRingRoot.children.length > 0) {
      this.thinkRingRoot.visible = true;
      const pulse = 1.0 + Math.sin(t * 3.6) * 0.04;
      const s = (0.55 + 0.45 * this.wThinkRing) * pulse;
      this.thinkRingRoot.position.set(0, 0.02 + Math.sin(t * 2.2) * 0.018, 0);
      this.thinkRingRoot.scale.set(s, s, s);
      for (let i = 0; i < this._thinkRings.length; i++) {
        const ring = this._thinkRings[i];
        const dir = ring.userData.dir || 1;
        ring.rotation.y = t * (1.05 + i * 0.35) * dir;
        ring.position.y = (ring.userData.baseY || 0.95) + Math.sin(t * 2.4 + i) * 0.022;
      }
    } else {
      this.thinkRingRoot.visible = false;
    }
  }
}
