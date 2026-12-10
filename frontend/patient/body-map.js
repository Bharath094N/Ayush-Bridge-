// frontend/patient/body-map.js - Interactive Front/Back Human Body Map Component

(function (global) {
  const REGIONS = [
    { id: 'head', label: 'Head' },
    { id: 'eyes', label: 'Eyes' },
    { id: 'ears', label: 'Ears' },
    { id: 'nose', label: 'Nose' },
    { id: 'mouth', label: 'Mouth' },
    { id: 'neck', label: 'Neck' },
    { id: 'chest', label: 'Chest' },
    { id: 'abdomen', label: 'Abdomen' },
    { id: 'back', label: 'Back' },
    { id: 'arms', label: 'Arms' },
    { id: 'hands', label: 'Hands' },
    { id: 'legs', label: 'Legs' },
    { id: 'feet', label: 'Feet' },
    { id: 'skin', label: 'Skin (General)' }
  ];

  class BodyMapWidget {
    constructor(containerEl, onChange) {
      this.container = containerEl;
      this.onChange = typeof onChange === 'function' ? onChange : () => {};
      this.view = 'front';
      this.selected = new Set();
      this.render();
    }

    getSelected() {
      return Array.from(this.selected);
    }

    setSelected(regions) {
      this.selected = new Set(Array.isArray(regions) ? regions : []);
      this.render();
      this.onChange(this.getSelected());
    }

    toggleRegion(regionId) {
      if (this.selected.has(regionId)) {
        this.selected.delete(regionId);
      } else {
        this.selected.add(regionId);
      }
      this.render();
      this.onChange(this.getSelected());
    }

    setView(view) {
      this.view = view === 'back' ? 'back' : 'front';
      this.render();
    }

    _fillFor(id) {
      return this.selected.has(id) ? '#0d9488' : '#e2e8f0';
    }

    _strokeFor(id) {
      return this.selected.has(id) ? '#0f766e' : '#94a3b8';
    }

    _svgMarkup() {
      const f = (id) => `fill="${this._fillFor(id)}" stroke="${this._strokeFor(id)}" stroke-width="1.5" class="cursor-pointer transition-colors hover:opacity-85"`;
      if (this.view === 'back') {
        return `
          <svg viewBox="0 0 220 380" class="w-full max-w-[210px] mx-auto select-none" role="img" aria-label="Back view human body map">
            <ellipse cx="110" cy="40" rx="22" ry="26" data-region="head" ${f('head')} />
            <rect x="98" y="65" width="24" height="16" rx="4" data-region="neck" ${f('neck')} />
            <path d="M68 85 C82 78, 138 78, 152 85 L146 196 L74 196 Z" data-region="back" ${f('back')} />
            <rect x="46" y="88" width="20" height="86" rx="8" data-region="arms" ${f('arms')} />
            <rect x="154" y="88" width="20" height="86" rx="8" data-region="arms" ${f('arms')} />
            <ellipse cx="56" cy="188" rx="9" ry="13" data-region="hands" ${f('hands')} />
            <ellipse cx="164" cy="188" rx="9" ry="13" data-region="hands" ${f('hands')} />
            <rect x="76" y="200" width="28" height="126" rx="10" data-region="legs" ${f('legs')} />
            <rect x="116" y="200" width="28" height="126" rx="10" data-region="legs" ${f('legs')} />
            <ellipse cx="90" cy="342" rx="15" ry="11" data-region="feet" ${f('feet')} />
            <ellipse cx="130" cy="342" rx="15" ry="11" data-region="feet" ${f('feet')} />
            <text x="110" y="138" text-anchor="middle" font-size="11" fill="#334155" font-weight="600" pointer-events="none">Upper &amp; Lower Back</text>
          </svg>
        `;
      }
      return `
        <svg viewBox="0 0 220 380" class="w-full max-w-[210px] mx-auto select-none" role="img" aria-label="Front view human body map">
          <ellipse cx="110" cy="40" rx="22" ry="26" data-region="head" ${f('head')} />
          <circle cx="101" cy="35" r="3.5" data-region="eyes" ${f('eyes')} />
          <circle cx="119" cy="35" r="3.5" data-region="eyes" ${f('eyes')} />
          <ellipse cx="86" cy="41" rx="3.5" ry="6" data-region="ears" ${f('ears')} />
          <ellipse cx="134" cy="41" rx="3.5" ry="6" data-region="ears" ${f('ears')} />
          <polygon points="110,36 106,46 114,46" data-region="nose" ${f('nose')} />
          <rect x="103" y="51" width="14" height="5" rx="2.5" data-region="mouth" ${f('mouth')} />
          <rect x="98" y="65" width="24" height="16" rx="4" data-region="neck" ${f('neck')} />
          <path d="M68 85 C82 78, 138 78, 152 85 L146 138 L74 138 Z" data-region="chest" ${f('chest')} />
          <path d="M74 140 L146 140 L142 198 L78 198 Z" data-region="abdomen" ${f('abdomen')} />
          <rect x="46" y="88" width="20" height="86" rx="8" data-region="arms" ${f('arms')} />
          <rect x="154" y="88" width="20" height="86" rx="8" data-region="arms" ${f('arms')} />
          <ellipse cx="56" cy="188" rx="9" ry="13" data-region="hands" ${f('hands')} />
          <ellipse cx="164" cy="188" rx="9" ry="13" data-region="hands" ${f('hands')} />
          <rect x="76" y="200" width="28" height="126" rx="10" data-region="legs" ${f('legs')} />
          <rect x="116" y="200" width="28" height="126" rx="10" data-region="legs" ${f('legs')} />
          <ellipse cx="90" cy="342" rx="15" ry="11" data-region="feet" ${f('feet')} />
          <ellipse cx="130" cy="342" rx="15" ry="11" data-region="feet" ${f('feet')} />
          <text x="110" y="114" text-anchor="middle" font-size="10" fill="#334155" font-weight="600" pointer-events="none">Chest</text>
          <text x="110" y="172" text-anchor="middle" font-size="10" fill="#334155" font-weight="600" pointer-events="none">Abdomen</text>
        </svg>
      `;
    }

    render() {
      if (!this.container) return;
      const selectedArr = this.getSelected();
      this.container.innerHTML = `
        <div class="space-y-3">
          <div class="flex items-center justify-between gap-2">
            <div class="inline-flex rounded-xl bg-slate-100 p-1">
              <button type="button" data-bm-view="front" class="px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors ${this.view === 'front' ? 'bg-white text-teal-700 shadow-xs' : 'text-slate-600'}">Front</button>
              <button type="button" data-bm-view="back" class="px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors ${this.view === 'back' ? 'bg-white text-teal-700 shadow-xs' : 'text-slate-600'}">Back</button>
            </div>
            <button type="button" data-bm-clear class="text-xs text-slate-500 hover:text-rose-600 font-medium">Clear (${selectedArr.length})</button>
          </div>
          <div class="bg-slate-50 border border-slate-200 rounded-2xl p-3 flex items-center justify-center">
            ${this._svgMarkup()}
          </div>
          <div>
            <p class="text-[11px] font-semibold text-slate-500 mb-1.5">Tap body part on diagram or choose region:</p>
            <div class="flex flex-wrap gap-1.5">
              ${REGIONS.map((r) => {
                const active = this.selected.has(r.id);
                return `<button type="button" data-region-pill="${r.id}" aria-pressed="${active ? 'true' : 'false'}" class="px-2.5 py-1.5 rounded-xl text-xs font-semibold border transition-colors ${active ? 'bg-teal-600 text-white border-teal-600' : 'bg-white text-slate-700 border-slate-200 hover:border-teal-400'}">${r.label}</button>`;
              }).join('')}
            </div>
          </div>
        </div>
      `;

      this.container.querySelectorAll('[data-bm-view]').forEach((btn) => {
        btn.addEventListener('click', () => this.setView(btn.getAttribute('data-bm-view')));
      });
      const clr = this.container.querySelector('[data-bm-clear]');
      if (clr) clr.addEventListener('click', () => this.setSelected([]));
      this.container.querySelectorAll('[data-region]').forEach((el) => {
        el.addEventListener('click', () => this.toggleRegion(el.getAttribute('data-region')));
      });
      this.container.querySelectorAll('[data-region-pill]').forEach((el) => {
        el.addEventListener('click', () => this.toggleRegion(el.getAttribute('data-region-pill')));
      });
    }
  }

  global.BodyMapWidget = BodyMapWidget;
  global.AYUSH_BODY_REGIONS = REGIONS;
})(window);
