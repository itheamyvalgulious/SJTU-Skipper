/** 左下角调试面板（D 键切换），由 main.ts 每帧填充文本。 */
export class DebugPanel {
  readonly el: HTMLDivElement;
  private _visible = false;

  constructor() {
    this.el = document.createElement('div');
    this.el.id = 'debug-overlay';
    this.el.hidden = true;
    document.body.appendChild(this.el);
  }

  get visible(): boolean {
    return this._visible;
  }

  set visible(value: boolean) {
    this._visible = value;
    this.el.hidden = !value;
  }

  toggle(): void {
    this.visible = !this._visible;
  }

  set(text: string): void {
    if (this._visible) this.el.textContent = text;
  }
}
