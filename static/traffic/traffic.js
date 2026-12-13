(() => {
  'use strict';

  const section = document.getElementById('traffic-statistics');
  const range = section.querySelector('#traffic-range');
  const status = section.querySelector('#traffic-status');
  const tableBody = section.querySelector('#traffic-sources');
  const visibleStations = new Set(
    Array.from(document.querySelectorAll('.station[data-source]'), station => station.dataset.source),
  );
  const colors = ['#b6f24a', '#5bc8ff', '#ffb454', '#c792ea', '#ff7a90', '#4de0c0'];
  const directions = [
    {id: 'ab', field: 'a_to_b'},
    {id: 'ba', field: 'b_to_a'},
  ];
  const numbers = new Intl.NumberFormat();
  const tickFormat = new Intl.DateTimeFormat([], {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'});
  const dateTickFormat = new Intl.DateTimeFormat([], {
    month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  });
  const charts = new Map();
  const reportingWindow = 30 * 60;
  let activeRequest;
  let rendered = false;

  const endpointLabel = {
    id: 'traffic-endpoint-label',
    afterDatasetsDraw(chart) {
      const endpoints = [];
      for (const [datasetIndex, dataset] of chart.data.datasets.entries()) {
        const pointIndex = dataset.data.length - 1;
        const value = dataset.data[pointIndex]?.y;
        if (!chart.isDatasetVisible(datasetIndex) || !Number.isFinite(value)) continue;
        const point = chart.getDatasetMeta(datasetIndex).data[pointIndex];
        if (!point || !Number.isFinite(point.x) || !Number.isFinite(point.y)) continue;
        endpoints.push({dataset, point, text: numbers.format(value)});
      }
      if (!endpoints.length) {
        chart.canvas.removeAttribute('aria-description');
        return;
      }

      endpoints.sort((a, b) => a.point.y - b.point.y);
      const description = endpoints.map(({dataset, text}) => `${dataset.label} ${text} 人`).join('，');
      chart.canvas.setAttribute('aria-description', `最近完成時段，${description}`);

      const {ctx, chartArea} = chart;
      const inset = Math.min(8, (chartArea.bottom - chartArea.top) / 2);
      const top = chartArea.top + inset;
      const bottom = chartArea.bottom - inset;
      const spacing = Math.min(16, (bottom - top) / Math.max(1, endpoints.length - 1));
      let nextY = top;
      ctx.save();
      ctx.font = '700 13px system-ui, sans-serif';
      ctx.textAlign = 'right';
      ctx.textBaseline = 'middle';
      ctx.lineWidth = 3;
      ctx.lineJoin = 'round';
      ctx.strokeStyle = '#0c1a21';
      for (const [index, {dataset, point, text}] of endpoints.entries()) {
        const minX = chartArea.left + ctx.measureText(text).width + 4;
        const x = Math.min(chartArea.right - 4, Math.max(minX, point.x - 7));
        const maxY = bottom - (endpoints.length - index - 1) * spacing;
        const y = Math.min(maxY, Math.max(nextY, point.y - 10));
        nextY = y + spacing;
        ctx.fillStyle = dataset.borderColor;
        ctx.strokeText(text, x, y);
        ctx.fillText(text, x, y);
      }
      ctx.restore();
    },
  };

  async function getJson(url, signal) {
    const response = await fetch(url, {signal, cache: 'no-store'});
    if (!response.ok) throw new Error('Traffic request returned HTTP ' + response.status);
    return response.json();
  }

  function makeChart(canvas) {
    return new Chart(canvas, {
      type: 'line',
      data: {datasets: []},
      plugins: [endpointLabel],
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        parsing: false,
        interaction: {mode: 'index', intersect: false},
        elements: {point: {radius: 0, hoverRadius: 4}, line: {borderWidth: 2.5, tension: 0.25}},
        plugins: {legend: {display: false}},
        scales: {
          x: {
            type: 'time',
            ticks: {
              color: '#b8cbd7', maxRotation: 0, maxTicksLimit: 7,
              callback: value => (Number(range.value) > 20 ? dateTickFormat : tickFormat).format(value),
            },
            grid: {color: '#9eb8ca15'},
          },
          y: {
            beginAtZero: true,
            ticks: {color: '#b8cbd7', precision: 0},
            title: {display: true, text: 'Crossings', color: '#b8cbd7'},
            grid: {color: '#9eb8ca22'},
          },
        },
      },
    });
  }

  function renderChart(direction, buckets, rows) {
    const id = 'traffic-' + direction.id;
    const canvas = section.querySelector('#' + id + '-chart');
    let chart = charts.get(id);
    if (!chart) {
      chart = makeChart(canvas);
      charts.set(id, chart);
    }

    const plotted = rows.filter(row => row.series);
    chart.data.datasets = plotted.map(row => ({
      label: row.label,
      borderColor: row.color,
      backgroundColor: row.color,
      data: buckets.map((bucket, index) => ({x: bucket * 1000, y: row.series[direction.field][index]})),
    }));
    chart.update();

    const legend = section.querySelector('#' + id + '-legend');
    legend.replaceChildren(...plotted.map(row => {
      const item = document.createElement('li');
      const swatch = document.createElement('i');
      swatch.style.setProperty('--series-color', row.color);
      swatch.setAttribute('aria-hidden', 'true');
      item.append(swatch, row.label);
      return item;
    }));
    section.querySelector('#' + id + '-empty').hidden = plotted.some(
      row => row.series[direction.field].some(value => value > 0),
    );
  }

  function reportAge(lastSeen, now) {
    if (!lastSeen) return 'Never';
    const seconds = Math.max(0, now - lastSeen);
    if (seconds < 90) return Math.round(seconds) + ' s ago';
    if (seconds < 5400) return Math.round(seconds / 60) + ' min ago';
    return new Date(lastSeen * 1000).toLocaleString();
  }

  function renderTable(rows, now) {
    const sum = values => values.reduce((total, count) => total + count, 0);
    tableBody.replaceChildren(...rows.map(row => {
      const entry = document.createElement('tr');
      const label = document.createElement('th');
      label.scope = 'row';
      label.textContent = row.label;
      entry.append(label);

      const reporting = Boolean(row.last_seen && now - row.last_seen < reportingWindow);
      const state = entry.insertCell();
      state.className = 'traffic-state';
      state.dataset.reporting = String(reporting);
      state.textContent = reporting ? 'Reporting' : 'Offline';

      for (const {field} of directions) {
        const count = entry.insertCell();
        count.className = 'traffic-count';
        count.textContent = numbers.format(sum(row.series?.[field] ?? []));
      }

      const age = entry.insertCell();
      age.className = 'traffic-reported';
      age.textContent = reportAge(row.last_seen, now);
      return entry;
    }));
  }

  async function refresh({showLoading = false} = {}) {
    activeRequest?.abort();
    const request = new AbortController();
    activeRequest = request;
    if (showLoading) status.textContent = 'Loading traffic statistics…';
    status.dataset.error = 'false';

    try {
      const [series, sources] = await Promise.all([
        getJson('/api/stat/series?source=all&hours=' + encodeURIComponent(range.value), request.signal),
        getJson('/api/stat/sources', request.signal),
      ]);
      if (request.signal.aborted) return;

      const firstIncomplete = series.buckets.findIndex(bucket => bucket + series.bucket_seconds > series.now);
      const completedBuckets = firstIncomplete === -1 ? series.buckets : series.buckets.slice(0, firstIncomplete);
      const colorByName = new Map(
        Object.keys(series.sources).map((name, index) => [name, colors[index % colors.length]]),
      );
      const rows = sources
        .filter(source => visibleStations.has(source.name))
        .map(source => {
          const counts = series.sources[source.name];
          return {
            ...source,
            label: source.label || source.name,
            color: colorByName.get(source.name),
            series: counts && {
              a_to_b: counts.a_to_b.slice(0, completedBuckets.length),
              b_to_a: counts.b_to_a.slice(0, completedBuckets.length),
            },
          };
        });

      renderTable(rows, series.now);
      rendered = true;
      if (typeof Chart !== 'function') {
        status.textContent = 'Charts could not load. The source table is up to date.';
        status.dataset.error = 'true';
        return;
      }

      for (const direction of directions) renderChart(direction, completedBuckets, rows);
      const reporting = rows.filter(row => row.last_seen && series.now - row.last_seen < reportingWindow).length;
      const stationLabel = rows.length === 1 ? 'source' : 'sources';
      status.textContent = reporting + ' of ' + rows.length + ' ' + stationLabel + ' reporting · Refreshes every 30 seconds';
    } catch (error) {
      if (!request.signal.aborted) {
        status.textContent = rendered ? 'Could not refresh. Showing the last available statistics.' : 'Traffic statistics unavailable. Retrying automatically.';
        status.dataset.error = 'true';
        console.error(error);
      }
    } finally {
      if (activeRequest === request) activeRequest = undefined;
    }
  }

  range.addEventListener('change', () => { void refresh({showLoading: true}); });
  void refresh();
  setInterval(() => {
    if (!activeRequest) void refresh();
  }, 30000);
})();
