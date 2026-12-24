import { ForgeModel, ModelInfo, Region } from './forgemodel';

/** What the server lists for a model: its own files, also those the manifest does not name. */
interface Catalogue {
  name: string;
  expressions: { name: string; path: string }[];
  motions: { name: string; path: string }[];
  parameterNames: Record<string, string>;
}

interface Page {
  canvas: HTMLCanvasElement;
  load: (path: string) => Promise<ModelInfo>;
  toUrl: (path: string) => string;
  token: string;
  model: () => ForgeModel | null;
  path: () => string;
  initial: string | null;
}

const ZH: Record<string, string> = {
  'Hide panel': '收起面板', 'Show panel': '显示面板', View: '画面', Shot: '机位', Full: '全身', 'Upper body': '半身', Head: '头部', Background: '背景',
  Dark: '深色', White: '白色', Grid: '透明格', Green: '绿幕', Speed: '速度', Pause: '暂停', Behaviour: '自动行为', Physics: '物理', 'Idle motion': '待机动作',
  Blink: '眨眼', Breath: '呼吸', 'Follow pointer': '跟随鼠标', 'Test speech': '模拟说话', Microphone: '麦克风对口型', Expressions: '表情', Motions: '动作', Loop: '循环', Stop: '停止',
  Parameters: '参数', 'Search parameters': '搜索参数', 'Release all': '全部松开', Release: '松开', 'Clear all': '全部关闭', 'parameters': '个参数', 'drawables': '个图形网格',
  'Scroll to zoom, drag to move.': '滚轮缩放，拖动平移。', 'Move a slider to hold that parameter; the rest keeps moving.': '拖动滑块会固定该参数，其余照常运动。',
  'The Core rejects this moc3 file.': 'Cubism Core 判定这个 moc3 文件不合规。', 'No model was given.': '没有指定模型。',
};
const chinese = navigator.language.toLowerCase().startsWith('zh');
const t = (text: string): string => (chinese && ZH[text]) || text;

function el<K extends keyof HTMLElementTagNameMap>(tag: K, properties: Partial<HTMLElementTagNameMap[K]> = {}, ...children: (Node | string)[]): HTMLElementTagNameMap[K] {
  const element = Object.assign(document.createElement(tag), properties);
  element.append(...children);
  return element;
}

const press = (button: HTMLElement, on: boolean) => button.setAttribute('aria-pressed', String(on));

/** Buttons of which one is on. */
function choice<T>(options: [string, T][], first: T | null, pick: (value: T) => void): { row: HTMLElement[]; select: (value: T | null) => void } {
  const row = options.map(([label, value]) => el('button', { type: 'button', textContent: t(label), onclick: () => { select(value); pick(value); } }));
  const select = (value: T | null) => row.forEach((button, k) => press(button, options[k][1] === value));
  select(first);
  return { row, select };
}

function section(title: string, count: number | null, open: boolean, ...children: (Node | string)[]): HTMLElement {
  return el('details', { open }, el('summary', {}, t(title), ...(count == null ? [] : [el('span', { className: 'count', textContent: `  ${count}` })])), el('div', { className: 'body' }, ...children));
}

const row = (name: string, ...children: Node[]) => el('div', { className: 'row' }, el('span', { className: 'name', textContent: t(name) }), ...children);

export async function start(page: Page): Promise<void> {
  const { canvas } = page;
  const stage = document.getElementById('stage')!;
  const panel = document.getElementById('panel')!;
  document.documentElement.lang = chinese ? 'zh-CN' : 'en';

  const toggle = document.getElementById('panelToggle') as HTMLButtonElement;
  const showPanel = (show: boolean) => {
    document.body.classList.toggle('wide', !show);
    toggle.textContent = t(show ? 'Hide panel' : 'Show panel');
    toggle.setAttribute('aria-expanded', String(show));
  };
  toggle.onclick = () => showPanel(document.body.classList.contains('wide'));
  showPanel(true);

  // ---------------------------------------------------------------- behaviour
  const state = { physics: true, idle: true, blink: true, breath: true, follow: true, talk: false, mic: false };
  const pinned = new Map<string, number>();
  let speed = 1;
  let micLevel: (() => number) | null = null;
  let micStream: MediaStream | null = null;
  const error = el('p', { className: 'error' });
  error.setAttribute('role', 'alert');
  const fail = (problem: unknown) => { error.textContent = problem instanceof Error ? problem.message : String(problem); };

  async function microphone(on: boolean): Promise<void> {
    micStream?.getTracks().forEach((track) => track.stop());
    micStream = micLevel = null;
    if (!on) return;
    micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const context = new AudioContext();
    const analyser = context.createAnalyser();
    analyser.fftSize = 1024;
    context.createMediaStreamSource(micStream).connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    micLevel = () => {
      analyser.getFloatTimeDomainData(samples);
      return Math.min(1, Math.sqrt(samples.reduce((sum, v) => sum + v * v, 0) / samples.length) * 8);
    };
  }

  const check = (label: string, key: keyof typeof state) => {
    const input = el('input', { type: 'checkbox', checked: state[key] });
    input.onchange = () => {
      state[key] = input.checked;
      if (key === 'mic') microphone(input.checked).catch((problem) => { input.checked = state.mic = false; fail(problem); });
    };
    return el('label', { className: 'check' }, input, t(label));
  };

  let talkTime = 0;
  function mouth(seconds: number): number | null {
    if (micLevel) return micLevel();
    if (!state.talk) return null;
    talkTime += seconds;
    // Syllables of ~0.18 s with a pause every ~2 s.
    return talkTime % 2.4 > 2 ? 0 : Math.max(0, Math.abs(Math.sin((talkTime * Math.PI) / 0.18)) * (0.55 + 0.45 * Math.sin(talkTime * 1.7)));
  }

  // ---------------------------------------------------------------- camera
  let shots: ReturnType<ForgeModel['shots']> | null = null;
  let target: Region = { x: 0, y: 0, width: 1, height: 1 };
  let view: Region = target;
  let pointer: [number, number] | null = null; // CSS pixels in the canvas
  let look: [number, number] = [0, 0];
  let drag: [number, number] | null = null;

  /** What the canvas shows of a region: draw() widens it to the canvas's shape. */
  function shown(region: Region): Region & { scale: number } {
    const box = canvas.getBoundingClientRect();
    const scale = Math.max(region.width / box.width, region.height / box.height); // canvas px per CSS px
    const [width, height] = [box.width * scale, box.height * scale];
    return { x: region.x + (region.width - width) / 2, y: region.y + (region.height - height) / 2, width, height, scale };
  }
  const place = (event: MouseEvent): [number, number] => {
    const box = canvas.getBoundingClientRect();
    return [event.clientX - box.left, event.clientY - box.top];
  };
  canvas.addEventListener('pointerdown', (event) => { drag = place(event); canvas.setPointerCapture(event.pointerId); });
  canvas.addEventListener('pointerup', () => { drag = null; });
  canvas.addEventListener('pointercancel', () => { drag = null; });
  canvas.addEventListener('pointerleave', () => { pointer = null; });
  canvas.addEventListener('pointermove', (event) => {
    pointer = place(event);
    if (!drag) return;
    const { scale } = shown(target);
    target = { ...target, x: target.x - (pointer[0] - drag[0]) * scale, y: target.y - (pointer[1] - drag[1]) * scale };
    view = target;
    drag = pointer;
    shotButtons.select(null);
  });
  canvas.addEventListener('wheel', (event) => {
    event.preventDefault();
    if (!shots) return;
    const now = shown(target);
    const [px, py] = place(event);
    const factor = Math.min((shots.full.height * 4) / now.height, Math.max(shots.head.width / 12 / now.width, Math.exp(event.deltaY * 0.0012)));
    const [cx, cy] = [now.x + px * now.scale, now.y + py * now.scale];
    target = { x: cx - (cx - now.x) * factor, y: cy - (cy - now.y) * factor, width: now.width * factor, height: now.height * factor };
    shotButtons.select(null);
  }, { passive: false });

  const shotButtons = choice<'full' | 'upper' | 'head'>([['Full', 'full'], ['Upper body', 'upper'], ['Head', 'head']], 'full', (name) => { if (shots) target = shots[name]; });
  const backgrounds = choice([['Dark', 'dark'], ['White', 'white'], ['Grid', 'grid'], ['Green', 'green']], 'dark', (name) => { stage.dataset.background = name; });
  const speeds = choice([['Pause', 0], ['¼', 0.25], ['½', 0.5], ['1×', 1]], 1, (value) => { speed = value; });

  // ---------------------------------------------------------------- panel, rebuilt for each model
  let sliders: { id: string; row: HTMLElement; input: HTMLInputElement; output: HTMLOutputElement }[] = [];
  let motionButtons = new Map<string, HTMLElement>();

  function pin(id: string, value: number | null): void {
    if (value == null) pinned.delete(id);
    else pinned.set(id, value);
    sliders.find((s) => s.id === id)?.row.classList.toggle('pinned', value != null);
  }

  function build(info: ModelInfo, files: Catalogue): void {
    document.title = `${files.name} · Live2D Forge`;
    sliders = [];
    pinned.clear();
    const parts: Node[] = [
      el('h1', { textContent: files.name }),
      el('p', { className: 'info', textContent: `${info.parameters.length} ${t('parameters')} · ${info.drawableCount} ${t('drawables')}` }),
      error,
      section('View', null, true, row('Shot', ...shotButtons.row), row('Background', ...backgrounds.row), row('Speed', ...speeds.row),
        el('div', { className: 'info', textContent: t('Scroll to zoom, drag to move.') })),
      section('Behaviour', null, true, check('Physics', 'physics'), check('Idle motion', 'idle'), check('Blink', 'blink'), check('Breath', 'breath'),
        check('Follow pointer', 'follow'), check('Test speech', 'talk'), check('Microphone', 'mic')),
    ];
    if (files.expressions.length) {
      const buttons = files.expressions.map(({ name, path }) => {
        const button = el('button', { type: 'button', textContent: name });
        press(button, false);
        button.onclick = () => {
          const on = button.getAttribute('aria-pressed') !== 'true';
          press(button, on);
          page.model()?.toggleExpression(page.toUrl(path), on).catch(fail);
        };
        return button;
      });
      const clear = el('button', { type: 'button', textContent: t('Clear all'), onclick: () => buttons.forEach((b) => b.getAttribute('aria-pressed') === 'true' && b.click()) });
      parts.push(section('Expressions', buttons.length, true, el('div', { className: 'row' }, clear), el('div', { className: 'row list' }, ...buttons)));
    }
    motionButtons = new Map();
    if (files.motions.length) {
      const loop = el('input', { type: 'checkbox' });
      for (const { name, path } of files.motions) {
        const url = page.toUrl(path);
        motionButtons.set(url, el('button', { type: 'button', textContent: name, onclick: () => { page.model()?.playMotion(url, loop.checked).catch(fail); } }));
      }
      const stop = el('button', { type: 'button', textContent: t('Stop'), onclick: () => page.model()?.stopMotion() });
      parts.push(section('Motions', motionButtons.size, true, el('div', { className: 'row' }, stop, el('label', { className: 'check' }, loop, t('Loop'))),
        el('div', { className: 'row list' }, ...motionButtons.values())));
    }
    const search = el('input', { type: 'search', placeholder: t('Search parameters'), ariaLabel: t('Search parameters') });
    search.oninput = () => {
      const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
      for (const s of sliders) s.row.hidden = !words.every((word) => `${s.id} ${files.parameterNames[s.id] ?? ''}`.toLowerCase().includes(word));
    };
    for (const p of info.parameters) {
      const name = files.parameterNames[p.id];
      const output = el('output', { textContent: p.default.toFixed(2) });
      const input = el('input', { type: 'range', min: String(p.min), max: String(p.max), step: 'any', value: String(p.default), ariaLabel: name ? `${name} ${p.id}` : p.id });
      const release = el('button', { type: 'button', textContent: '×', title: t('Release'), ariaLabel: `${t('Release')} ${p.id}`, onclick: () => pin(p.id, null) });
      const title = el('span', { className: 'title' }, ...(name && name !== p.id ? [`${name} `, el('small', { textContent: p.id })] : [p.id]));
      const line = el('div', { className: 'param' }, el('div', { className: 'head' }, title, output, release), input);
      input.oninput = () => { pin(p.id, Number(input.value)); output.textContent = Number(input.value).toFixed(2); };
      sliders.push({ id: p.id, row: line, input, output });
    }
    parts.push(section('Parameters', sliders.length, true, el('div', { className: 'info', textContent: t('Move a slider to hold that parameter; the rest keeps moving.') }),
      el('div', { className: 'row' }, el('button', { type: 'button', textContent: t('Release all'), onclick: () => [...pinned.keys()].forEach((id) => pin(id, null)) })),
      search, ...sliders.map((s) => s.row)));
    panel.replaceChildren(...parts);
    if (!info.mocConsistent) fail(t('The Core rejects this moc3 file.'));
  }

  function refresh(model: ForgeModel): void {
    const values = new Map(model.parameters().map((p) => [p.id, p.value]));
    for (const s of sliders) {
      const value = values.get(s.id);
      if (value === undefined || pinned.has(s.id) || s.row.hidden) continue;
      s.input.value = String(value);
      s.output.textContent = value.toFixed(2);
    }
    for (const [url, button] of motionButtons) press(button, model.playingMotion === url);
  }

  // ---------------------------------------------------------------- loop
  let ready = false;
  let last = performance.now();
  let refreshed = 0;
  let resizeAt = 0;
  const wanted = () => [Math.max(1, Math.round(stage.clientWidth * devicePixelRatio)), Math.max(1, Math.round(stage.clientHeight * devicePixelRatio))];

  function frame(now: number): void {
    const elapsed = Math.min((now - last) / 1000, 0.1);
    last = now;
    const model = page.model();
    if (!ready || !model || !shots) return;
    // A new size needs a new renderer, so wait until the window stops changing.
    const [width, height] = wanted();
    if (canvas.width === width && canvas.height === height) resizeAt = 0;
    else if (!resizeAt) resizeAt = now + 150;
    else if (now > resizeAt) [canvas.width, canvas.height, resizeAt] = [width, height, 0];

    const ease = 1 - Math.exp(-elapsed / 0.12);
    const mix = (a: number, b: number) => a + (b - a) * ease;
    view = { x: mix(view.x, target.x), y: mix(view.y, target.y), width: mix(view.width, target.width), height: mix(view.height, target.height) };
    let aim: [number, number] = [0, 0];
    if (pointer) {
      const area = shown(view);
      const clamp = (v: number) => Math.max(-1, Math.min(1, v));
      aim = [clamp(((area.x + pointer[0] * area.scale - shots.head.x - shots.head.width / 2) / area.width) * 2),
             clamp(((shots.head.y + shots.head.height * 0.58 - area.y - pointer[1] * area.scale) / area.height) * 2)];
    }
    look = [mix(look[0], aim[0]), mix(look[1], aim[1])];
    const seconds = elapsed * speed;
    model.liveUpdate(seconds, { ...state, follow: state.follow ? look : null, mouth: mouth(seconds), pinned });
    model.draw(view, [0, 0, 0, 0]).catch(fail);
    if (now - refreshed > 100) {
      refreshed = now;
      refresh(model);
    }
  }

  panel.replaceChildren(error);
  try {
    if (!page.initial) throw new Error(t('No model was given.'));
    const [width, height] = wanted();
    [canvas.width, canvas.height] = [width, height];
    const [info, files] = await Promise.all([
      page.load(page.initial),
      fetch(`/files/${page.token}/${page.toUrl(page.initial).split('/').slice(3).join('/')}`).then((r) => { if (!r.ok) throw new Error(`cannot list the model's files (${r.status})`); return r.json() as Promise<Catalogue>; }),
    ]);
    const model = page.model()!;
    shots = model.shots();
    target = view = shots.full;
    build(info, files);
    await model.prepareLive();
    ready = true;
  } catch (problem) {
    fail(problem);
  }
  requestAnimationFrame(function loop(now) {
    frame(now);
    requestAnimationFrame(loop);
  });
}
