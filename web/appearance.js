(() => {
  const themeGroups = {
    '新主题': {
      cloud: ['云白微蓝', '云白与柔蓝 · 无衬线标题'],
      porcelain: ['米白陶棕', '暖纸与陶棕 · 宋体标题'],
      iris: ['雾灰黛紫', '雾灰与黛紫 · 紧凑排版'],
    },
    '其他主题': {
      celadon: ['青瓷宋韵'],
      catalog: ['典藏白'],
      exhibition: ['深墨展厅'],
      stone: ['浅灰石墨'],
      jade: ['暖白墨绿'],
      blue: ['冷白靛蓝'],
      classic: ['原版暖白墨绿'],
    },
  };
  const themes = Object.assign({}, ...Object.values(themeGroups));
  const defaultTheme = 'cloud';
  const preference = 'heritage-appearance';
  const root = document.documentElement;
  let selected = defaultTheme;

  function apply(value) {
    selected = Object.hasOwn(themes, value) ? value : defaultTheme;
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
    for (const [heading, groupThemes] of Object.entries(themeGroups)) {
      const group = document.createElement('div');
      group.className = 'appearance-group';
      group.setAttribute('role', 'group');
      const title = document.createElement('p');
      title.id = 'appearance-group-' + choices.childElementCount;
      title.textContent = heading;
      group.setAttribute('aria-labelledby', title.id);
      group.append(title);
      for (const [value, [name, description]] of Object.entries(groupThemes)) {
        const option = document.createElement('label');
        const sample = document.createElement('span');
        sample.className = 'appearance-swatch';
        sample.dataset.appearance = value;
        sample.setAttribute('aria-hidden', 'true');
        const input = document.createElement('input');
        const label = document.createElement('span');
        label.textContent = name;
        input.type = 'radio';
        input.name = 'heritage-appearance';
        input.value = value;
        input.setAttribute('aria-label', name);
        if (description) {
          const note = document.createElement('small');
          note.id = 'appearance-description-' + value;
          note.textContent = description;
          label.append(note);
          input.setAttribute('aria-describedby', note.id);
        }
        option.append(sample, label, input);
        group.append(option);
        options.set(value, input);
      }
      choices.append(group);
    }

    function syncMenu() {
      options.get(selected).checked = true;
      summary.title = themes[selected][0];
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
