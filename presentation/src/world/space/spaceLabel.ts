/**
 * spaceLabel.ts — floating data cards in space (DOM overlay).
 *
 * DOM is used on purpose: on a 1080p projector, large type and numbers stay
 * perfectly sharp (no texture resolution trade-offs), and the thin leader line
 * can be redrawn every frame from the Shanghai marker's projected position.
 *
 * The card itself is screen-constant size (like keynote callouts); only its
 * anchor + leader line follow the 3D world, with a slight drift so it still
 * feels "in space".
 */

import * as THREE from "three";

export interface SpaceLabelOptions {
  /** DOM container; defaults to document.body (must cover the canvas) */
  container?: HTMLElement;
  /** unit shown after the number, e.g. "节" / "亿" */
  unit?: string;
  /** fixed decimals for the number display; default: integers for ints, 1 decimal otherwise */
  decimals?: number;
  /** countUp duration in seconds (default 1.8) */
  duration?: number;
  /** overall card scale (1 = 20px base font) */
  scale?: number;
  /** px offset of the card from the projected anchor (default {x: 128, y: -8}) */
  screenOffset?: { x: number; y: number };
  /** which side of the anchor the card sits on (default "right") */
  side?: "left" | "right";
  /** accent color (default #0B57D0) */
  accent?: string;
  /** start hidden, fade in with show() (default true) */
  startHidden?: boolean;
  /** start the countUp automatically on first show (default true) */
  autoCountUp?: boolean;
  /** anchor to draw the leader line to (Object3D or world-space vector) */
  anchor?: THREE.Object3D | THREE.Vector3;
  /** world position of the card's anchor; default = the anchor's position */
  position?: THREE.Vector3;
  /** show the leader line (default: anchor !== undefined) */
  leader?: boolean;
  /** extra class name on the root element */
  className?: string;
  /** distance (px) where the leader attaches to the card (default 18) */
  leaderInset?: number;
}

export interface SpaceLabel {
  /** root DOM element */
  element: HTMLElement;
  /** true while the card is visible */
  readonly visible: boolean;
  /** current numeric value (countUp intermediate) */
  readonly value: number;
  show(delaySeconds?: number): void;
  hide(): void;
  /** tween from the current value to `to` (default: the initial value) */
  countUp(to?: number, duration?: number): void;
  /** jump to a value instantly */
  setValue(v: number): void;
  /** replace the main text (also disables the numeric tween) */
  setText(text: string): void;
  update(dt: number, t: number, camera: THREE.PerspectiveCamera): void;
  dispose(): void;
}

const STYLE_ID = "sk-space-label-styles";

const CSS = `
.sk-space-label {
  position: absolute;
  left: 0;
  top: 0;
  pointer-events: none;
  will-change: transform, opacity;
  opacity: 0;
  filter: blur(5px);
  transition: opacity 900ms cubic-bezier(.22,.61,.36,1), filter 900ms cubic-bezier(.22,.61,.36,1);
  font-family: "HarmonyOS Sans SC", "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", "Google Sans", Roboto, "Helvetica Neue", Arial, sans-serif;
  font-size: 21px;
  color: #E8EBEE;
  z-index: 6;
  transform: translate3d(-3000px, -3000px, 0);
}
.sk-space-label[data-visible="1"] { opacity: 1; filter: none; }
.sk-space-label__card {
  position: relative;
  min-width: 10.5em;
  padding: 1.18em 1.5em 1.08em;
  border-radius: 0.72em;
  background: linear-gradient(158deg, rgba(12,19,32,.92) 0%, rgba(6,10,18,.82) 100%);
  border: 1px solid rgba(143,179,255,.15);
  box-shadow: 0 1.4em 4.2em rgba(0,0,0,.52), inset 0 1px 0 rgba(255,255,255,.05);
  transform: translateY(-50%);
}
.sk-space-label__rule {
  width: 2.5em;
  height: 0.105em;
  border-radius: 1em;
  margin-bottom: 0.95em;
  background: linear-gradient(90deg, #0B57D0, #1A73E8 55%, #4B8BF5);
  box-shadow: 0 0 0.9em rgba(26,115,232,.55);
}
.sk-space-label__value { display: flex; align-items: baseline; gap: 0.34em; white-space: nowrap; }
.sk-space-label__num {
  font-size: 4em;
  line-height: .95;
  font-weight: 600;
  letter-spacing: -0.035em;
  font-variant-numeric: tabular-nums;
  color: #E8EBEE;
  text-shadow: 0 0 1.3em rgba(143,179,255,.16);
}
.sk-space-label__unit { font-size: 1.32em; font-weight: 500; color: #8FB3FF; letter-spacing: .01em; }
.sk-space-label__sub {
  margin-top: 0.72em;
  font-size: 1em;
  font-weight: 500;
  color: #9DAEC6;
  letter-spacing: .02em;
  white-space: nowrap;
}
.sk-space-label__svg { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible; pointer-events: none; z-index: 4; opacity: 0; transition: opacity 900ms ease; }
.sk-space-label__svg[data-visible="1"] { opacity: 1; }
`;

function ensureStyles(): void {
  if (typeof document === "undefined" || document.getElementById(STYLE_ID)) return;
  const style = document.createElement("style");
  style.id = STYLE_ID;
  style.textContent = CSS;
  document.head.appendChild(style);
}

function formatValue(v: number, decimals: number | undefined): string {
  if (decimals !== undefined) return v.toFixed(decimals);
  if (Number.isInteger(v)) return v.toLocaleString("en-US");
  return Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(1);
}

interface Tween {
  from: number;
  to: number;
  start: number;
  duration: number;
}

export function createSpaceLabel(
  main: string | number,
  sub: string,
  options: SpaceLabelOptions = {},
): SpaceLabel {
  ensureStyles();

  const container = options.container ?? document.body;
  if (getComputedStyle(container).position === "static") container.style.position = "relative";

  const startHidden = options.startHidden ?? true;
  const autoCountUp = options.autoCountUp ?? true;
  const duration = options.duration ?? 1.8;
  const side = options.side ?? "right";
  const offset = options.screenOffset ?? { x: 128, y: -8 };
  const accent = options.accent ?? "#0B57D0";
  const leaderInset = options.leaderInset ?? 18;

  const numericTarget = typeof main === "number" ? main : null;

  // --- DOM ----------------------------------------------------------------
  const root = document.createElement("div");
  root.className = `sk-space-label${options.className ? ` ${options.className}` : ""}`;
  root.style.fontSize = `${20 * (options.scale ?? 1)}px`;
  root.dataset.visible = startHidden ? "0" : "1";
  root.style.setProperty("--sk-accent", accent);

  const card = document.createElement("div");
  card.className = "sk-space-label__card";
  card.style.borderColor = `${accent}2e`;
  const rule = document.createElement("div");
  rule.className = "sk-space-label__rule";
  rule.style.background = `linear-gradient(90deg, ${accent}, #1A73E8 55%, #4B8BF5)`;
  rule.style.boxShadow = `0 0 0.9em ${accent}8c`;
  const valueRow = document.createElement("div");
  valueRow.className = "sk-space-label__value";
  const numEl = document.createElement("span");
  numEl.className = "sk-space-label__num";
  valueRow.appendChild(numEl);
  if (options.unit) {
    const unitEl = document.createElement("span");
    unitEl.className = "sk-space-label__unit";
    unitEl.textContent = options.unit;
    valueRow.appendChild(unitEl);
  }
  const subEl = document.createElement("div");
  subEl.className = "sk-space-label__sub";
  subEl.textContent = sub;
  card.append(rule, valueRow, subEl);
  root.appendChild(card);
  container.appendChild(root);

  // --- leader line --------------------------------------------------------
  const showLeader = options.leader ?? Boolean(options.anchor ?? options.position);
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.classList.add("sk-space-label__svg");
  svg.dataset.visible = startHidden ? "0" : "1";
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("fill", "none");
  path.setAttribute("stroke", `#4B8BF5`);
  path.setAttribute("stroke-opacity", "0.42");
  path.setAttribute("stroke-width", "1.1");
  const dotGlow = document.createElementNS("http://www.w3.org/2000/svg", "circle");
  dotGlow.setAttribute("r", "5.5");
  dotGlow.setAttribute("fill", "#8FB3FF");
  dotGlow.setAttribute("fill-opacity", "0.16");
  const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
  dot.setAttribute("r", "2.1");
  dot.setAttribute("fill", "#8FB3FF");
  svg.append(path, dotGlow, dot);
  if (showLeader) container.appendChild(svg);
  else svg.style.display = "none";

  // --- state --------------------------------------------------------------
  let value = numericTarget !== null ? (startHidden && autoCountUp ? 0 : numericTarget) : 0;
  let tween: Tween | null = null;
  let textOverride: string | null = typeof main === "string" ? main : null;
  let time = 0;
  let visible = !startHidden;
  let pendingCountUp = numericTarget !== null && startHidden && autoCountUp;
  let disposed = false;
  const driftPhase = numericTarget === null ? 1.7 : 4.2;

  const anchorPoint = new THREE.Vector3();
  const worldPos = new THREE.Vector3();
  const anchorWorld = new THREE.Vector3();
  const projected = new THREE.Vector3();
  let lastText = "";
  let lastCardX = Number.NaN;
  let lastCardY = Number.NaN;
  let cachedWidth = 0;
  let cachedHeight = 0;
  let cachedSizeAt = -Infinity;
  let lastViewBox = "";
  let lastPath = "";
  let lastDotX = Number.NaN;
  let lastDotY = Number.NaN;

  const hasAnchor = Boolean(options.anchor);
  if (!hasAnchor && options.position) worldPos.copy(options.position);

  function setDisplayText(text: string): void {
    if (text === lastText) return;
    lastText = text;
    numEl.textContent = text;
  }
  setDisplayText(textOverride ?? formatValue(value, options.decimals));

  function applyVisibility(): void {
    if (disposed) return;
    root.dataset.visible = visible ? "1" : "0";
    if (showLeader) svg.dataset.visible = visible ? "1" : "0";
  }
  applyVisibility();

  const label: SpaceLabel = {
    element: root,
    get visible() {
      return visible;
    },
    get value() {
      return value;
    },
    show(delaySeconds = 0) {
      const run = () => {
        if (disposed) return;
        visible = true;
        applyVisibility();
        if (pendingCountUp) {
          pendingCountUp = false;
          label.countUp(numericTarget ?? 0, duration);
        }
      };
      if (delaySeconds > 0) window.setTimeout(run, Math.round(delaySeconds * 1000));
      else run();
    },
    hide() {
      visible = false;
      applyVisibility();
    },
    countUp(to = numericTarget ?? value, tweenDuration = duration) {
      if (textOverride !== null) return;
      tween = { from: value, to, start: time, duration: Math.max(0.05, tweenDuration) };
    },
    setValue(v: number) {
      tween = null;
      value = v;
      textOverride = null;
      setDisplayText(formatValue(v, options.decimals));
    },
    setText(text: string) {
      textOverride = text;
      setDisplayText(text);
    },
    update(dt: number, t: number, camera: THREE.PerspectiveCamera) {
      if (disposed) return;
      time = t;

      if (tween) {
        const k = Math.min(1, (time - tween.start) / tween.duration);
        const eased = 1 - Math.pow(1 - k, 3);
        value = tween.from + (tween.to - tween.from) * eased;
        if (k >= 1) {
          value = tween.to;
          tween = null;
        }
        if (textOverride === null) setDisplayText(formatValue(value, options.decimals));
      }

      // resolve anchor world position
      if (hasAnchor && options.anchor) {
        const a = options.anchor;
        if ((a as THREE.Object3D).isObject3D) (a as THREE.Object3D).getWorldPosition(anchorPoint);
        else anchorPoint.copy(a as THREE.Vector3);
      } else if (options.position) {
        anchorPoint.copy(options.position);
      } else if (options.anchor) {
        const a = options.anchor;
        if ((a as THREE.Object3D).isObject3D) (a as THREE.Object3D).getWorldPosition(anchorPoint);
        else anchorPoint.copy(a as THREE.Vector3);
      } else {
        return;
      }

      // card origin: anchored on the anchor (or its own world position)
      if (options.position && !hasAnchor) worldPos.copy(options.position);
      else if (options.position && hasAnchor) worldPos.copy(options.position);
      else worldPos.copy(anchorPoint);

      // behind camera? hide
      const viewZ = projected.copy(worldPos).applyMatrix4(camera.matrixWorldInverse).z;
      if (viewZ > -0.05) {
        root.style.opacity = "0";
        if (showLeader) svg.style.opacity = "0";
        return;
      }

      // container size is stable; refresh it at most twice a second
      if (t - cachedSizeAt > 0.5 || cachedWidth === 0) {
        cachedWidth = container.clientWidth || window.innerWidth;
        cachedHeight = container.clientHeight || window.innerHeight;
        cachedSizeAt = t;
      }
      const width = cachedWidth;
      const height = cachedHeight;
      projected.copy(worldPos).project(camera);
      if (projected.z > 1) {
        root.style.opacity = "0";
        if (showLeader) svg.style.opacity = "0";
        return;
      }

      const px = (projected.x * 0.5 + 0.5) * width;
      const py = (0.5 - projected.y * 0.5) * height;

      // drift keeps the card alive without fighting the camera work
      const driftX = Math.sin(t * 0.31 + driftPhase) * 4.5;
      const driftY = Math.cos(t * 0.26 + driftPhase * 1.7) * 3.5;

      const cardW = card.offsetWidth;
      let cardX = px + offset.x + driftX;
      if (side === "left") cardX = px + offset.x - cardW + driftX;
      const cardY = py + offset.y + driftY;

      if (!Number.isFinite(lastCardX) || Math.abs(cardX - lastCardX) > 0.05 || Math.abs(cardY - lastCardY) > 0.05) {
        root.style.transform = `translate3d(${cardX.toFixed(2)}px, ${cardY.toFixed(2)}px, 0)`;
        lastCardX = cardX;
        lastCardY = cardY;
      }

      if (showLeader) {
        const anchorY = py;
        const dir = side === "right" ? 1 : -1;
        const cardEdgeX = side === "right" ? cardX - leaderInset : cardX + cardW + leaderInset;
        const p1x = px + dir * Math.min(Math.abs(offset.x) * 0.55, Math.abs(cardEdgeX - px) * 0.5);
        const startX = px + dir * 9;
        const viewBox = `0 0 ${width} ${height}`;
        if (viewBox !== lastViewBox) {
          svg.setAttribute("viewBox", viewBox);
          lastViewBox = viewBox;
        }
        const pathD = `M ${startX.toFixed(1)} ${anchorY.toFixed(1)} L ${p1x.toFixed(1)} ${anchorY.toFixed(1)} L ${cardEdgeX.toFixed(1)} ${cardY.toFixed(1)}`;
        if (pathD !== lastPath) {
          path.setAttribute("d", pathD);
          lastPath = pathD;
        }
        if (Math.abs(startX - lastDotX) > 0.2 || Math.abs(anchorY - lastDotY) > 0.2) {
          lastDotX = startX;
          lastDotY = anchorY;
          dot.setAttribute("cx", startX.toFixed(1));
          dot.setAttribute("cy", anchorY.toFixed(1));
          dotGlow.setAttribute("cx", startX.toFixed(1));
          dotGlow.setAttribute("cy", anchorY.toFixed(1));
        }
      }
    },
    dispose() {
      disposed = true;
      tween = null;
      root.remove();
      if (showLeader) svg.remove();
    },
  };

  return label;
}
