(() => {
  'use strict';

  const section = document.getElementById('traffic-statistics');
  const range = section.querySelector('#traffic-range');
  const status = section.querySelector('#traffic-status');
  const tableBody = section.querySelector('#traffic-sources');
  const pipCanvas = section.querySelector('#traffic-pip-chart');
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

  function pointLabel(dataset, points, index) {
    const value = dataset.data[index]?.y;
    const point = points[index];
    if (!Number.isFinite(value) || !point || !Number.isFinite(point.x) || !Number.isFinite(point.y)) return;
    return {dataset, point, text: numbers.format(value)};
  }

  const chartLabels = {
    id: 'traffic-endpoint-label',
    afterDatasetsDraw(chart, _args, {description, unit, peakLabel, peakDescription}) {
      const endpoints = [];
      const peaks = [];
      const labels = [];
      for (const [datasetIndex, dataset] of chart.data.datasets.entries()) {
        if (!chart.isDatasetVisible(datasetIndex)) continue;
        const points = chart.getDatasetMeta(datasetIndex).data;
        const endpointIndex = dataset.data.length - 1;
        const endpoint = pointLabel(dataset, points, endpointIndex);
        const peak = dataset.peakIndex === endpointIndex ? endpoint : pointLabel(dataset, points, dataset.peakIndex);
        if (endpoint) {
          endpoints.push(endpoint);
          if (endpoint !== peak) labels.push(endpoint);
        }
        if (peak) {
          peaks.push(peak);
          labels.push({...peak, text: `${peakLabel} ${peak.text}`});
        }
      }
      if (!labels.length) {
        chart.canvas.removeAttribute('aria-description');
        return;
      }

      endpoints.sort((a, b) => a.point.y - b.point.y);
      const describe = entries => entries.map(({dataset, text}) => `${dataset.label} ${text}${unit}`).join('，');
      const latestText = endpoints.length ? `${description}${describe(endpoints)}. ` : '';
      chart.canvas.setAttribute('aria-description', `${latestText}${peakDescription}${describe(peaks)}.`);

      labels.sort((a, b) => a.point.y - b.point.y);
      const {ctx, chartArea} = chart;
      const inset = Math.min(8, (chartArea.bottom - chartArea.top) / 2);
      const top = chartArea.top + inset;
      const bottom = chartArea.bottom - inset;
      const spacing = Math.min(16, (bottom - top) / Math.max(1, labels.length - 1));
      let nextY = top;
      ctx.save();
      ctx.font = '700 13px system-ui, sans-serif';
      ctx.textAlign = 'right';
      ctx.textBaseline = 'middle';
      ctx.lineWidth = 3;
      ctx.lineJoin = 'round';
      ctx.strokeStyle = '#0c1a21';
      for (const [index, {dataset, point, text}] of labels.entries()) {
        const width = ctx.measureText(text).width;
        const minX = chartArea.left + width + 4;
        const leftOfPoint = point.x - 7;
        const x = Math.min(chartArea.right - 4, leftOfPoint >= minX ? leftOfPoint : point.x + width + 7);
        const maxY = bottom - (labels.length - index - 1) * spacing;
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

  function makeChart(canvas, yTitle = 'Crossings') {
    return new Chart(canvas, {
      type: 'line',
      data: {datasets: []},
      plugins: [chartLabels],
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        parsing: false,
        interaction: {mode: 'index', intersect: false},
        elements: {point: {radius: 0, hoverRadius: 4}, line: {borderWidth: 2.5, tension: 0.25}},
        plugins: {
          legend: {display: false},
          [chartLabels.id]: {description: '最近完成時段，', unit: ' 人', peakLabel: '峰值', peakDescription: '各曲線最高值，'},
        },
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
            title: {display: true, text: yTitle, color: '#b8cbd7'},
            grid: {color: '#9eb8ca22'},
          },
        },
      },
    });
  }

  function getChart(canvas, yTitle) {
    if (!charts.has(canvas)) charts.set(canvas, makeChart(canvas, yTitle));
    return charts.get(canvas);
  }

  function updateChart(chart, datasets, {min, max}) {
    for (const dataset of datasets) {
      dataset.peakIndex = dataset.data.reduce((highest, {y}, index, points) => {
        const isHighest = Number.isFinite(y) && (highest < 0 || y >= points[highest].y);
        return isHighest ? index : highest;
      }, -1);
    }
    chart.data.datasets = datasets;
    const axis = chart.options.scales.x;
    axis.display = min !== undefined;
    axis.min = min;
    axis.max = max;
    chart.update();
  }

  function renderChart(direction, buckets, plotted, domain) {
    const id = 'traffic-' + direction.id;
    const chart = getChart(section.querySelector('#' + id + '-chart'));
    const datasets = plotted.map(row => ({
      label: row.label,
      borderColor: row.color,
      backgroundColor: row.color,
      pointRadius: ({dataIndex, dataset}) => dataIndex === dataset.peakIndex ? 4 : 0,
      data: buckets.map((bucket, index) => ({x: bucket * 1000, y: row.series[direction.field][index]})),
    }));
    updateChart(chart, datasets, domain);

    const legend = section.querySelector('#' + id + '-legend');
    legend.replaceChildren(...plotted.map(row => {
      const item = document.createElement('li');
      const swatch = document.createElement('i');
      swatch.style.setProperty('--series-color', row.color);
      swatch.setAttribute('aria-hidden', 'true');
      item.append(swatch, row.label);
      return item;
    }));
    section.querySelector('#' + id + '-empty').hidden = datasets.some(
      dataset => dataset.data.some(point => point.y > 0),
    );
  }

  function renderPeopleInPlay(buckets, completedCount, plotted, domain) {
    if (!pipCanvas) return;
    const chart = getChart(pipCanvas, 'Net crossings');
    const currentIndex = buckets.length > completedCount ? completedCount : -1;
    chart.options.plugins[chartLabels.id] = {
      description: currentIndex >= 0
        ? 'Net crossings in the current 20-minute interval, '
        : 'Net crossings in the latest completed interval, ',
      unit: '',
      peakLabel: 'Peak',
      peakDescription: 'Peak ',
    };
    const data = plotted.length ? buckets.map((bucket, index) => ({
      x: bucket * 1000,
      y: plotted.reduce((net, {series}) => net + series.a_to_b[index] - series.b_to_a[index], 0),
    })) : [];
    const datasets = data.length ? [{
      label: 'People in Play',
      borderColor: '#5ce08a', backgroundColor: '#5ce08a', tension: 0,
      pointRadius: ({dataIndex, dataset}) => dataIndex === currentIndex || dataIndex === dataset.peakIndex ? 4 : 0,
      segment: {borderDash: ({p1DataIndex}) => p1DataIndex === currentIndex ? [5, 4] : undefined},
      data,
    }] : [];
    updateChart(chart, datasets, domain);
    section.querySelector('#traffic-pip-empty').hidden = data.length > 0;
  }

  function reportAge(lastSeen, now) {
    if (!lastSeen) return 'Never';
    const seconds = Math.max(0, now - lastSeen);
    if (seconds < 90) return Math.round(seconds) + ' s ago';
    if (seconds < 5400) return Math.round(seconds / 60) + ' min ago';
    return new Date(lastSeen * 1000).toLocaleString();
  }

  function renderTable(rows, now, completedCount) {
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
        count.textContent = numbers.format(sum(row.series?.[field].slice(0, completedCount) ?? []));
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

      const buckets = series.buckets.filter(bucket => bucket <= series.now);
      const completedBuckets = buckets.filter(bucket => bucket + series.bucket_seconds <= series.now);
      const domain = buckets.length ? {
        min: buckets[0] * 1000,
        max: buckets.length === 1 ? (buckets[0] + series.bucket_seconds) * 1000 - 1 : buckets.at(-1) * 1000,
      } : {};
      const colorByName = new Map(
        Object.keys(series.sources).map((name, index) => [name, colors[index % colors.length]]),
      );
      const rows = sources
        .filter(source => visibleStations.has(source.name))
        .map(source => ({
          ...source,
          label: source.label || source.name,
          color: colorByName.get(source.name),
          series: series.sources[source.name],
        }));

      renderTable(rows, series.now, completedBuckets.length);
      rendered = true;
      if (typeof Chart !== 'function') {
        status.textContent = 'Charts could not load. The source table is up to date.';
        status.dataset.error = 'true';
        return;
      }

      const plotted = rows.filter(row => row.series);
      for (const direction of directions) renderChart(direction, completedBuckets, plotted, domain);
      renderPeopleInPlay(buckets, completedBuckets.length, plotted, domain);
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
