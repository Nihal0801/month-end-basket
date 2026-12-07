'use strict';

const byId = id => document.getElementById(id);
const token = document.querySelector('meta[name="csrf-token"]').content;
const number = new Intl.NumberFormat('en-US');
const money = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
const cents = value => money.format(value / 100);
const percent = value => `${(value * 100).toFixed(1)}%`;
const months = ['Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const route = location.pathname.split('/')[1] || 'overview';
const page = route === 'households' ? 'household' : route;
const dataset = byId('dataset');
let currentVersion = sessionStorage.getItem('retailDataset') || 'course';
let currentHousehold = document.body.dataset.household || '10';
let currentPage = 1;
let forecastRows = [];

function el(tag, content, className) {
  const node = document.createElement(tag);
  if (content !== undefined && content !== null) node.textContent = content;
  if (className) node.className = className;
  return node;
}

function notice(message = '', error = false) {
  const status = byId('notice');
  status.hidden = !message;
  status.classList.toggle('error', error);
  status.textContent = message;
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (response.status === 401) {
    window.location.href = '/login';
    throw new Error('Please sign in.');
  }
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'The request could not be completed.');
  return result;
}

function sourceLink(url) {
  const link = el('a', 'U.S. Office of Personnel Management holiday calendar');
  link.href = url;
  link.target = '_blank';
  link.rel = 'noreferrer';
  return link;
}

function datasetMenu(hasUpload) {
  dataset.options[1].hidden = !hasUpload;
  dataset.value = currentVersion;
}

function metrics(id, items) {
  const container = byId(id);
  container.replaceChildren(...items.map(([label, value]) => {
    const item = el('div', null, 'metric');
    item.append(el('span', label), el('strong', value));
    return item;
  }));
}

function setInsight(id, label, copy) {
  const insight = byId(id);
  insight.hidden = !copy;
  insight.replaceChildren(el('strong', label), document.createTextNode(' ' + copy));
}

function table(id, headings, rows, numeric = [], empty = 'No rows match the current selection.') {
  const container = byId(id);
  if (!rows.length) {
    container.replaceChildren(el('p', empty, 'empty'));
    return;
  }
  const wrap = el('div', null, 'table-scroll');
  const output = el('table');
  const header = el('thead').insertRow();
  headings.forEach((label, i) => {
    const heading = el('th', label, numeric.includes(i) ? 'number' : undefined);
    heading.scope = 'col';
    header.append(heading);
  });
  output.append(header.parentNode);
  const body = output.createTBody();
  for (const row of rows) {
    const line = body.insertRow();
    row.forEach((value, i) => {
      const cell = line.insertCell();
      if (numeric.includes(i)) cell.className = 'number';
      if (value instanceof HTMLElement) cell.append(value);
      else cell.textContent = value ?? '–';
    });
  }
  wrap.append(output);
  container.replaceChildren(wrap);
}

function selectOptions(id, values, defaultLabel) {
  const select = byId(id);
  const selected = select.value;
  select.replaceChildren(new Option(defaultLabel, ''), ...values.map(value => new Option(value, value)));
  if (values.map(String).includes(selected)) select.value = selected;
}

function legend(container, entries) {
  container.replaceChildren(...entries.map(([label, style]) => {
    const item = el('span');
    item.append(el('i', null, 'key ' + style), document.createTextNode(label));
    return item;
  }));
}

function drawMonthly(data) {
  const target = byId('monthly-chart');
  if (!data.length) {
    target.replaceChildren(el('p', 'No month-end sales match these filters.', 'empty'));
    return;
  }
  if (data.some(row => row.cents < 0)) {
    table('monthly-chart', ['Month', 'Net sales', 'Sampled days'],
      data.map(row => [row.month, cents(row.cents), row.days]), [1, 2]);
    return;
  }
  const years = [...new Set(data.map(row => row.month.slice(0, 4)))];
  const max = Math.max(...data.map(row => row.cents), 100);
  const step = Math.pow(10, Math.floor(Math.log10(max / 4)));
  const top = Math.ceil(max / (4 * step)) * 4 * step;
  const chart = el('div', null, 'chart');
  const scale = el('div', null, 'chart-scale');
  for (const level of [1, .75, .5, .25, 0]) {
    const dollars = top * level / 100;
    scale.append(el('span', dollars >= 1000 ? `$${(dollars / 1000).toLocaleString()}k` : dollars.toLocaleString('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 2 })));
  }
  const chartContent = el('div', null, 'chart-content');
  const columns = el('div', null, 'month-columns');
  months.forEach((month, i) => {
    const col = el('div');
    const bars = el('div', null, 'bar-group');
    years.forEach((year, index) => {
      const row = data.find(item => item.month === `${year}-${String(i + 8).padStart(2, '0')}`);
      if (!row) return;
      const bar = el('div', null, index % 2 ? 'bar alternate' : 'bar');
      const label = `${month} ${year} — ${cents(row.cents)} across ${row.days} sampled days`;
      bar.title = label;
      bar.role = 'img';
      bar.tabIndex = 0;
      bar.setAttribute('aria-label', label);
      bar.style.height = `${row.cents / top * 100}%`;
      bars.append(bar);
    });
    col.append(bars, el('span', month, 'month-label'));
    columns.append(col);
  });
  chartContent.append(el('div', null, 'chart-grid'), columns);
  chart.append(scale, chartContent);
  const key = el('div', null, 'legend');
  legend(key, years.map((year, index) => [year, index % 2 ? 'alternate' : '']));
  target.replaceChildren(chart, key);
}

async function loadOverview() {
  const params = new URLSearchParams({
    dataset: currentVersion, year: byId('year').value, region: byId('region').value,
    department: byId('department').value,
  });
  const result = await api('/api/dashboard?' + params);
  datasetMenu(result.has_upload);
  selectOptions('year', result.options.years, 'All years');
  selectOptions('region', result.options.regions, 'All regions');
  selectOptions('department', result.options.departments, 'All departments');
  const data = result.summary;
  metrics('overview-metrics', [
    ['Net sales', cents(data.cents)], ['Baskets', number.format(data.baskets)],
    ['Active households', number.format(data.households)],
    ['Net sales per basket', data.baskets ? cents(data.cents / data.baskets) : '–'],
  ]);
  drawMonthly(result.monthly);
  const max = Math.max(...result.departments.map(row => Math.abs(row.cents)), 1);
  const rank = byId('department-chart');
  rank.replaceChildren(...result.departments.map(row => {
    const item = el('div');
    const label = el('div', null, 'rank-label');
    label.append(el('span', row.label), el('strong', cents(row.cents)));
    const track = el('div', null, 'rank-track');
    track.setAttribute('aria-hidden', 'true');
    const bar = el('div', null, 'rank-value');
    bar.style.width = `${Math.abs(row.cents) / max * 100}%`;
    track.append(bar);
    item.append(label, track);
    return item;
  }));
  if (!result.departments.length) rank.append(el('p', 'No departments match these filters.', 'empty'));
  const prior = result.monthly.find(row => row.month === '2018-11');
  const recent = result.monthly.find(row => row.month === '2019-11');
  if (prior?.cents > 0 && prior.days === recent?.days) {
    const change = (recent.cents - prior.cents) / prior.cents;
    setInsight('overview-insight', 'November year over year.',
      `Net sales ${change >= 0 ? 'rose' : 'fell'} ${percent(Math.abs(change))} across ${recent.days} sampled days per year. Compare basket mix before changing stock levels.`);
  } else {
    setInsight('overview-insight', '', '');
  }
}

async function loadHousehold() {
  const result = await api(`/api/households/${currentHousehold}?dataset=${currentVersion}&page=${currentPage}`);
  datasetMenu(result.has_upload);
  byId('household-number').value = currentHousehold;
  byId('lookup-result').hidden = false;
  byId('lookup-title').textContent = `Household ${currentHousehold}`;
  byId('lookup-note').textContent = result.profile
    ? `${number.format(result.total)} transaction lines in the selected dataset.`
    : 'This household is absent from the selected dataset.';
  byId('lookup-profile').textContent = result.profile ?
    `Loyalty ${result.profile.loyalty === 'Y' ? 'member' : result.profile.loyalty === 'N' ? 'nonmember' : 'unknown'}` : '';
  table('lookup-table', ['Household', 'Basket', 'Date', 'Product', 'Department', 'Commodity',
    'Spend', 'Units', 'Region', 'Brand', 'Organic'],
  result.rows.map(row => [row.hshd_num, row.basket_num, row.date, row.product_num, row.department,
    row.commodity, cents(row.spend_cents), number.format(row.units), row.store_region, row.brand,
    row.natural_organic_flag]), [0, 1, 3, 6, 7], 'No eligible transaction lines to display.');
  const pages = Math.max(1, Math.ceil(result.total / result.page_size));
  currentPage = result.page;
  byId('pager').hidden = pages < 2;
  byId('position').textContent = `Page ${currentPage} of ${pages}`;
  byId('previous').disabled = currentPage <= 1;
  byId('next').disabled = currentPage >= pages;
}

async function loadBaskets() {
  const result = await api('/api/analysis/baskets?dataset=' + currentVersion);
  datasetMenu(result.has_upload);
  const pair = result.rules[0];
  setInsight('basket-insight', 'A pair to test.', pair ?
    `Try a shelf sign or a meal suggestion pairing ${pair.first.toLowerCase()} with ${pair.second.toLowerCase()}. They appeared together in ${number.format(pair.baskets)} baskets. Compare add-on purchases to a control store before expanding.` : '');
  byId('basket-note').textContent = `${number.format(result.baskets)} eligible baskets. Each displayed pair appears in at least ${number.format(result.minimum)} baskets.`;
  const category = (label, department) => `${label} (${department})`;
  table('basket-table', ['First category', 'Second category', 'Baskets', 'Support', 'Confidence', 'Lift'],
    result.rules.map(row => [category(row.first, row.first_department), category(row.second, row.second_department),
      number.format(row.baskets), percent(row.support), percent(row.confidence),
      row.lift.toFixed(2) + '×']), [2, 3, 4, 5], 'No pair meets the basket count and lift thresholds.');
}

async function loadRetention() {
  const result = await api('/api/analysis/retention?dataset=' + currentVersion);
  datasetMenu(result.has_upload);
  const total = result.risks.length;
  metrics('retention-metrics', [['Households evaluated', number.format(result.evaluated)],
    ['Flagged for review', number.format(total)],
    ['Share flagged', result.evaluated ? percent(total / result.evaluated) : '–']]);
  setInsight('retention-insight', 'Start with recent account activity.', total ?
    'Check full shopping history before contacting these households. If the drop still holds, test a reminder or relevant offer with consenting loyalty members and track return visits against a comparison group.' : '');
  byId('retention-note').textContent = result.months.length
    ? 'Flagged if the household had at least three prior-year visit days and the current-year count fell by 50% or more. This is a screening rule about sampled visits.'
    : 'This comparison requires overlapping sampled months in two consecutive years.';
  const draw = rows => table('retention-table', ['Household', `${result.recent_year - 1} visit days`,
    `${result.recent_year} visit days`, 'Drop', 'Prior net sales', 'Recent net sales'], rows.map(row => {
    const link = el('a', row.household);
    link.href = '/households/' + row.household;
    return [link, row.before, row.after, percent(row.drop), cents(row.cents_before), cents(row.cents_after)];
  }), [1, 2, 3, 4, 5], 'No household meets the rule in this dataset.');
  draw(result.risks.slice(0, 12));
  const more = byId('retention-more');
  more.hidden = total <= 12;
  more.textContent = `Show all ${total}`;
  more.onclick = () => { draw(result.risks); more.hidden = true; };
}

function drawForecast() {
  if (!forecastRows.length || byId('forecast-panel').hidden) return;
  const canvas = byId('forecast-canvas');
  const rect = canvas.getBoundingClientRect();
  const width = rect.width;
  const height = rect.height;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext('2d');
  ctx.scale(ratio, ratio);
  const plot = { left: 48, right: width - 14, top: 10, bottom: height - 28 };
  const showBase = byId('show-baseline').checked;
  const ceiling = Math.ceil(Math.max(...forecastRows.map(row =>
    Math.max(row.units, row.forecast, showBase ? row.baseline : 0))) / 500) * 500;
  const step = (plot.right - plot.left) / forecastRows.length;
  const x = i => plot.left + (i + .5) * step;
  const y = value => plot.bottom - value / ceiling * (plot.bottom - plot.top);
  ctx.fillStyle = '#e7ece9';
  forecastRows.forEach((row, i) => {
    if (row.holiday) ctx.fillRect(x(i) - step / 2, plot.top, step, plot.bottom - plot.top);
  });
  ctx.font = '12px system-ui';
  ctx.textAlign = 'right';
  ctx.textBaseline = 'middle';
  for (let value = 0; value <= ceiling; value += 500) {
    ctx.strokeStyle = '#dce3de';
    ctx.beginPath(); ctx.moveTo(plot.left, y(value)); ctx.lineTo(plot.right, y(value)); ctx.stroke();
    ctx.fillStyle = '#546461';
    ctx.fillText(number.format(value), plot.left - 7, y(value));
  }
  ctx.textAlign = 'center';
  forecastRows.forEach((row, i) => {
    if (i === 0 || row.day.slice(0, 7) !== forecastRows[i - 1].day.slice(0, 7)) {
      ctx.fillStyle = '#546461';
      ctx.fillText(months[Number(row.day.slice(5, 7)) - 8], x(i) + 2, plot.bottom + 16);
    }
  });
  const series = [['units', '#163f38'], ['forecast', '#237a6b']];
  if (showBase) series.push(['baseline', '#a25329']);
  series.forEach(([field, color]) => {
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = field === 'units' ? 2.2 : 1.7;
    ctx.beginPath();
    forecastRows.forEach((row, i) => {
      const newMonth = i === 0 || row.day.slice(0, 7) !== forecastRows[i - 1].day.slice(0, 7);
      if (newMonth) ctx.moveTo(x(i), y(row[field])); else ctx.lineTo(x(i), y(row[field]));
    });
    ctx.stroke();
    forecastRows.forEach((row, i) => {
      ctx.beginPath(); ctx.arc(x(i), y(row[field]), 2.2, 0, Math.PI * 2); ctx.fill();
    });
  });
  const keys = [['Actual units', 'actual'], ['Holiday model', '']];
  if (showBase) keys.push(['Weekday baseline', 'baseline']);
  legend(byId('forecast-legend'), keys);
}

async function loadForecast() {
  const result = await api('/api/analysis/forecast?dataset=' + currentVersion);
  datasetMenu(result.has_upload);
  forecastRows = result.predictions;
  byId('forecast-panel').hidden = !forecastRows.length;
  metrics('forecast-metrics', [['2018 training days', result.training],
    ['Weekday baseline error', result.base_mae != null ? Math.round(result.base_mae) + ' units/day' : '–'],
    ['Holiday model error', result.holiday_mae != null ? Math.round(result.holiday_mae) + ' units/day' : '–']]);
  if (forecastRows.length) {
    const baselineBetter = result.base_mae <= result.holiday_mae;
    setInsight('forecast-insight', baselineBetter ? 'Keep the weekday baseline.' : 'The holiday model had lower error.',
      `Mean absolute error over ${result.testing} held-out days was ${Math.round(result.base_mae)} units for the baseline and ${Math.round(result.holiday_mae)} with the holiday adjustment. Check a fuller calendar before changing holiday inventory.`);
    drawForecast();
    table('forecast-table', ['Date', 'Nearby holiday', 'Actual units', 'Weekday baseline', 'Holiday model'],
      forecastRows.map(row => [row.day, row.holiday || '–', number.format(row.units),
        number.format(row.baseline), number.format(row.forecast)]), [2, 3, 4]);
  } else {
    setInsight('forecast-insight', 'Forecast unavailable.', 'This model needs eligible 2018 and 2019 food purchases plus observed dates near a federal holiday.');
  }
  byId('forecast-note').replaceChildren(document.createTextNode(forecastRows.length
    ? `Observed days near a holiday averaged ${number.format(Math.round(result.nearby_mean))} food units (${result.nearby_count} days). Other observed days averaged ${number.format(Math.round(result.other_mean))} units (${result.other_count} days). Calendar source: `
    : 'Calendar source: '), sourceLink(result.source), document.createTextNode('.'));
}

async function loadUpload() {
  const result = await api('/api/datasets');
  datasetMenu(result.has_upload);
}

const loaders = { overview: loadOverview, household: loadHousehold, baskets: loadBaskets,
  retention: loadRetention, forecast: loadForecast, upload: loadUpload };

async function refresh() {
  notice();
  try {
    await loaders[page]();
  } catch (error) {
    notice(error.message, true);
  }
}

document.querySelector(`nav a[href="${route === 'overview' ? '/' : '/' + route}"]`)
  ?.setAttribute('aria-current', 'page');
byId(page).hidden = false;
dataset.addEventListener('change', () => {
  currentVersion = dataset.value;
  sessionStorage.setItem('retailDataset', currentVersion);
  currentPage = 1;
  refresh();
});
['year', 'region', 'department'].forEach(id => byId(id).addEventListener('change', refresh));
byId('lookup-form').addEventListener('submit', event => {
  event.preventDefault();
  currentHousehold = String(Number(byId('household-number').value));
  currentPage = 1;
  history.replaceState(null, '', '/households/' + currentHousehold);
  refresh();
});
byId('previous').addEventListener('click', () => { currentPage -= 1; refresh(); });
byId('next').addEventListener('click', () => { currentPage += 1; refresh(); });
byId('show-baseline').addEventListener('change', drawForecast);
new ResizeObserver(drawForecast).observe(byId('forecast-canvas'));
byId('logout').addEventListener('click', async () => {
  try {
    await api('/api/logout', { method: 'POST', headers: { 'X-CSRF-Token': token } });
    sessionStorage.removeItem('retailDataset');
    window.location.href = '/login';
  } catch (error) {
    notice(error.message, true);
  }
});
byId('upload-form').addEventListener('submit', async event => {
  event.preventDefault();
  const button = byId('upload-button');
  button.disabled = true;
  notice('Validating the three CSV files…');
  try {
    const result = await api('/api/upload', { method: 'POST', headers: { 'X-CSRF-Token': token },
      body: new FormData(event.currentTarget) });
    currentVersion = 'upload';
    sessionStorage.setItem('retailDataset', currentVersion);
    datasetMenu(true);
    byId('upload-result').hidden = false;
    table('upload-table', ['Table', 'CSV rows read', 'Rows loaded'], result.summary.map(row =>
      [row.table_name, number.format(row.source_rows), number.format(row.kept_rows)]), [1, 2]);
    notice('The latest upload is ready to search.');
  } catch (error) {
    notice(error.message, true);
  } finally {
    button.disabled = false;
  }
});
refresh();
