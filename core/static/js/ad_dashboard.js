    (() => {
      const CONFIG = {
        socketPath: '/wss/adminconsumer/',
        pollIntervalMs: 1000,
        historyLength: 60,
        logLimit: 100,
        reconnectBaseMs: 1000,
        reconnectMaxMs: 15000,
        authFailureCodes: [4401, 4403],
        loginUrl: '/admin-login/',
      };

      const STATUS_LABELS = {
        connecting: 'Connecting',
        reconnecting: 'Reconnecting',
        live: 'Live',
        paused: 'Paused',
        offline: 'Offline',
      };

      const SVG_NS = 'http://www.w3.org/2000/svg';

      const dom = {
        pill: document.getElementById('connection-pill'),
        connectionText: document.getElementById('connection-text'),
        adminName: document.getElementById('admin-name'),
        lastUpdate: document.getElementById('last-update'),
        pauseButton: document.getElementById('pause-button'),
        emptyState: document.getElementById('empty-state'),
        metrics: document.getElementById('metrics'),
        details: document.getElementById('details'),
        log: document.getElementById('log'),
      };

      const state = {
        socket: null,
        confirmed: false,
        paused: false,
        pollTimer: null,
        reconnectTimer: null,
        reconnectAttempts: 0,
        history: new Map(),
        previous: new Map(),
      };

      const el = (tag, className = '', text = '') => {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text) node.textContent = text;
        return node;
      };

      const isScalar = (value) => value === null || ['string', 'number', 'boolean'].includes(typeof value);
      const isPlainObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);

      const humanize = (key) =>
        String(key)
          .replace(/[_-]+/g, ' ')
          .replace(/([a-z])([A-Z])/g, '$1 $2')
          .replace(/^\w/, (char) => char.toUpperCase());

      const formatScalar = (value) => {
        if (value === null || value === undefined) return '—';
        if (typeof value === 'number') return value.toLocaleString(undefined, { maximumFractionDigits: 2 });
        if (typeof value === 'object') {
          const json = JSON.stringify(value);
          return json.length > 80 ? `${json.slice(0, 77)}...` : json;
        }
        return String(value);
      };

      const formatDelta = (delta) => {
        if (delta === 0) return 'No change';
        const sign = delta > 0 ? '+' : '';
        return `${sign}${delta.toLocaleString(undefined, { maximumFractionDigits: 2 })} since last update`;
      };

      const badge = (enabled) =>
        el('span', enabled ? 'badge badge-on' : 'badge badge-off', enabled ? 'Yes' : 'No');

      const cellFor = (value, tag = 'td') => {
        const cell = document.createElement(tag);
        if (typeof value === 'boolean') {
          cell.append(badge(value));
        } else {
          cell.textContent = formatScalar(value);
          if (typeof value === 'number') cell.className = 'num';
        }
        return cell;
      };

      const buildKeyValueTable = (object) => {
        const table = el('table');
        const body = document.createElement('tbody');
        Object.entries(object).forEach(([key, value]) => {
          const row = document.createElement('tr');
          const label = el('th', '', humanize(key));
          label.scope = 'row';
          row.append(label, cellFor(value));
          body.append(row);
        });
        table.append(body);
        return table;
      };

      const buildTable = (rows) => {
        const columns = [...new Set(rows.flatMap((row) => Object.keys(row)))];
        const table = el('table');

        const head = document.createElement('thead');
        const headRow = document.createElement('tr');
        columns.forEach((column) => {
          const header = el('th', '', humanize(column));
          header.scope = 'col';
          headRow.append(header);
        });
        head.append(headRow);

        const body = document.createElement('tbody');
        rows.forEach((row) => {
          const tr = document.createElement('tr');
          columns.forEach((column) => tr.append(cellFor(row[column])));
          body.append(tr);
        });

        table.append(head, body);
        return table;
      };

      const buildChips = (values) => {
        const list = el('ul', 'chips');
        values.forEach((value) => list.append(el('li', 'chip', formatScalar(value))));
        return list;
      };

      const buildStructure = (value) => {
        if (Array.isArray(value)) {
          if (value.length === 0) return el('p', 'muted', 'No entries');
          return value.every(isPlainObject) ? buildTable(value) : buildChips(value);
        }
        if (isPlainObject(value)) return buildKeyValueTable(value);
        return el('p', '', formatScalar(value));
      };

      const buildSection = (key, value) => {
        const card = el('section', 'card');
        card.append(el('h3', 'card-title', humanize(key)), buildStructure(value));
        return card;
      };

      const buildSparkline = (series) => {
        const svg = document.createElementNS(SVG_NS, 'svg');
        svg.setAttribute('class', 'metric-spark');
        svg.setAttribute('viewBox', '0 0 100 36');
        svg.setAttribute('preserveAspectRatio', 'none');
        svg.setAttribute('aria-hidden', 'true');
        if (series.length < 2) return svg;

        const min = Math.min(...series);
        const range = Math.max(...series) - min || 1;
        const step = 100 / (series.length - 1);
        const points = series
          .map((value, index) => `${(index * step).toFixed(2)},${(34 - ((value - min) / range) * 30).toFixed(2)}`)
          .join(' ');

        const line = document.createElementNS(SVG_NS, 'polyline');
        line.setAttribute('points', points);
        line.setAttribute('fill', 'none');
        line.setAttribute('stroke', 'currentColor');
        line.setAttribute('stroke-width', '2');
        line.setAttribute('stroke-linejoin', 'round');
        line.setAttribute('vector-effect', 'non-scaling-stroke');
        svg.append(line);
        return svg;
      };

      const pushHistory = (key, value) => {
        const series = state.history.get(key) ?? [];
        series.push(value);
        if (series.length > CONFIG.historyLength) series.shift();
        state.history.set(key, series);
        return series;
      };

      const buildMetric = (key, value) => {
        const card = el('article', 'metric');
        card.append(el('p', 'metric-label', humanize(key)));

        const valueNode = el('p', 'metric-value');
        if (typeof value === 'boolean') {
          valueNode.append(badge(value));
        } else {
          valueNode.textContent = formatScalar(value);
        }
        card.append(valueNode);

        if (typeof value === 'number') {
          const previous = state.previous.get(key);
          const delta = typeof previous === 'number' ? value - previous : 0;
          card.append(el('p', 'metric-delta', formatDelta(delta)), buildSparkline(pushHistory(key, value)));
        }

        state.previous.set(key, value);
        return card;
      };

      const renderCampStatus = (campstat) => {
        const now = new Date();
        dom.lastUpdate.dateTime = now.toISOString();
        dom.lastUpdate.textContent = now.toLocaleTimeString();

        const scalarEntries = [];
        const structuredEntries = [];

        if (Array.isArray(campstat)) {
          structuredEntries.push(['Records', campstat]);
        } else if (isPlainObject(campstat)) {
          Object.entries(campstat).forEach((entry) => {
            (isScalar(entry[1]) ? scalarEntries : structuredEntries).push(entry);
          });
        } else if (campstat !== null && isScalar(campstat)) {
          scalarEntries.push(['Status', campstat]);
        }

        dom.emptyState.hidden = scalarEntries.length + structuredEntries.length > 0;
        dom.metrics.replaceChildren(...scalarEntries.map(([key, value]) => buildMetric(key, value)));
        dom.details.replaceChildren(...structuredEntries.map(([key, value]) => buildSection(key, value)));
      };

      const addLog = (level, text) => {
        const item = el('li', 'log-item');
        item.dataset.level = level;
        item.append(el('time', 'log-time', new Date().toLocaleTimeString()), el('span', 'log-text', text));
        dom.log.prepend(item);
        while (dom.log.children.length > CONFIG.logLimit) dom.log.lastElementChild.remove();
      };

      const renderStatus = (status) => {
        dom.pill.dataset.state = status;
        dom.connectionText.textContent = STATUS_LABELS[status];
      };

      const send = (payload) => {
        if (state.socket?.readyState !== WebSocket.OPEN) return;
        state.socket.send(JSON.stringify(payload));
      };

      const requestCampStatus = () => send({ type: 'get_camp_status' });

      const stopPolling = () => {
        window.clearInterval(state.pollTimer);
        state.pollTimer = null;
      };

      const startPolling = () => {
        stopPolling();
        if (!state.confirmed || state.paused) return;
        requestCampStatus();
        state.pollTimer = window.setInterval(requestCampStatus, CONFIG.pollIntervalMs);
      };

      const handleMessage = (raw) => {
        let payload;
        try {
          payload = JSON.parse(raw);
        } catch {
          addLog('warn', 'Received a message that is not valid JSON.');
          return;
        }
        if (!payload || typeof payload !== 'object') return;

        switch (payload.type) {
          case 'admin_connected':
            state.confirmed = true;
            dom.adminName.textContent = payload.message ?? 'Admin connected';
            renderStatus(state.paused ? 'paused' : 'live');
            addLog('success', payload.message ?? 'Admin connected.');
            startPolling();
            break;
          case 'camp_status':
            renderCampStatus(payload.campstat);
            break;
          default:
            if (payload.message) addLog('info', payload.message);
        }
      };

      const scheduleReconnect = () => {
        state.reconnectAttempts += 1;
        const delay = Math.min(
          CONFIG.reconnectBaseMs * 2 ** (state.reconnectAttempts - 1),
          CONFIG.reconnectMaxMs,
        );
        addLog('warn', `Connection lost. Retrying in ${Math.round(delay / 1000)}s.`);
        window.clearTimeout(state.reconnectTimer);
        state.reconnectTimer = window.setTimeout(connect, delay);
      };

      const handleClose = (event) => {
        stopPolling();
        state.confirmed = false;
        state.socket = null;
        renderStatus('offline');

        if (CONFIG.authFailureCodes.includes(event.code)) {
          addLog('error', 'Session rejected. Redirecting to sign in.');
          window.location.assign(CONFIG.loginUrl);
          return;
        }
        scheduleReconnect();
      };

      const connect = () => {
        const scheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const socket = new WebSocket(`${scheme}//${window.location.host}${CONFIG.socketPath}`);
        state.socket = socket;
        renderStatus(state.reconnectAttempts > 0 ? 'reconnecting' : 'connecting');

        socket.addEventListener('open', () => {
          state.reconnectAttempts = 0;
          addLog('info', 'Socket connected. Waiting for admin confirmation.');
        });
        socket.addEventListener('message', (event) => handleMessage(event.data));
        socket.addEventListener('close', handleClose);
      };

      dom.pauseButton.addEventListener('click', () => {
        state.paused = !state.paused;
        dom.pauseButton.textContent = state.paused ? 'Resume' : 'Pause';
        if (state.paused) {
          stopPolling();
        } else {
          startPolling();
        }
        if (state.confirmed) renderStatus(state.paused ? 'paused' : 'live');
        addLog('info', state.paused ? 'Polling paused.' : 'Polling resumed.');
      });

      connect();
    })();
