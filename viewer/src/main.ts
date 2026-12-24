import { CubismFramework, LogLevel, Option } from '@framework/live2dcubismframework';
import { DrawableInfo, ForgeModel, ModelInfo, Region } from './forgemodel';

declare const Live2DCubismCore: any;

export interface RenderOptions {
  width?: number;
  height?: number;
  /** Canvas-pixel rectangle to frame; the whole model canvas when omitted. */
  region?: Region | null;
  /** RGBA in 0..1; transparent by default. */
  background?: [number, number, number, number];
  /** Reset every parameter to its default before applying `parameters`. */
  reset?: boolean;
  parameters?: Record<string, number>;
  /** exp3.json to apply (path), fully faded in. */
  expression?: string | null;
  /** motion3.json to sample (path) at `motionTime` seconds. */
  motion?: string | null;
  motionTime?: number;
  /** Seconds of physics/pose simulation to run after setting parameters (0 = none). */
  simulate?: number;
}

const canvas = document.getElementById('canvas') as HTMLCanvasElement;
let model: ForgeModel | null = null;
let modelPath = '';

if (typeof Live2DCubismCore === 'undefined') {
  throw new Error('Live2DCubismCore is not loaded');
}

const option = new Option();
option.logFunction = (message: string) => console.log(message);
option.loggingLevel = LogLevel.LogLevel_Warning;
CubismFramework.startUp(option);
CubismFramework.initialize();

const gl = canvas.getContext('webgl2', { alpha: true, premultipliedAlpha: true, preserveDrawingBuffer: true }) as WebGL2RenderingContext;
if (!gl) {
  throw new Error('WebGL2 is not available');
}

const query = new URLSearchParams(location.search);

/** The page's server gives out local files only under the token it put in this page's address. */
function toUrl(path: string): string {
  if (/^https?:\/\//.test(path) || path.startsWith('/fs/')) {
    return path;
  }
  return `/fs/${query.get('token')}/` + path.replace(/^\//, '').replace(/\\/g, '/').split('/').map(encodeURIComponent).join('/');
}

async function load(path: string): Promise<ModelInfo> {
  model?.dispose();
  model = null;
  const loaded = new ForgeModel(gl);
  const info = await loaded.load(toUrl(path));
  model = loaded;
  modelPath = path;
  return info;
}

function requireModel(): ForgeModel {
  if (model == null) {
    throw new Error('no model loaded');
  }
  return model;
}

async function render(options: RenderOptions = {}): Promise<string> {
  const current = requireModel();
  canvas.width = options.width ?? 1024;
  canvas.height = options.height ?? 1024;
  if (options.reset) {
    current.resetParameters();
    current.resetPhysics(); // the same call gives the same picture, whatever ran before
  }
  if (options.parameters) {
    const unknown = current.setParameters(options.parameters);
    if (unknown.length > 0) {
      throw new Error(`unknown parameters: ${unknown.join(', ')}`);
    }
  }
  if (options.expression || options.motion) {
    await current.applyMotionState(options.expression ? toUrl(options.expression) : null, options.motion ? toUrl(options.motion) : null, options.motionTime ?? 0);
  }
  if (options.simulate && options.simulate > 0) {
    current.simulate(options.simulate);
  }
  current.settlePose();
  await current.draw(options.region ?? null, options.background ?? [0, 0, 0, 0]);
  return canvas.toDataURL('image/png');
}

/** The automation surface used by forge through a headless browser. */
const forge = {
  ready: true,
  load,
  shots: () => requireModel().shots(),
  info: (): ModelInfo => requireModel().info,
  parameters: () => requireModel().parameters(),
  setParameters: (values: Record<string, number>): string[] => requireModel().setParameters(values),
  resetParameters: (): void => requireModel().resetParameters(),
  simulate: (seconds: number): void => requireModel().simulate(seconds),
  /** The drawables at a pose, from rest. */
  drawablesAt: (parameters: Record<string, number>, simulate = 0, includeVertices = false): DrawableInfo[] => {
    const current = requireModel();
    current.resetParameters();
    current.resetPhysics();
    const unknown = current.setParameters(parameters);
    if (unknown.length > 0) throw new Error(`unknown parameters: ${unknown.join(', ')}`);
    if (simulate > 0) current.simulate(simulate);
    return current.drawables(includeVertices);
  },
  /** Per pose, the drawables whose triangles break against the rest pose (see ForgeModel.geometry). */
  geometry: (poses: Record<string, number>[]) => requireModel().geometry(poses),
  /** The values `ids` take in every frame of a trace once physics has run; null for ids the model lacks. */
  simulateTrace: (options: { frames: Record<string, number>[]; fps: number; ids: string[]; warmup?: number }): (number | null)[][] => {
    const current = requireModel();
    current.resetParameters();
    current.resetPhysics();
    const first = options.frames[0] ?? {};
    for (let t = 0; t < (options.warmup ?? 2); t += 1 / 60) current.traceStep(first, 1 / 60, true);
    return options.frames.map((values) => {
      current.traceStep(values, 1 / options.fps, true);
      const now = new Map(current.parameters().map((p) => [p.id, p.value]));
      return options.ids.map((id) => now.get(id) ?? null);
    });
  },
  drawables: (includeVertices = false): DrawableInfo[] => requireModel().drawables(includeVertices),
  render,
  /**
   * Physics stress run: drives parameters with sines for `driveSeconds`, then holds them at default for
   * `settleSeconds`, at 60 Hz.  Returns, per parameter the physics moves, its range during the drive,
   * its range over the final 0.5 s (settling), and non-finite or out-of-range samples.
   */
  physicsRun: (drive: Record<string, { amplitude: number; period: number }>, driveSeconds = 4, settleSeconds = 4) => {
    const model = requireModel();
    const parameters = model.parameters();
    model.resetParameters();
    model.resetPhysics();
    const step = 1 / 60;
    const total = Math.round((driveSeconds + settleSeconds) / step);
    const series: Record<string, number[]> = {};
    for (const parameter of parameters) series[parameter.id] = [];
    for (let frame = 0; frame < total; frame++) {
      const time = frame * step;
      const values: Record<string, number> = {};
      for (const [id, spec] of Object.entries(drive)) {
        values[id] = time < driveSeconds ? spec.amplitude * Math.sin((2 * Math.PI * time) / spec.period) : 0;
      }
      model.setParameters(values);
      model.simulate(step);
      for (const parameter of model.parameters()) series[parameter.id].push(parameter.value);
    }
    const driveFrames = Math.round(driveSeconds / step);
    const tail = Math.round(0.5 / step);
    const report: Record<string, unknown> = {};
    for (const parameter of parameters) {
      if (parameter.id in drive) continue;
      const values = series[parameter.id];
      const min = Math.min(...values), max = Math.max(...values);
      if (max - min < 1e-4) continue;
      const driving = values.slice(0, driveFrames), end = values.slice(values.length - tail);
      report[parameter.id] = {
        driveRange: [Math.min(...driving), Math.max(...driving)],
        endRange: Math.max(...end) - Math.min(...end),
        endValue: end[end.length - 1],
        nonFinite: values.filter((v) => !Number.isFinite(v)).length,
        outOfRange: values.filter((v) => v < parameter.min - 1e-6 || v > parameter.max + 1e-6).length,
        range: [parameter.min, parameter.max],
      };
    }
    model.resetParameters();
    return report;
  },
  /** Raw Core drawable data for diagnosis: UV range, index range vs vertex count, mask counts. */
  inspectDrawables: () => {
    const core = (requireModel().getModel() as any).getModel();
    const d = core.drawables;
    const out = [];
    for (let i = 0; i < d.count; i++) {
      const uv: Float32Array = d.vertexUvs[i];
      const idx: Uint16Array = d.indices[i];
      let umin = Infinity, umax = -Infinity, vmin = Infinity, vmax = -Infinity, imax = -1;
      for (let k = 0; k < uv.length; k += 2) { umin = Math.min(umin, uv[k]); umax = Math.max(umax, uv[k]); vmin = Math.min(vmin, uv[k + 1]); vmax = Math.max(vmax, uv[k + 1]); }
      for (let k = 0; k < idx.length; k++) imax = Math.max(imax, idx[k]);
      out.push({ id: d.ids[i], vertices: d.vertexCounts[i], indices: idx.length, maxIndex: imax, uv: [umin, umax, vmin, vmax], texture: d.textureIndices[i], masks: d.maskCounts[i] });
    }
    return out;
  },
  /**
   * Deterministic recording of a parameter trace (one value map per frame, at `fps`): physics runs at the
   * frame step from rest, `warmup` seconds of the first frame are simulated first so pendulums start
   * settled. Returns one PNG data URL per frame, framed on `region` (canvas px) at width × height.
   */
  record: async (options: { frames: Record<string, number>[]; fps?: number; region?: Region | null; width?: number; height?: number;
                            physics?: boolean; warmup?: number; background?: [number, number, number, number] }): Promise<string[]> => {
    const current = requireModel();
    const fps = options.fps ?? 30;
    const physics = options.physics ?? true;
    canvas.width = options.width ?? 512;
    canvas.height = options.height ?? 512;
    current.resetParameters();
    current.resetPhysics();
    const first = options.frames[0] ?? {};
    for (let t = 0; t < (physics ? options.warmup ?? 2 : 0); t += 1 / 60) current.traceStep(first, 1 / 60, physics);
    const out: string[] = [];
    for (const values of options.frames) {
      current.traceStep(values, 1 / fps, physics);
      // Without physics a frame depends on nothing before it, so neither may the pose groups' fade.
      if (!physics) current.settlePose();
      await current.draw(options.region ?? null, options.background ?? [0.85, 0.85, 0.85, 1]);
      out.push(canvas.toDataURL('image/png'));
    }
    return out;
  },
};
(window as any).forge = forge;

// A person's page. Automation opens ?headless, which leaves every frame to its calls.
if (!query.has('headless')) {
  const { start } = await import('./ui');
  await start({ canvas, load, toUrl, token: query.get('token') ?? '', model: () => model, path: () => modelPath, initial: query.get('model') });
}
