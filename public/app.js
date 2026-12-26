const $ = (selector) => document.querySelector(selector);
const set = (selector, text) => ($(selector).textContent = text);
const element = (tag, text) => {
  const e = document.createElement(tag);
  e.textContent = text;
  return e;
};
let pending;
let catalog,
  range,
  current,
  busy = false,
  context;
const history = [];
const fmt = (n) => (n == null ? '—' : n.toLocaleString('zh-CN', { maximumFractionDigits: 2 }));
const choices = [
  '近 30 天销售额趋势，环比',
  '上月各渠道订单量',
  '近 7 天品类销售额前 3',
  '分析近 7 天销售额变化原因',
];
const panel = $('#panel');
const input = $('textarea');
const metric = () => catalog.metrics[current.plan.metric];
const group = () => catalog.dimensions[current.plan.group];

async function ask(question, previous, unresolved) {
  if (busy || !question.trim()) return;
  busy = true;
  $('#submit').disabled = true;
  set('#status', '正在查询…');
  try {
    const response = await fetch('/api/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ question, previous, pending: unresolved }),
    });
    const data = await response.json();
    if (!response.ok) {
      set('#status', data.error + '  ·  请求 ' + data.id.slice(0, 8));
      return;
    }
    set('#status', '');
    if (data.status === 'clarification') {
      $('article').hidden = true;
      $('#reset').hidden = false;
      set('#status', data.question);
      pending = question;
      input.value = '';
      input.placeholder = '补充指标或重新提问';
      input.focus();
      return;
    }
    current = { ...data, question: unresolved ? unresolved + ' · ' + question : question };
    history.unshift(current);
    if (history.length > 20) history.pop();
    present(current);
  } catch {
    set('#status', '查询未完成，请检查服务连接。');
  } finally {
    busy = false;
    $('#submit').disabled = false;
  }
}
function present(item) {
  current = item;
  context = item.plan;
  pending = undefined;
  const { question, plan, summary, rows, comparison } = item;
  const info = metric();
  $('article').hidden = false;
  $('#reset').hidden = false;
  input.value = '';
  input.placeholder = '继续追问，例如「改为按地区看」或「那近 7 天呢」';
  set('article h2', question);
  const scope = [
    plan.start + ' 至 ' + plan.end,
    info.name,
    plan.group === 'total' ? '汇总' : '按' + group(),
    plan.region,
    plan.channel,
    plan.category,
    plan.top ? '前 ' + plan.top + ' 名' : null,
  ];
  set('#scope', scope.filter(Boolean).join('  ·  '));
  set('#value', fmt(summary.total) + (summary.total !== null ? ' ' + info.unit : ''));
  set(
    '#change',
    comparison
      ? '上期 ' + fmt(summary.previous) + (summary.previous == null ? '' : ' ' + info.unit)
      : '',
  );
  set('#answer', summary.text);
  set('#count', fmt(summary.samples) + ' 笔订单  /  ' + rows.length + ' 行结果');
  set(
    '#definition',
    info.name +
      '口径 · ' +
      info.definition +
      (plan.top ? ' 总指标覆盖全部匹配订单，排名仅截取展示行。' : '') +
      (comparison ? ' 对比期 ' + comparison.start + ' 至 ' + comparison.end + '。' : ''),
  );
  $('#download').disabled = !rows.length;
  const chartable = rows.some((row) => row.value != null) && plan.group !== 'total';
  $('[data-view=chart]').disabled = !chartable;
  view(current.citations.length > 1 ? 'evidence' : chartable ? 'chart' : 'table');
}
function tabular() {
  return [
    [group(), metric().name + '（' + metric().unit + '）', '订单样本数'],
    ...current.rows.map((row) => [row.label, row.value, row.samples]),
  ];
}
function view(name) {
  document
    .querySelectorAll('nav button')
    .forEach((b) => b.setAttribute('aria-pressed', b.dataset.view === name));
  panel.replaceChildren();
  panel.scrollTop = 0;
  if (name === 'table') {
    const table = document.createElement('table');
    tabular().forEach((cells, i) => {
      const tr = table.insertRow();
      cells.forEach((cell, j) => tr.append(element(i ? 'td' : 'th', i && j ? fmt(cell) : cell)));
    });
    panel.append(table);
  } else if (name === 'sql') {
    current.statements.forEach(({ sql, params, ref }, i) =>
      panel.append(
        element(
          'pre',
          `-- ${ref} · 查询 ${i + 1}\n${sql}\n\n-- 绑定参数\n${JSON.stringify(params)}`,
        ),
      ),
    );
  } else if (name === 'trace') {
    panel.append(
      element(
        'p',
        current.mode +
          ' · ' +
          current.usage.turns +
          ' 轮决策 · ' +
          current.usage.tokens +
          ' tokens · ' +
          current.id.slice(0, 8),
      ),
    );
    for (const step of current.trace) {
      const block = element('details', '');
      const ref = step.observation?.ref;
      const names = {
        describe_catalog: '查看口径',
        query_metric: '指标查询',
        contribution: '变化拆解',
        finish: '引用证据',
        clarify: '澄清问题',
      };
      const heading = element(
        'summary',
        step.turn +
          '  ' +
          (names[step.step] || '未知工具') +
          '  ·  ' +
          step.step +
          (ref ? '  →  ' + ref : '') +
          '  ·  ' +
          step.status,
      );
      const timing = element('p', '决策 ' + step.decisionMs + ' ms · 执行 ' + step.ms + ' ms');
      block.append(
        heading,
        timing,
        element('pre', JSON.stringify({ 输入: step.args, 观察: step.observation }, null, 2)),
      );
      panel.append(block);
    }
  } else if (name === 'evidence') {
    for (const ref of current.citations) {
      const e = current.evidence[ref];
      if (e.kind === 'contribution') {
        panel.append(element('p', ref + ' · ' + e.text));
        const table = document.createElement('table');
        const rows = [
          [catalog.dimensions[e.dimension], '本期', '上期', '变化量'],
          ...e.items.map((i) => [i.label, fmt(i.current), fmt(i.previous), fmt(i.change)]),
        ];
        rows.forEach((cells, i) => {
          const tr = table.insertRow();
          cells.forEach((c) => tr.append(element(i ? 'td' : 'th', c)));
        });
        panel.append(table);
      } else {
        const p = e.plan;
        panel.append(
          element(
            'p',
            [ref, p.start + ' 至 ' + p.end, p.region, p.channel, p.category, e.summary.text]
              .filter(Boolean)
              .join(' · '),
          ),
        );
      }
    }
  } else chart();
}
function chart() {
  const { rows, plan } = current;
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  const width = Math.max(260, panel.clientWidth - 2),
    left = 78,
    right = width - 32;
  const max = Math.max(1, ...rows.map((r) => r.value ?? 0));
  const time = ['day', 'month'].includes(plan.group);
  const height = time ? 245 : rows.length * 42 + 10;
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  svg.setAttribute('aria-label', metric().name + '按' + group() + '分组图表');
  function draw(type, props, text, parent = svg) {
    const node = document.createElementNS(svg.namespaceURI, type);
    for (const [k, v] of Object.entries(props)) node.setAttribute(k, v);
    if (text !== undefined) node.textContent = text;
    parent.append(node);
    return node;
  }
  const label = (x, y, text, anchor = 'start') =>
    draw('text', { x, y, 'text-anchor': anchor }, text);
  if (time) {
    const peak = max * 1.1;
    const x = (i) =>
      rows.length === 1 ? (right + left) / 2 : left + (i * (right - left)) / (rows.length - 1);
    const y = (v) => 209 - (190 * v) / peak;
    for (let i = 0; i <= 4; i++) {
      const v = (peak * i) / 4;
      draw('line', {
        x1: left,
        y1: y(v),
        x2: right,
        y2: y(v),
        stroke: '#e5ebf4',
        'stroke-dasharray': '4 3',
      });
      label(left - 12, y(v) + 4, fmt(Number(v.toPrecision(4))), 'end');
    }
    const grad = draw(
      'linearGradient',
      { id: 'fade', x1: 0, y1: 0, x2: 0, y2: 1 },
      undefined,
      draw('defs', {}),
    );
    for (const [offset, opacity] of [
      [0, 0.22],
      [1, 0.01],
    ])
      draw('stop', { offset, 'stop-color': '#315fef', 'stop-opacity': opacity }, undefined, grad);
    const points = rows.map((r, i) => (r.value == null ? null : `${x(i)},${y(r.value)}`));
    if (points.every(Boolean))
      draw('polygon', {
        points: `${left},209 ${points.join(' ')} ${right},209`,
        fill: 'url(#fade)',
      });
    draw('path', {
      d: points.map((p, i) => (p ? (points[i - 1] ? 'L' : 'M') + p : '')).join(' '),
      fill: 'none',
      stroke: '#315fef',
      'stroke-width': 2.4,
      'stroke-linejoin': 'round',
    });
    const ticks = Math.max(1, Math.floor((right - left) / 70));
    const tickIndices = new Set(
      Array.from({ length: ticks + 1 }, (_, i) => Math.round((i * (rows.length - 1)) / ticks)),
    );
    rows.forEach((row, i) => {
      if (tickIndices.has(i))
        label(x(i), 233, plan.group === 'day' ? row.label.slice(5) : row.label, 'middle');
      if (row.value == null) return;
      const dot = draw('circle', {
        class: 'point',
        cx: x(i),
        cy: y(row.value),
        r: rows.length > 60 ? 1.7 : 4,
      });
      draw('title', {}, row.label + ' · ' + fmt(row.value) + ' ' + metric().unit, dot);
    });
  } else {
    rows.forEach((row, i) => {
      const w = ((right - left - 90) * (row.value ?? 0)) / max;
      label(left - 16, 28 + i * 42, row.label, 'end');
      draw('rect', {
        x: left,
        y: 13 + i * 42,
        width: w,
        height: 21,
        rx: 4,
        fill: i ? '#8baaf8' : '#315fef',
      });
      label(left + w + 9, 28 + i * 42, fmt(row.value));
    });
  }
  panel.append(svg);
}
window.addEventListener('resize', () => {
  if (panel.querySelector('svg') && !$('article').hidden) view('chart');
});
function modal(title, nodes) {
  set('dialog h2', title);
  $('#list').replaceChildren(...nodes);
  $('dialog').showModal();
}
$('#close').onclick = () => $('dialog').close();
$('#history').onclick = () =>
  modal(
    '本页查询记录',
    history.length
      ? history.map((item) => {
          const b = element(
            'button',
            item.question + ' · ' + item.plan.start + ' 至 ' + item.plan.end,
          );
          b.onclick = () => {
            if (!busy) {
              present(item);
              set('#status', '');
              $('dialog').close();
            }
          };
          return b;
        })
      : [element('p', '尚无记录，刷新后记录会清除。')],
  );
$('#catalog').onclick = () =>
  modal('指标目录 · ' + catalog.version, [
    ...Object.values(catalog.metrics).map((m) =>
      element('p', m.name + '（' + m.unit + '） · ' + m.definition),
    ),
    ...Object.entries(catalog.values).map(([key, vals]) =>
      element('p', catalog.dimensions[key] + ' · ' + vals.join('、')),
    ),
    element(
      'p',
      '支持日期或月份趋势、单维度分组、前 N 名及汇总环比。日期默认最近 30 天，以数据截止日为基准。',
    ),
  ]);
$('#reset').onclick = () => {
  if (busy) return;
  context = undefined;
  pending = undefined;
  $('#reset').hidden = true;
  input.placeholder = '输入新问题';
  input.focus();
  $('article').hidden = true;
  set('#status', '');
};
$('#download').onclick = () => {
  const csv = tabular()
    .map((cells) => cells.join(','))
    .join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['\ufeff', csv], { type: 'text/csv;charset=utf-8' }));
  a.download = `${metric().name}-${current.plan.end}.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
document.querySelectorAll('nav button').forEach((b) => (b.onclick = () => view(b.dataset.view)));
$('form').onsubmit = (e) => {
  e.preventDefault();
  ask(input.value, context, pending);
};
input.onkeydown = (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $('form').requestSubmit();
  }
};
async function init() {
  $('#catalog').disabled = true;
  const data = await (await fetch('/api/catalog')).json();
  ({ catalog, range } = data);
  $('#catalog').disabled = false;
  set('#mode', data.mode === 'offline' ? '离线模式' : '模型模式');
  set(
    '#coverage',
    range.start +
      ' 至 ' +
      range.end +
      ' · 相对日期以数据截止日为准' +
      (data.mode === 'openai' ? ' · 提问、上下文与聚合结果将发送至 OpenAI' : ''),
  );
  choices.forEach((question) => {
    const b = element('button', question);
    b.onclick = () => ask(question);
    $('.examples').append(b);
  });
  $('#submit').disabled = false;
  if (data.mode === 'offline') await ask(choices[0]);
}
init().catch(() => set('#status', '无法加载指标目录，请刷新页面。'));
