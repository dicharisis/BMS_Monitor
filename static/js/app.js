/**
 * BMS Monitor - Frontend Application
 * Tab-based category layout with data decomposition support
 */

class BMSMonitor {
    constructor() {
        this.ws = null;
        this.reconnectAttempts = 0;
        this.maxReconnectAttempts = 10;
        this.reconnectDelay = 1000;
        this.data = {};
        this.nodeId = 1;
        this.nodesInfo = [];
        this.categories = [];
        this.tabs = [];
        this.activeTabIndex = 0;
        this.sparklineData = {};
        this.maxSparklinePoints = 50;

        this.init();
    }

    init() {
        this.connectWebSocket();
        this.setupEventListeners();
    }

    // WebSocket Connection
    connectWebSocket() {
        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const wsUrl = `${protocol}//${window.location.host}/ws`;

        try {
            this.ws = new WebSocket(wsUrl);

            this.ws.onopen = () => {
                console.log('WebSocket connected');
                this.reconnectAttempts = 0;
                this.updateConnectionStatus('connected');
            };

            this.ws.onmessage = (event) => {
                const message = JSON.parse(event.data);
                this.handleMessage(message);
            };

            this.ws.onclose = () => {
                console.log('WebSocket disconnected');
                this.updateConnectionStatus('disconnected');
                this.scheduleReconnect();
            };

            this.ws.onerror = (error) => {
                console.error('WebSocket error:', error);
                this.updateConnectionStatus('disconnected');
            };

        } catch (error) {
            console.error('Failed to create WebSocket:', error);
            this.scheduleReconnect();
        }
    }

    scheduleReconnect() {
        if (this.reconnectAttempts < this.maxReconnectAttempts) {
            this.reconnectAttempts++;
            const delay = this.reconnectDelay * Math.pow(2, this.reconnectAttempts - 1);
            console.log(`Reconnecting in ${delay}ms (attempt ${this.reconnectAttempts})`);
            setTimeout(() => this.connectWebSocket(), delay);
        } else {
            this.showToast('Connection lost. Please refresh the page.', 'error');
        }
    }

    updateConnectionStatus(status) {
        const statusEl = document.getElementById('connectionStatus');
        const textEl = statusEl.querySelector('.status-text');

        statusEl.className = `connection-status ${status}`;

        switch (status) {
            case 'connected':
                textEl.textContent = 'Connected';
                break;
            case 'disconnected':
                textEl.textContent = 'Disconnected';
                break;
            default:
                textEl.textContent = 'Connecting...';
        }
    }

    // Message Handling
    handleMessage(message) {
        switch (message.type) {
            case 'initial':
                // Store node info, categories and tabs from initial message
                if (message.nodes_info) {
                    this.nodesInfo = message.nodes_info;
                }
                if (message.categories) {
                    this.categories = message.categories;
                }
                if (message.tabs) {
                    this.tabs = message.tabs;
                }
                this.buildDeviceBanner();
                this.buildTabUI();
                this.handleFullUpdate(message.data);
                break;
            case 'full_update':
                this.handleFullUpdate(message.data);
                break;
            case 'update':
                this.handleValueUpdate(message.node_id, message.name, message.data);
                break;
            case 'ping':
                this.ws.send(JSON.stringify({ type: 'pong' }));
                break;
            case 'write_ack':
                this.showToast(`Value ${message.name} queued for writing`, 'success');
                break;
        }

        document.getElementById('lastUpdate').textContent =
            `Last update: ${new Date().toLocaleTimeString()}`;
    }

    // Build the device info banner showing node identity and category
    buildDeviceBanner() {
        const bannerEl = document.getElementById('deviceBanner');
        if (!bannerEl || !this.nodesInfo.length) return;

        bannerEl.innerHTML = this.nodesInfo.map(node => {
            const category = node.device_category || 'Unknown Device';
            const name = node.name || `Node ${node.node_id}`;
            const nodeData = this.data[node.node_id];
            const connected = nodeData && nodeData.is_connected;
            const statusClass = connected ? 'device-online' : 'device-pending';
            const statusText = connected ? 'ONLINE' : 'WAITING';

            return `
                <div class="device-card">
                    <div class="device-card-left">
                        <span class="device-category-label">${this.escapeHtml(category)}</span>
                        <span class="device-node-name">${this.escapeHtml(name)}</span>
                    </div>
                    <div class="device-card-right">
                        <span class="device-node-id">Node ${node.node_id}</span>
                        <span class="device-status ${statusClass}">${statusText}</span>
                    </div>
                </div>
            `;
        }).join('');
    }

    // Build the tab navigation and content panes from categories
    buildTabUI() {
        const navEl = document.getElementById('tabNavigation');
        const contentEl = document.getElementById('tabContentContainer');

        if (!this.tabs.length) return;

        // Build tab buttons
        navEl.innerHTML = this.tabs.map((tab, i) => `
            <button class="tab-button ${i === 0 ? 'active' : ''}"
                    data-tab-index="${i}"
                    onclick="bmsMonitor.switchTab(${i})">
                ${tab.tab_label}
            </button>
        `).join('');

        // Build tab panes - one category per tab, full width
        contentEl.innerHTML = this.tabs.map((tab, i) => `
            <div class="tab-pane ${i === 0 ? 'active' : ''}" data-tab-index="${i}">
                ${tab.categories.map(cat => `
                    <section class="category-panel" data-category="${this.escapeHtml(cat)}">
                        <div class="category-panel-header">
                            <div class="category-panel-indicator"></div>
                            <h3>${this.escapeHtml(cat)}</h3>
                            <span class="category-item-count" id="cat-count-${this.slugify(cat)}">0 items</span>
                        </div>
                        <div class="category-grid" id="cat-${this.slugify(cat)}">
                            <!-- Dynamically populated -->
                        </div>
                    </section>
                `).join('')}
            </div>
        `).join('');
    }

    switchTab(index) {
        this.activeTabIndex = index;

        // Update button states
        document.querySelectorAll('.tab-button').forEach(btn => {
            btn.classList.toggle('active', parseInt(btn.dataset.tabIndex) === index);
        });

        // Update pane visibility
        document.querySelectorAll('.tab-pane').forEach(pane => {
            pane.classList.toggle('active', parseInt(pane.dataset.tabIndex) === index);
        });
    }

    handleFullUpdate(data) {
        this.data = data;

        const nodeIds = Object.keys(data);
        if (nodeIds.length > 0) {
            this.nodeId = parseInt(nodeIds[0]);
            const nodeData = data[this.nodeId];

            // Refresh device banner status indicators
            this.buildDeviceBanner();

            if (nodeData && nodeData.values) {
                this.updateAllCategories(nodeData.values);
                this.updateValuesTable(nodeData.values);
            }
        }
    }

    handleValueUpdate(nodeId, name, valueData) {
        if (!this.data[nodeId]) {
            this.data[nodeId] = { values: {} };
        }
        this.data[nodeId].values[name] = valueData;

        // Update the category section that contains this value
        const category = valueData.category || 'Uncategorized';
        const containerId = `cat-${this.slugify(category)}`;
        const container = document.getElementById(containerId);
        if (container) {
            // Collect all values for this category and re-render
            const catValues = {};
            const nodeData = this.data[this.nodeId];
            if (nodeData && nodeData.values) {
                for (const [n, v] of Object.entries(nodeData.values)) {
                    if ((v.category || 'Uncategorized') === category) {
                        catValues[n] = v;
                    }
                }
            }
            this.renderCategoryContent(containerId, category, catValues);
        }

        // Update table row
        this.updateTableRow(name, valueData);

        // Highlight updated row
        const row = document.querySelector(`tr[data-name="${name}"]`);
        if (row) {
            row.classList.add('value-updated');
            setTimeout(() => row.classList.remove('value-updated'), 500);
        }
    }

    // Render all categories with current data
    updateAllCategories(values) {
        // Group values by category
        const byCategory = {};
        for (const [name, data] of Object.entries(values)) {
            const cat = data.category || 'Uncategorized';
            if (!byCategory[cat]) byCategory[cat] = {};
            byCategory[cat][name] = data;
        }

        // Render each category section
        for (const cat of this.categories) {
            const containerId = `cat-${this.slugify(cat)}`;
            const catValues = byCategory[cat] || {};
            this.renderCategoryContent(containerId, cat, catValues);
        }
    }

    // Render content for a single category
    renderCategoryContent(containerId, category, values) {
        const container = document.getElementById(containerId);
        if (!container) return;

        const entries = Object.entries(values);
        if (entries.length === 0) {
            container.innerHTML = '<div class="category-empty">No data</div>';
            return;
        }

        let html = '';
        let itemCount = 0;

        for (const [name, data] of entries) {
            // Decomposed bits: each bit becomes its own separate entity
            if (data.decomposed && data.decomposed.length > 0) {
                // Show the parent register as a compact header
                html += this.renderRegisterHeader(name, data);
                itemCount++;
                // Each bit is a standalone card
                for (const bit of data.decomposed) {
                    html += this.renderBitEntity(name, bit);
                    itemCount++;
                }
            } else if (data.operation === 'write') {
                html += this.renderWriteControl(name, data);
                itemCount++;
            } else {
                html += this.renderReadValue(name, data);
                itemCount++;
            }
        }

        container.innerHTML = html;

        // Update item count badge
        const countEl = document.getElementById(`cat-count-${this.slugify(category)}`);
        if (countEl) countEl.textContent = `${itemCount} items`;

        // Re-attach event listeners for controls
        this.attachControlListeners(container);
    }

    // Render a standard read value
    renderReadValue(name, data) {
        const displayValue = data.scaled_value ?? data.value ?? '--';
        const formattedValue = typeof displayValue === 'number'
            ? this.formatValue(displayValue, 2) : displayValue;
        const unit = data.unit || '';
        const status = this.getValueStatus(data);

        // Add sparkline data
        if (typeof displayValue === 'number') {
            if (!this.sparklineData[name]) this.sparklineData[name] = [];
            this.sparklineData[name].push(displayValue);
            if (this.sparklineData[name].length > this.maxSparklinePoints) {
                this.sparklineData[name].shift();
            }
        }

        return `
            <div class="value-item" data-name="${name}">
                <div class="value-item-header">
                    <span class="value-item-name">${data.description || name}</span>
                    <span class="status-badge ${status.class}">${status.text}</span>
                </div>
                <div class="value-item-body">
                    <span class="value-item-number">${formattedValue}</span>
                    <span class="value-item-unit">${unit}</span>
                </div>
                ${this.sparklineData[name] && this.sparklineData[name].length > 1
                    ? `<div class="value-sparkline" id="spark-${name}"></div>`
                    : ''}
            </div>
        `;
    }

    // Render a compact register header for a decomposed value
    renderRegisterHeader(name, data) {
        const rawValue = data.value ?? 0;
        const binaryStr = (rawValue >>> 0).toString(2).padStart(8, '0');
        const status = this.getValueStatus(data);

        return `
            <div class="register-header" data-name="${name}">
                <div class="register-header-left">
                    <span class="register-led ${status.class}"></span>
                    <span class="register-title">${data.description || name}</span>
                </div>
                <div class="register-header-right">
                    <span class="register-raw">0x${rawValue.toString(16).toUpperCase().padStart(4, '0')}</span>
                    <span class="register-binary">${binaryStr}</span>
                </div>
            </div>
        `;
    }

    // Render a single bit/field as a standalone entity card
    renderBitEntity(parentName, bit) {
        const numBits = bit.num_bits || 1;

        if (numBits > 1) {
            // Multi-bit field: display as a numeric uint value
            return `
                <div class="bit-entity bit-entity-multibit" data-name="${parentName}.${bit.name}">
                    <div class="bit-entity-header">
                        <span class="bit-entity-label">${bit.description || bit.name}</span>
                    </div>
                    <div class="bit-entity-body-numeric">
                        <span class="bit-entity-number">${bit.computed_value}</span>
                    </div>
                    <div class="bit-entity-footer">
                        <span class="bit-entity-address">BITS ${bit.bit}:${bit.bit + numBits - 1}</span>
                        <span class="bit-entity-raw">raw: ${bit.bit_value}</span>
                    </div>
                </div>
            `;
        }

        // Single-bit field: binary ON/OFF display
        const isActive = bit.bit_value === 1;
        const stateClass = isActive ? 'bit-entity-active' : 'bit-entity-inactive';
        const isFault = bit.name.includes('fault') || bit.name.includes('shutdown') || bit.name.includes('fail') || bit.name.includes('short');
        const faultClass = isFault && isActive ? 'bit-entity-alarm' : '';

        return `
            <div class="bit-entity ${stateClass} ${faultClass}" data-name="${parentName}.${bit.name}">
                <div class="bit-entity-header">
                    <span class="bit-entity-label">${bit.description || bit.name}</span>
                    <span class="bit-entity-state">${isActive ? 'ON' : 'OFF'}</span>
                </div>
                <div class="bit-entity-footer">
                    <span class="bit-entity-address">BIT ${bit.bit}</span>
                    <span class="bit-entity-value">${bit.computed_value}</span>
                </div>
            </div>
        `;
    }

    // Render a write control
    renderWriteControl(name, data) {
        const isToggle = name.includes('enable');
        const currentValue = data.value ?? data.default_value ?? 0;

        if (isToggle) {
            const checked = currentValue === 1 ? 'checked' : '';
            return `
                <div class="control-item" data-name="${name}">
                    <label class="toggle-label">
                        <span>${data.description || name}</span>
                        <div class="toggle-switch">
                            <input type="checkbox" ${checked}
                                   data-write-name="${name}"
                                   data-write-type="toggle">
                            <span class="toggle-slider"></span>
                        </div>
                    </label>
                </div>
            `;
        } else {
            const unit = data.unit || '';
            const min = data.min_value ?? '';
            const max = data.max_value ?? '';
            return `
                <div class="control-item input-control" data-name="${name}">
                    <label>${data.description || name}${unit ? ` (${unit})` : ''}</label>
                    <div class="input-group">
                        <input type="number"
                               value="${currentValue}"
                               ${min !== '' ? `min="${min}"` : ''}
                               ${max !== '' ? `max="${max}"` : ''}
                               step="0.1"
                               data-write-name="${name}"
                               data-write-type="number">
                        <button data-write-name="${name}" data-write-type="set-btn">Set</button>
                    </div>
                </div>
            `;
        }
    }

    // Attach event listeners to dynamically created controls
    attachControlListeners(container) {
        // Toggle switches
        container.querySelectorAll('input[data-write-type="toggle"]').forEach(input => {
            input.addEventListener('change', (e) => {
                const name = e.target.dataset.writeName;
                this.sendWriteCommand(name, e.target.checked ? 1 : 0);
            });
        });

        // Set buttons
        container.querySelectorAll('button[data-write-type="set-btn"]').forEach(btn => {
            btn.addEventListener('click', (e) => {
                const name = e.target.dataset.writeName;
                const input = container.querySelector(`input[data-write-name="${name}"][data-write-type="number"]`);
                if (input) {
                    const numValue = parseFloat(input.value);
                    if (!isNaN(numValue)) {
                        this.sendWriteCommand(name, numValue);
                    }
                }
            });
        });

        // Draw sparklines after DOM is updated
        requestAnimationFrame(() => {
            for (const [name, points] of Object.entries(this.sparklineData)) {
                if (points.length > 1) {
                    this.drawSparkline(`spark-${name}`, points, '#26c6da');
                }
            }
        });
    }

    // Values Table
    updateValuesTable(values) {
        const tbody = document.getElementById('valuesTableBody');
        const filter = document.getElementById('valueFilter').value;

        const filteredValues = Object.entries(values).filter(([_, data]) => {
            if (filter === 'read') return data.operation === 'read';
            if (filter === 'write') return data.operation === 'write';
            return true;
        });

        let rows = [];
        for (const [name, data] of filteredValues) {
            const displayValue = data.scaled_value ?? data.value ?? '--';
            const formattedValue = typeof displayValue === 'number'
                ? this.formatValue(displayValue, 2) : displayValue;
            const lastUpdate = data.last_update
                ? new Date(data.last_update).toLocaleTimeString() : '--';
            const status = this.getValueStatus(data);
            const category = data.category || '--';

            rows.push(`
                <tr data-name="${name}">
                    <td><strong>${name}</strong></td>
                    <td class="value-cell">${formattedValue}</td>
                    <td>${data.unit || '--'}</td>
                    <td>${this.escapeHtml(category)}</td>
                    <td>${data.description || '--'}</td>
                    <td>${lastUpdate}</td>
                    <td><span class="status-badge ${status.class}">${status.text}</span></td>
                </tr>
            `);

            // If decomposed, add sub-rows for each bit/field
            if (data.decomposed) {
                for (const bit of data.decomposed) {
                    const numBits = bit.num_bits || 1;
                    let displayVal, statusBadge;

                    if (numBits > 1) {
                        // Multi-bit: show numeric value
                        displayVal = `${bit.computed_value} (raw: ${bit.bit_value})`;
                        statusBadge = `<span class="status-badge ok">${bit.bit_value}</span>`;
                    } else {
                        // Single-bit: show ON/OFF
                        const bitActive = bit.bit_value === 1;
                        displayVal = `${bitActive ? 'ON' : 'OFF'} (${bit.computed_value})`;
                        statusBadge = `<span class="status-badge ${bitActive ? 'ok' : 'stale'}">${bitActive ? 'Active' : 'Inactive'}</span>`;
                    }

                    rows.push(`
                        <tr data-name="${name}.${bit.name}" class="decomposed-row">
                            <td class="indent">${bit.name}</td>
                            <td class="value-cell">${displayVal}</td>
                            <td>--</td>
                            <td>${this.escapeHtml(category)}</td>
                            <td>${bit.description}</td>
                            <td>${lastUpdate}</td>
                            <td>${statusBadge}</td>
                        </tr>
                    `);
                }
            }
        }

        tbody.innerHTML = rows.join('');
    }

    updateTableRow(name, data) {
        const row = document.querySelector(`tr[data-name="${name}"]`);
        if (row) {
            const displayValue = data.scaled_value ?? data.value ?? '--';
            const formattedValue = typeof displayValue === 'number'
                ? this.formatValue(displayValue, 2) : displayValue;
            const lastUpdate = data.last_update
                ? new Date(data.last_update).toLocaleTimeString() : '--';
            const status = this.getValueStatus(data);

            row.cells[1].textContent = formattedValue;
            row.cells[5].textContent = lastUpdate;
            row.cells[6].innerHTML = `<span class="status-badge ${status.class}">${status.text}</span>`;
        }
    }

    getValueStatus(data) {
        if (data.last_error) {
            return { class: 'error', text: 'Error' };
        }
        if (!data.last_update) {
            return { class: 'stale', text: 'No Data' };
        }
        const age = Date.now() - new Date(data.last_update).getTime();
        if (age > 30000) {
            return { class: 'stale', text: 'Stale' };
        }
        return { class: 'ok', text: 'OK' };
    }

    // Sparkline Drawing
    drawSparkline(containerId, data, color) {
        const container = document.getElementById(containerId);
        if (!container || data.length < 2) return;

        const width = container.clientWidth || 200;
        const height = container.clientHeight || 30;
        const padding = 2;

        const min = Math.min(...data);
        const max = Math.max(...data);
        const range = max - min || 1;

        const points = data.map((value, index) => {
            const x = padding + (index / (data.length - 1)) * (width - 2 * padding);
            const y = height - padding - ((value - min) / range) * (height - 2 * padding);
            return `${x},${y}`;
        }).join(' ');

        container.innerHTML = `
            <svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none">
                <polyline
                    class="sparkline-path"
                    points="${points}"
                    style="stroke: ${color};"
                />
            </svg>
        `;
    }

    // Utility Functions
    formatValue(value, decimals = 2) {
        if (value === null || value === undefined) return '--';
        if (typeof value === 'number') {
            return value.toFixed(decimals);
        }
        return value;
    }

    escapeHtml(str) {
        const div = document.createElement('div');
        div.textContent = str;
        return div.innerHTML;
    }

    slugify(str) {
        return str.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/(^-|-$)/g, '');
    }

    // Event Listeners
    setupEventListeners() {
        window.filterValues = () => {
            const nodeData = this.data[this.nodeId];
            if (nodeData && nodeData.values) {
                this.updateValuesTable(nodeData.values);
            }
        };
    }

    sendWriteCommand(name, value) {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
            this.ws.send(JSON.stringify({
                type: 'write',
                node_id: this.nodeId,
                name: name,
                value: value
            }));
            this.showToast(`Sending ${name} = ${value}`, 'info');
        } else {
            this.showToast('Not connected to server', 'error');
        }
    }

    // Toast Notifications
    showToast(message, type = 'info') {
        const container = document.getElementById('toastContainer');
        const toast = document.createElement('div');
        toast.className = `toast ${type}`;
        toast.innerHTML = `
            <span>${this.getToastIcon(type)}</span>
            <span>${message}</span>
        `;
        container.appendChild(toast);

        setTimeout(() => {
            toast.style.animation = 'slideIn 0.3s ease reverse';
            setTimeout(() => toast.remove(), 300);
        }, 3000);
    }

    getToastIcon(type) {
        switch (type) {
            case 'success': return '&#10003;';
            case 'error': return '&#10005;';
            case 'warning': return '&#9888;';
            default: return '&#8505;';
        }
    }
}

// Initialize application when DOM is ready
document.addEventListener('DOMContentLoaded', () => {
    window.bmsMonitor = new BMSMonitor();
});
