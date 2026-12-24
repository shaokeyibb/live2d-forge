import { CubismUserModel } from '@framework/model/cubismusermodel';
import { CubismModelSettingJson } from '@framework/cubismmodelsettingjson';
import { CubismMoc } from '@framework/model/cubismmoc';
import { CubismMatrix44 } from '@framework/math/cubismmatrix44';
import { CubismShaderManager_WebGL } from '@framework/rendering/cubismshader_webgl';
import { CubismMotion } from '@framework/motion/cubismmotion';
import { CubismExpressionMotion } from '@framework/motion/cubismexpressionmotion';
import { CubismEyeBlink } from '@framework/effect/cubismeyeblink';
import { BreathParameterData, CubismBreath } from '@framework/effect/cubismbreath';
import { CubismFramework } from '@framework/live2dcubismframework';
import { CubismIdHandle } from '@framework/id/cubismid';

declare const Live2DCubismCore: any;

export interface ParameterInfo {
  id: string;
  min: number;
  max: number;
  default: number;
  value: number;
}

export interface ModelInfo {
  model3: string;
  mocVersion: number;
  mocConsistent: boolean;
  canvas: { width: number; height: number; pixelsPerUnit: number; originX: number; originY: number };
  parameters: ParameterInfo[];
  parts: { id: string; opacity: number }[];
  drawableCount: number;
  textures: string[];
  /** Cubism 5.3 part offscreens (empty before Core 6). */
  offscreens: { ownerPart: string; blendMode: number; opacity: number; masks: number[]; constantFlags: number }[];
  hasPhysics: boolean;
  hasPose: boolean;
}

export interface DrawableInfo {
  id: string;
  visible: boolean;
  opacity: number;
  renderOrder: number;
  drawOrder: number;
  blendMode: number | null;
  constantFlags: number;
  masks: number[];
  vertexCount: number;
  /** [minX, minY, maxX, maxY] in canvas pixels (y down). */
  bbox: [number, number, number, number] | null;
  /** Vertex positions in canvas pixels, only when requested. */
  vertices?: number[];
  /** Triangle vertex indices, only when vertices are requested. */
  indices?: number[];
}

/** A rectangle in canvas pixels. */
export interface Region {
  x: number;
  y: number;
  width: number;
  height: number;
}

async function fetchBuffer(url: string): Promise<ArrayBuffer> {
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`${response.status} ${url}`);
  }
  return response.arrayBuffer();
}

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error(`cannot load texture ${url}`));
    image.src = url;
  });
}

/** What the live loop runs each frame, as a runtime such as VTube Studio would. */
export interface LiveOptions {
  idle: boolean;
  blink: boolean;
  breath: boolean;
  physics: boolean;
  /** Where to look, -1..1 each, or null to look ahead. */
  follow: [number, number] | null;
  /** Mouth opening 0..1 for the lip-sync parameters, or null for none. */
  mouth: number | null;
  /** Parameters held at a value, whatever else drives them. */
  pinned: Map<string, number>;
}

interface LiveExpression {
  on: boolean;
  weight: number;
  fadeIn: number;
  fadeOut: number;
  items: { index: number; value: number; blend: string }[];
}

/**
 * One loaded model, drawn through the official Cubism Web Framework renderer.
 */
export class ForgeModel extends CubismUserModel {
  info!: ModelInfo;
  private glTextures: WebGLTexture[] = [];
  private setting: CubismModelSettingJson | null = null;
  private home = '';
  private idleMotions: CubismMotion[] = [];
  private lipSyncIds: CubismIdHandle[] = [];
  private liveReady = false;
  private expressions = new Map<string, LiveExpression>();
  private motions = new Map<string, CubismMotion>();
  private playing: string | null = null;

  constructor(private readonly gl: WebGLRenderingContext | WebGL2RenderingContext) {
    super();
  }

  /** Loads a model3.json and everything it references; `url` is fetched as is. */
  async load(model3Url: string): Promise<ModelInfo> {
    const home = model3Url.substring(0, model3Url.lastIndexOf('/') + 1);
    const settingBuffer = await fetchBuffer(model3Url);
    const setting = new CubismModelSettingJson(settingBuffer, settingBuffer.byteLength);
    this.setting = setting;
    this.home = home;

    const mocBuffer = await fetchBuffer(home + setting.getModelFileName());
    const mocConsistent = CubismMoc.hasMocConsistency(mocBuffer);
    const mocVersion: number = Live2DCubismCore.Version.csmGetMocVersion(
      Live2DCubismCore.Moc.fromArrayBuffer(mocBuffer),
      mocBuffer,
    );
    this.loadModel(mocBuffer, false);
    if (this._model == null) {
      throw new Error('the moc3 could not be loaded');
    }

    const physicsFile = setting.getPhysicsFileName();
    if (physicsFile) {
      const buffer = await fetchBuffer(home + physicsFile);
      this.loadPhysics(buffer, buffer.byteLength);
    }
    const poseFile = setting.getPoseFileName();
    if (poseFile) {
      const buffer = await fetchBuffer(home + poseFile);
      this.loadPose(buffer, buffer.byteLength);
    }

    this.setupRenderer(this.gl.canvas.width, this.gl.canvas.height);

    const textures: string[] = [];
    for (let index = 0; index < setting.getTextureCount(); index++) {
      const file = setting.getTextureFileName(index);
      textures.push(file);
      const image = await loadImage(home + file);
      const texture = this.gl.createTexture()!;
      this.gl.bindTexture(this.gl.TEXTURE_2D, texture);
      this.gl.texParameteri(this.gl.TEXTURE_2D, this.gl.TEXTURE_MIN_FILTER, this.gl.LINEAR_MIPMAP_LINEAR);
      this.gl.texParameteri(this.gl.TEXTURE_2D, this.gl.TEXTURE_MAG_FILTER, this.gl.LINEAR);
      this.gl.pixelStorei(this.gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, 1);
      this.gl.texImage2D(this.gl.TEXTURE_2D, 0, this.gl.RGBA, this.gl.RGBA, this.gl.UNSIGNED_BYTE, image);
      this.gl.generateMipmap(this.gl.TEXTURE_2D);
      this.gl.bindTexture(this.gl.TEXTURE_2D, null);
      this.glTextures.push(texture);
      this.getRenderer().bindTexture(index, texture);
    }

    const core = this._model.getModel();
    const canvasInfo = core.canvasinfo;
    this.info = {
      model3: model3Url,
      mocVersion,
      mocConsistent,
      canvas: {
        width: canvasInfo.CanvasWidth,
        height: canvasInfo.CanvasHeight,
        pixelsPerUnit: canvasInfo.PixelsPerUnit,
        originX: canvasInfo.CanvasOriginX,
        originY: canvasInfo.CanvasOriginY,
      },
      parameters: this.parameters(),
      parts: Array.from(core.parts.ids as string[]).map((id, index) => ({ id, opacity: core.parts.opacities[index] })),
      drawableCount: core.drawables.count,
      textures,
      offscreens: core.offscreens
        ? Array.from({ length: core.offscreens.count }, (_, index) => ({
            ownerPart: core.parts.ids[core.offscreens.ownerIndices[index]],
            blendMode: core.offscreens.blendModes[index],
            opacity: core.offscreens.opacities[index],
            masks: Array.from(core.offscreens.masks[index] as Int32Array),
            constantFlags: core.offscreens.constantFlags[index],
          }))
        : [],
      hasPhysics: this._physics != null,
      hasPose: this._pose != null,
    };
    this.resetParameters();
    return this.info;
  }

  /**
   * (Re)creates the renderer for a render-target size.  Cubism 5.3 offscreen surfaces are sized at
   * creation, so a size change needs a fresh renderer rather than setRenderTargetSize alone.
   */
  private setupRenderer(width: number, height: number): void {
    this.createRenderer(width, height);
    this.getRenderer().startUp(this.gl);
    this.getRenderer().loadShaders('/shaders/');
    this.getRenderer().setIsPremultipliedAlpha(true);
    this.glTextures.forEach((texture, index) => this.getRenderer().bindTexture(index, texture));
    this.rendererSize = [width, height];
  }

  private rendererSize: [number, number] = [0, 0];

  parameters(): ParameterInfo[] {
    const core = this._model.getModel();
    const parameters = core.parameters;
    return Array.from(parameters.ids as string[]).map((id, index) => ({
      id,
      min: parameters.minimumValues[index],
      max: parameters.maximumValues[index],
      default: parameters.defaultValues[index],
      value: parameters.values[index],
    }));
  }

  /** Puts every parameter back to its default and every part to full opacity. */
  resetParameters(): void {
    const parameters = this._model.getModel().parameters;
    for (let index = 0; index < parameters.count; index++) {
      this._model.setParameterValueByIndex(index, parameters.defaultValues[index]);
    }
    this._model.saveParameters();
    this._model.update();
  }

  /** Sets parameters by id; unknown ids are returned. */
  setParameters(values: Record<string, number>): string[] {
    const core = this._model.getModel();
    const ids = Array.from(core.parameters.ids as string[]);
    const unknown: string[] = [];
    for (const [id, value] of Object.entries(values)) {
      const index = ids.indexOf(id);
      if (index < 0) {
        unknown.push(id);
        continue;
      }
      this._model.setParameterValueByIndex(index, value);
    }
    this._model.saveParameters();
    this._model.update();
    return unknown;
  }

  /**
   * Applies an expression (fully faded in) and/or samples a motion at `motionTime` seconds, on top of the
   * current parameters.  Fades are disabled so a sample is deterministic.  URLs are fetched as is.
   */
  async applyMotionState(expressionUrl: string | null, motionUrl: string | null, motionTime: number): Promise<void> {
    this._model.loadParameters();
    if (motionUrl) {
      const buffer = await fetchBuffer(motionUrl);
      const motion = CubismMotion.create(buffer, buffer.byteLength);
      if (motion == null) {
        throw new Error(`cannot parse motion ${motionUrl}`);
      }
      // Eye-blink and lip-sync effect curves bind to these lists; empty lists leave them unbound.
      motion.setEffectIds([], []);
      motion.setFadeInTime(0);
      motion.setFadeOutTime(0);
      this._motionManager.stopAllMotions();
      this._motionManager.startMotionPriority(motion, true, 3);
      this._motionManager.updateMotion(this._model, 0);
      this._motionManager.updateMotion(this._model, Math.max(0, motionTime));
    }
    if (expressionUrl) {
      const buffer = await fetchBuffer(expressionUrl);
      const expression = CubismExpressionMotion.create(buffer, buffer.byteLength);
      expression.setFadeInTime(0);
      this._expressionManager.stopAllMotions();
      this._expressionManager.startMotion(expression, true);
      this._expressionManager.updateMotion(this._model, 0);
      this._expressionManager.updateMotion(this._model, 1);
    }
    this._model.saveParameters();
    this._model.update();
  }

  /**
   * Prepares the live loop the way the official sample app does: auto blink from the EyeBlink group,
   * breath, the Idle motion group (looped), lip-sync ids from the LipSync group.
   */
  async prepareLive(): Promise<void> {
    if (this.liveReady || this.setting == null) {
      return;
    }
    const setting = this.setting;
    const ids = CubismFramework.getIdManager();
    if (setting.getEyeBlinkParameterCount() > 0) {
      this._eyeBlink = CubismEyeBlink.create(setting);
    }
    this._breath = CubismBreath.create();
    this._breath.setParameters([
      new BreathParameterData(ids.getId('ParamAngleX'), 0, 15, 6.5345, 0.5),
      new BreathParameterData(ids.getId('ParamAngleY'), 0, 8, 3.5345, 0.5),
      new BreathParameterData(ids.getId('ParamAngleZ'), 0, 10, 5.5345, 0.5),
      new BreathParameterData(ids.getId('ParamBodyAngleX'), 0, 4, 15.5345, 0.5),
      new BreathParameterData(ids.getId('ParamBreath'), 0.5, 0.5, 3.2345, 1),
    ]);
    for (let index = 0; index < setting.getLipSyncParameterCount(); index++) {
      this.lipSyncIds.push(setting.getLipSyncParameterId(index));
    }
    for (let index = 0; index < setting.getMotionCount('Idle'); index++) {
      const buffer = await fetchBuffer(this.home + setting.getMotionFileName('Idle', index));
      const motion = CubismMotion.create(buffer, buffer.byteLength);
      if (motion != null) {
        motion.setEffectIds([], []);
        motion.setFadeInTime(setting.getMotionFadeInTimeValue('Idle', index) >= 0 ? setting.getMotionFadeInTimeValue('Idle', index) : 0.5);
        motion.setFadeOutTime(setting.getMotionFadeOutTimeValue('Idle', index) >= 0 ? setting.getMotionFadeOutTimeValue('Idle', index) : 0.5);
        this.idleMotions.push(motion);
      }
    }
    this.liveReady = true;
  }

  /** Turns an exp3.json on or off; several can be on, and each fades by its own times. */
  async toggleExpression(url: string, on: boolean): Promise<void> {
    let entry = this.expressions.get(url);
    if (!entry) {
      const data = JSON.parse(new TextDecoder().decode(await fetchBuffer(url)));
      const ids = Array.from(this._model.getModel().parameters.ids as string[]);
      entry = this.expressions.get(url) ?? {
        on, weight: 0, fadeIn: data.FadeInTime ?? 0.5, fadeOut: data.FadeOutTime ?? 0.5,
        items: (data.Parameters ?? [])
          .map((p: { Id: string; Value: number; Blend?: string }) => ({ index: ids.indexOf(p.Id), value: p.Value, blend: p.Blend ?? 'Add' }))
          .filter((p: { index: number }) => p.index >= 0),
      };
      this.expressions.set(url, entry);
    }
    entry.on = on;
  }

  /** Plays a motion3.json over the idle motion, which returns when it ends. */
  async playMotion(url: string, loop: boolean): Promise<void> {
    let motion = this.motions.get(url);
    if (!motion) {
      const buffer = await fetchBuffer(url);
      motion = CubismMotion.create(buffer, buffer.byteLength);
      if (motion == null) throw new Error(`cannot parse motion ${url}`);
      motion.setEffectIds([], []);
      this.motions.set(url, motion);
    }
    motion.setLoop(loop);
    this._motionManager.startMotionPriority(motion, false, 3);
    this.playing = url;
  }

  stopMotion(): void {
    this._motionManager.stopAllMotions();
    this.playing = null;
  }

  /** The motion playing now, by url; null for none or an idle one. */
  get playingMotion(): string | null {
    return this.playing;
  }

  /** One live frame (the official sample's update order): motion, blink, expressions, follow, breath, physics, lip sync, pose. */
  liveUpdate(seconds: number, options: LiveOptions): void {
    const model = this._model;
    model.loadParameters();
    if (this.playing && this._motionManager.isFinished()) {
      this.playing = null;
    }
    if (!this.playing && !options.idle && !this._motionManager.isFinished()) {
      this._motionManager.stopAllMotions();
    }
    if (!this.playing && options.idle && this.idleMotions.length > 0 && this._motionManager.isFinished()) {
      this._motionManager.startMotionPriority(this.idleMotions[Math.floor(Math.random() * this.idleMotions.length)], false, 1);
    }
    // What no motion drives any more eases back to its default instead of keeping the last frame.
    const parameters = model.getModel().parameters;
    const back = 1 - Math.exp(-seconds / 0.2);
    for (let index = 0; index < parameters.count; index++) {
      const value = model.getParameterValueByIndex(index);
      model.setParameterValueByIndex(index, value + (parameters.defaultValues[index] - value) * back);
    }
    if (!this._motionManager.isFinished()) {
      this._motionManager.updateMotion(model, seconds);
    }
    model.saveParameters();
    if (options.blink && this._eyeBlink != null && !this.playing) {
      this._eyeBlink.updateParameters(model, seconds);
    }
    for (const [url, e] of this.expressions) {
      e.weight = Math.max(0, Math.min(1, e.weight + (e.on ? seconds / Math.max(e.fadeIn, 1e-3) : -seconds / Math.max(e.fadeOut, 1e-3))));
      if (!e.on && e.weight === 0) {
        this.expressions.delete(url);
        continue;
      }
      const w = 0.5 - 0.5 * Math.cos(Math.PI * e.weight);
      for (const { index, value, blend } of e.items) {
        const now = model.getParameterValueByIndex(index);
        model.setParameterValueByIndex(index, blend === 'Multiply' ? now * (1 + (value - 1) * w) : blend === 'Overwrite' ? now + (value - now) * w : now + value * w);
      }
    }
    const ids = CubismFramework.getIdManager();
    if (options.follow) {
      const [x, y] = options.follow;
      model.addParameterValueById(ids.getId('ParamAngleX'), x * 30);
      model.addParameterValueById(ids.getId('ParamAngleY'), y * 30);
      model.addParameterValueById(ids.getId('ParamAngleZ'), x * y * -30);
      model.addParameterValueById(ids.getId('ParamBodyAngleX'), x * 10);
      model.addParameterValueById(ids.getId('ParamEyeBallX'), x);
      model.addParameterValueById(ids.getId('ParamEyeBallY'), y);
    }
    if (options.breath && this._breath != null) {
      this._breath.updateParameters(model, seconds);
    }
    const names = parameters.ids as string[];
    const pin = () => {
      for (let index = 0; options.pinned.size > 0 && index < names.length; index++) {
        const value = options.pinned.get(names[index]);
        if (value !== undefined) model.setParameterValueByIndex(index, value);
      }
    };
    pin();
    if (options.physics && this._physics != null) {
      this._physics.evaluate(model, seconds);
    }
    if (options.mouth != null) {
      for (const id of this.lipSyncIds) {
        model.addParameterValueById(id, options.mouth, 0.8);
      }
    }
    pin(); // physics and lip sync may have written to it
    this._pose?.updateParameters(model, seconds);
    model.update();
  }

  /** Canvas-pixel views of the whole figure, the upper body and the head, found from what the eyelids move. */
  shots(): { full: Region; upper: Region; head: Region } {
    const { width, height } = this.info.canvas;
    this.resetParameters();
    const seen = this.drawables(false).filter((d) => d.bbox && d.visible && d.opacity > 0.01);
    const union = (boxes: number[][]) => [Math.min(...boxes.map((b) => b[0])), Math.min(...boxes.map((b) => b[1])), Math.max(...boxes.map((b) => b[2])), Math.max(...boxes.map((b) => b[3]))];
    const [x0, y0, x1, y1] = seen.length ? union(seen.map((d) => d.bbox!)) : [0, 0, width, height];
    const margin = (y1 - y0) * 0.03;
    const full = { x: x0 - margin, y: y0 - margin, width: x1 - x0 + 2 * margin, height: y1 - y0 + 2 * margin };
    const rest = new Map(seen.map((d) => [d.id, d.bbox!]));
    // Each eye is the median of what its lid moves: one stray part that follows the lid must not shift the view.
    const median = (values: number[]) => values.sort((a, b) => a - b)[values.length >> 1];
    const eye = (side: string): [number, number] | null => {
      const lid = this.info.parameters.find((p) => new RegExp(`^Param_?Eye_?${side}_?Open$`, 'i').test(p.id));
      if (!lid) return null;
      this.resetParameters();
      this.setParameters({ [lid.id]: lid.min });
      const moved = this.drawables(false)
        .filter((d) => d.bbox && rest.has(d.id) && d.bbox.some((v, k) => Math.abs(v - rest.get(d.id)![k]) > 1))
        .map((d) => rest.get(d.id)!);
      return moved.length ? [median(moved.map((b) => (b[0] + b[2]) / 2)), median(moved.map((b) => (b[1] + b[3]) / 2))] : null;
    };
    const [left, right] = [eye('L'), eye('R')];
    this.resetParameters();
    // Without two eyes to go by, take the head to be the top fifth of the figure.
    let [cx, cy, span] = [(x0 + x1) / 2, y0 + (y1 - y0) * 0.11, (y1 - y0) * 0.08];
    if (left && right && Math.abs(left[0] - right[0]) > 1) {
      [cx, cy, span] = [(left[0] + right[0]) / 2, (left[1] + right[1]) / 2, Math.abs(left[0] - right[0]) * 1.65];
    }
    const top = Math.max(cy - 1.45 * span, full.y);
    return {
      full,
      upper: { x: cx - 2 * span, y: top, width: 4 * span, height: Math.min(4.2 * span, full.y + full.height - top) },
      head: { x: cx - 1.25 * span, y: top, width: 2.5 * span, height: 2.5 * span },
    };
  }

  /**
   * One recorded frame of a parameter trace: the trace's values become the frame's inputs (saved, as a
   * tracker's would be), then physics and pose advance by `seconds` from their state at the last frame.
   * Parameters the trace omits stay at their default.
   */
  traceStep(values: Record<string, number>, seconds: number, physics: boolean): void {
    const model = this._model;
    const core = model.getModel();
    const ids = Array.from(core.parameters.ids as string[]);
    for (let index = 0; index < ids.length; index++) {
      const value = values[ids[index]];
      model.setParameterValueByIndex(index, value === undefined ? core.parameters.defaultValues[index] : value);
    }
    model.saveParameters();
    if (physics && this._physics != null) {
      this._physics.evaluate(model, seconds);
    }
    this._pose?.updateParameters(model, seconds);
    model.update();
  }

  /**
   * Compares every triangle's area at each pose with its area at rest: zero (degenerate), flipped, or
   * collapsed below 1 %. Reports only drawables with a problem.
   */
  geometry(poses: Record<string, number>[]): { drawable: string; nonFinite: boolean; zero: number; flipped: number; collapsed: number; triangles: number }[][] {
    const drawables = this._model.getModel().drawables;
    // Canvas pixels, in double precision, as drawables() reports them.
    const { PixelsPerUnit: ppu, CanvasOriginX: originX, CanvasOriginY: originY } = this._model.getModel().canvasinfo;
    const areas = (index: number): number[] => {
      const p: Float32Array = drawables.vertexPositions[index];
      const t: Uint16Array = drawables.indices[index];
      const x = (v: number) => p[v * 2] * ppu + originX;
      const y = (v: number) => originY - p[v * 2 + 1] * ppu;
      const out: number[] = [];
      for (let k = 0; k < t.length; k += 3) {
        const [a, b, c] = [t[k], t[k + 1], t[k + 2]];
        out.push(0.5 * ((x(b) - x(a)) * (y(c) - y(a)) - (x(c) - x(a)) * (y(b) - y(a))));
      }
      return out;
    };
    this.resetParameters();
    const rest: number[][] = [];
    for (let index = 0; index < drawables.count; index++) rest.push(areas(index));
    return poses.map((pose) => {
      this.resetParameters();
      this.setParameters(pose);
      const found = [];
      for (let index = 0; index < drawables.count; index++) {
        const entry = { drawable: drawables.ids[index] as string, nonFinite: false, zero: 0, flipped: 0, collapsed: 0, triangles: 0 };
        if (!drawables.vertexPositions[index].every(Number.isFinite)) {
          found.push({ ...entry, nonFinite: true });
          continue;
        }
        const now = areas(index);
        rest[index].forEach((base, k) => {
          if (Math.abs(base) <= 1e-9) return;
          entry.triangles++;
          const ratio = now[k] / base;
          if (Math.abs(ratio) < 1e-6) entry.zero++;
          else if (ratio < 0) entry.flipped++;
          else if (ratio < 0.01) entry.collapsed++;
        });
        if (entry.zero || entry.flipped || entry.collapsed) found.push(entry);
      }
      return found;
    });
  }

  /** Clears physics state (pendulums back at rest) before a recording. */
  resetPhysics(): void {
    this._physics?.initialize();
  }

  /** Settles pose3 part groups (which variant of each group shows) without advancing physics. */
  settlePose(): void {
    if (this._pose == null) {
      return;
    }
    this._pose.updateParameters(this._model, 10);
    this._model.update();
  }

  /**
   * Advances physics and pose for `seconds` at 60 Hz with the current parameters held fixed.
   * Parameters the physics drives are overwritten by the simulation, as in any runtime.
   */
  simulate(seconds: number): void {
    const step = 1 / 60;
    const steps = Math.max(1, Math.round(seconds / step));
    for (let index = 0; index < steps; index++) {
      this._model.loadParameters();
      this._physics?.evaluate(this._model, step);
      this._pose?.updateParameters(this._model, step);
      this._model.update();
    }
  }

  /** The drawables' state after the last update, in canvas pixels. */
  drawables(includeVertices: boolean): DrawableInfo[] {
    const core = this._model.getModel();
    const drawables = core.drawables;
    const { PixelsPerUnit: ppu, CanvasOriginX: originX, CanvasOriginY: originY } = core.canvasinfo;
    // Core 6 (Cubism 5.3) moved render orders from drawables to the model, shared with offscreens.
    const renderOrders: Int32Array = typeof core.getRenderOrders === 'function' ? core.getRenderOrders() : drawables.renderOrders;
    const result: DrawableInfo[] = [];
    for (let index = 0; index < drawables.count; index++) {
      const positions: Float32Array = drawables.vertexPositions[index];
      const canvasPositions: number[] = [];
      let minX = Infinity;
      let minY = Infinity;
      let maxX = -Infinity;
      let maxY = -Infinity;
      for (let offset = 0; offset < positions.length; offset += 2) {
        const x = positions[offset] * ppu + originX;
        const y = originY - positions[offset + 1] * ppu;
        minX = Math.min(minX, x);
        minY = Math.min(minY, y);
        maxX = Math.max(maxX, x);
        maxY = Math.max(maxY, y);
        if (includeVertices) {
          canvasPositions.push(x, y);
        }
      }
      const flags = drawables.dynamicFlags[index];
      const info: DrawableInfo = {
        id: drawables.ids[index],
        visible: Live2DCubismCore.Utils.hasIsVisibleBit(flags),
        opacity: drawables.opacities[index],
        renderOrder: renderOrders[index],
        drawOrder: drawables.drawOrders[index],
        blendMode: drawables.blendModes ? drawables.blendModes[index] : null,
        constantFlags: drawables.constantFlags[index],
        masks: Array.from(drawables.masks[index] as Int32Array),
        vertexCount: drawables.vertexCounts[index],
        bbox: positions.length > 0 ? [minX, minY, maxX, maxY] : null,
      };
      if (includeVertices) {
        info.vertices = canvasPositions;
        info.indices = Array.from(drawables.indices[index] as Uint16Array);
      }
      result.push(info);
    }
    return result;
  }

  private shadersReady(): boolean {
    return CubismShaderManager_WebGL.getInstance().getShader(this.gl)._isShaderLoaded === true;
  }

  /**
   * Draws the model into the current canvas, framing `region` (canvas pixels, y down).  The region is
   * widened to the canvas aspect ratio around its centre.  Resolves once the shaders are loaded.
   */
  async draw(region: Region | null, background: [number, number, number, number]): Promise<void> {
    const gl = this.gl;
    const canvas = gl.canvas as HTMLCanvasElement;
    const { width: canvasWidth, height: canvasHeight, pixelsPerUnit: ppu, originX, originY } = this.info.canvas;

    let frame = region ?? { x: 0, y: 0, width: canvasWidth, height: canvasHeight };
    const viewAspect = canvas.width / canvas.height;
    const centerX = frame.x + frame.width / 2;
    const centerY = frame.y + frame.height / 2;
    let frameWidth = frame.width;
    let frameHeight = frame.height;
    if (frameWidth / frameHeight > viewAspect) {
      frameHeight = frameWidth / viewAspect;
    } else {
      frameWidth = frameHeight * viewAspect;
    }
    frame = { x: centerX - frameWidth / 2, y: centerY - frameHeight / 2, width: frameWidth, height: frameHeight };

    // Model units -> canvas pixels: px = u * ppu + originX, py = originY - v * ppu.
    // Canvas pixels -> clip space over the frame: cx = (px - centerX) * 2 / w, cy = (centerY - py) * 2 / h.
    const matrix = new CubismMatrix44();
    const values = new Float32Array(16);
    values[0] = (ppu * 2) / frameWidth;
    values[5] = (ppu * 2) / frameHeight;
    values[10] = 1;
    values[15] = 1;
    values[12] = ((originX - centerX) * 2) / frameWidth;
    values[13] = ((centerY - originY) * 2) / frameHeight;
    matrix.setMatrix(values);

    if (this.rendererSize[0] !== canvas.width || this.rendererSize[1] !== canvas.height) {
      this.setupRenderer(canvas.width, canvas.height);
    }
    for (let attempt = 0; attempt < 200; attempt++) {
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.clearColor(background[0], background[1], background[2], background[3]);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      this.getRenderer().setMvpMatrix(matrix);
      this.getRenderer().setRenderState(null as unknown as WebGLFramebuffer, [0, 0, canvas.width, canvas.height]);
      this.getRenderer().drawModel('/shaders/');
      if (this.shadersReady()) {
        // Draw once more now that every shader is compiled, so the frame is complete.  The clear color is
        // set again: the framework's mask pass leaves it at white.
        gl.bindFramebuffer(gl.FRAMEBUFFER, null);
        gl.viewport(0, 0, canvas.width, canvas.height);
        gl.clearColor(background[0], background[1], background[2], background[3]);
        gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        this.getRenderer().drawModel('/shaders/');
        return;
      }
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    throw new Error('shaders did not load');
  }

  dispose(): void {
    for (const texture of this.glTextures) {
      this.gl.deleteTexture(texture);
    }
    this.glTextures = [];
    this.release();
  }
}
