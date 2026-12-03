(() => {
  const palettes = {
    stone: '浅灰石墨',
    jade: '暖白墨绿',
    blue: '冷白靛蓝',
    classic: '原版暖白墨绿',
  };
  const preference = 'heritage-appearance';
  const root = document.documentElement;
  const normalize = value => Object.hasOwn(palettes, value) ? value : 'stone';
  let selected = 'stone';

  function apply(value) {
    selected = normalize(value);
    root.dataset.appearance = selected;
  }

  function load() {
    try { apply(localStorage.getItem(preference)); }
    catch { apply(selected); }
  }

  load();
  document.addEventListener('DOMContentLoaded', () => {
    const header = document.querySelector('.site-header-actions');
    if (!header) return;
    const menu = document.createElement('details');
    menu.className = 'appearance-menu';
    const summary = document.createElement('summary');
    summary.textContent = '外观';
    const choices = document.createElement('div');
    choices.className = 'appearance-choices';
    choices.setAttribute('role', 'radiogroup');
    choices.setAttribute('aria-label', '界面主题');
    const options = new Map();
    for (const [value, name] of Object.entries(palettes)) {
      const option = document.createElement('label');
      option.dataset.appearance = value;
      const sample = document.createElement('span');
      sample.className = 'appearance-swatch';
      sample.setAttribute('aria-hidden', 'true');
      const input = document.createElement('input');
      input.type = 'radio';
      input.name = 'heritage-appearance';
      input.value = value;
      option.append(sample, document.createTextNode(name), input);
      choices.append(option);
      options.set(value, input);
    }

    function syncMenu() {
      options.get(selected).checked = true;
      summary.title = palettes[selected];
    }

    choices.addEventListener('change', event => {
      apply(event.target.value);
      syncMenu();
      try { localStorage.setItem(preference, selected); } catch {}
    });
    document.addEventListener('pointerdown', event => {
      if (menu.open && !menu.contains(event.target)) menu.open = false;
    });
    menu.addEventListener('keydown', event => {
      if (event.key !== 'Escape' || !menu.open) return;
      event.preventDefault();
      menu.open = false;
      summary.focus();
    });
    window.addEventListener('storage', event => {
      if (event.key !== preference && event.key !== null) return;
      load();
      syncMenu();
    });
    window.addEventListener('pageshow', event => {
      if (!event.persisted) return;
      load();
      syncMenu();
    });
    syncMenu();
    menu.append(summary, choices);
    header.append(menu);
  });
})();
