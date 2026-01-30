/**
 * BMS Monitor - Frontend Application
 * Modern JavaScript with ES6+ features, WebSocket for real-time updates
 */

class BMSMonitor {
    constructor() {
        this.ws = null;
        this.reconnectAttempts = 0;
        this.maxReconnectAttempts = 10;
        this.reconnectDelay = 1000;
        this.data = {};
        this.nodeId = 1; // Default node ID
        this.sparklineData = {
            voltage: [],
            current: []
        };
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

        // Update timestamp
        document.getElementById('lastUpdate').textContent =
            `Last update: ${new Date().toLocaleTimeString()}`;
    }

    handleFullUpdate(data) {
        this.data = data;

        // Find first node
        const nodeIds = Object.keys(data);
        if (nodeIds.length > 0) {
            this.nodeId = parseInt(nodeIds[0]);
            const nodeData = data[this.nodeId];

            if (nodeData && nodeData.values) {
                this.updateOverviewCards(nodeData.values);
                this.updateCellVoltages(nodeData.values);
                this.updateTemperatures(nodeData.values);
                this.updateControls(nodeData.values);
                this.updateValuesTable(nodeData.values);
            }
        }
    }

    handleValueUpdate(nodeId, name, valueData) {
        // Update local data
        if (!this.data[nodeId]) {
            this.data[nodeId] = { values: {} };
        }
        this.data[nodeId].values[name] = valueData;

        // Update specific UI element based on name
        this.updateSingleValue(name, valueData);

        // Highlight updated row in table
        const row = document.querySelector(`tr[data-name="${name}"]`);
        if (row) {
            row.classList.add('value-updated');
            setTimeout(() => row.classList.remove('value-updated'), 500);
        }
    }

    // UI Updates
    updateOverviewCards(values) {
        // Battery Voltage
        if (values.battery_voltage) {
            const voltage = values.battery_voltage.scaled_value ?? values.battery_voltage.value;
            this.updateElement('batteryVoltage', this.formatValue(voltage, 1));
            this.addSparklinePoint('voltage', voltage);
            this.drawSparkline('voltageSparkline', this.sparklineData.voltage, '#8b5cf6');
        }

        // Battery Current
        if (values.battery_current) {
            const current = values.battery_current.scaled_value ?? values.battery_current.value;
            this.updateElement('batteryCurrent', this.formatValue(current, 1));
            this.addSparklinePoint('current', current);
            this.drawSparkline('currentSparkline', this.sparklineData.current, '#f59e0b');
        }

        // State of Charge
        if (values.state_of_charge) {
            const soc = values.state_of_charge.value;
            this.updateElement('stateOfCharge', Math.round(soc));
            document.getElementById('socProgress').style.width = `${soc}%`;
        }

        // State of Health
        if (values.state_of_health) {
            const soh = values.state_of_health.value;
            this.updateElement('stateOfHealth', Math.round(soh));
            document.getElementById('sohProgress').style.width = `${soh}%`;
        }
    }

    updateCellVoltages(values) {
        const container = document.getElementById('cellVoltages');
        const cellValues = Object.entries(values)
            .filter(([name]) => name.startsWith('cell_voltage_'))
            .sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }));

        // Update cell count badge
        document.getElementById('cellCount').textContent = `${cellValues.length} Cells`;

        container.innerHTML = cellValues.map(([name, data]) => {
            const voltage = data.value ?? 0;
            const cellNum = name.replace('cell_voltage_', '');
            const percentage = this.calculateCellPercentage(voltage);
            const status = this.getCellStatus(voltage);

            return `
                <div class="cell-item ${status}">
                    <div class="cell-name">Cell ${cellNum}</div>
                    <div class="cell-value">${voltage} mV</div>
                    <div class="cell-bar">
                        <div class="cell-bar-fill" style="width: ${percentage}%"></div>
                    </div>
                </div>
            `;
        }).join('');
    }

    calculateCellPercentage(voltage) {
        const min = 2500;
        const max = 4200;
        return Math.max(0, Math.min(100, ((voltage - min) / (max - min)) * 100));
    }

    getCellStatus(voltage) {
        if (voltage < 3000) return 'danger';
        if (voltage < 3200) return 'warning';
        return '';
    }

    updateTemperatures(values) {
        const container = document.getElementById('temperatures');
        const tempValues = Object.entries(values)
            .filter(([name]) => name.startsWith('cell_temperature_'))
            .sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }));

        container.innerHTML = tempValues.map(([name, data]) => {
            const rawTemp = data.value ?? 0;
            const scale = data.scale ?? 0.1;
            const temp = (rawTemp * scale).toFixed(1);
            const tempNum = name.replace('cell_temperature_', '');
            const status = this.getTempStatus(parseFloat(temp));

            return `
                <div class="temp-item ${status}">
                    <span class="temp-icon">${this.getTempIcon(parseFloat(temp))}</span>
                    <div class="temp-info">
                        <div class="temp-label">Sensor ${tempNum}</div>
                        <div class="temp-value">${temp} °C</div>
                    </div>
                </div>
            `;
        }).join('');
    }

    getTempStatus(temp) {
        if (temp > 45) return 'hot';
        if (temp > 35) return 'warm';
        if (temp < 10) return 'cold';
        return '';
    }

    getTempIcon(temp) {
        if (temp > 45) return '🔥';
        if (temp > 35) return '🌡️';
        if (temp < 10) return '❄️';
        return '🌡️';
    }

    updateControls(values) {
        // Charge Enable
        if (values.charge_enable) {
            document.getElementById('chargeEnable').checked = values.charge_enable.value === 1;
        }

        // Discharge Enable
        if (values.discharge_enable) {
            document.getElementById('dischargeEnable').checked = values.discharge_enable.value === 1;
        }

        // Max Charge Current
        if (values.max_charge_current) {
            document.getElementById('maxChargeCurrent').value = values.max_charge_current.value;
        }

        // Max Discharge Current
        if (values.max_discharge_current) {
            document.getElementById('maxDischargeCurrent').value = values.max_discharge_current.value;
        }
    }

    updateValuesTable(values) {
        const tbody = document.getElementById('valuesTableBody');
        const filter = document.getElementById('valueFilter').value;

        const filteredValues = Object.entries(values).filter(([_, data]) => {
            if (filter === 'read') return data.operation === 'read';
            if (filter === 'write') return data.operation === 'write';
            return true;
        });

        tbody.innerHTML = filteredValues.map(([name, data]) => {
            const displayValue = data.scaled_value ?? data.value ?? '--';
            const formattedValue = typeof displayValue === 'number'
                ? this.formatValue(displayValue, 2)
                : displayValue;
            const lastUpdate = data.last_update
                ? new Date(data.last_update).toLocaleTimeString()
                : '--';
            const status = this.getValueStatus(data);

            return `
                <tr data-name="${name}">
                    <td><strong>${name}</strong></td>
                    <td class="value-cell">${formattedValue}</td>
                    <td>${data.unit || '--'}</td>
                    <td>${data.description || '--'}</td>
                    <td>${lastUpdate}</td>
                    <td><span class="status-badge ${status.class}">${status.text}</span></td>
                </tr>
            `;
        }).join('');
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

    updateSingleValue(name, data) {
        const nodeData = this.data[this.nodeId];
        if (!nodeData) return;

        // Update specific elements based on name
        switch (name) {
            case 'battery_voltage':
                this.updateElement('batteryVoltage', this.formatValue(data.scaled_value ?? data.value, 1));
                this.addSparklinePoint('voltage', data.scaled_value ?? data.value);
                this.drawSparkline('voltageSparkline', this.sparklineData.voltage, '#8b5cf6');
                break;
            case 'battery_current':
                this.updateElement('batteryCurrent', this.formatValue(data.scaled_value ?? data.value, 1));
                this.addSparklinePoint('current', data.scaled_value ?? data.value);
                this.drawSparkline('currentSparkline', this.sparklineData.current, '#f59e0b');
                break;
            case 'state_of_charge':
                this.updateElement('stateOfCharge', Math.round(data.value));
                document.getElementById('socProgress').style.width = `${data.value}%`;
                break;
            case 'state_of_health':
                this.updateElement('stateOfHealth', Math.round(data.value));
                document.getElementById('sohProgress').style.width = `${data.value}%`;
                break;
        }

        // Update table row
        if (nodeData.values) {
            nodeData.values[name] = data;
            this.updateTableRow(name, data);
        }

        // Update cell voltages and temperatures if applicable
        if (name.startsWith('cell_voltage_') || name.startsWith('cell_temperature_')) {
            this.updateCellVoltages(nodeData.values);
            this.updateTemperatures(nodeData.values);
        }
    }

    updateTableRow(name, data) {
        const row = document.querySelector(`tr[data-name="${name}"]`);
        if (row) {
            const displayValue = data.scaled_value ?? data.value ?? '--';
            const formattedValue = typeof displayValue === 'number'
                ? this.formatValue(displayValue, 2)
                : displayValue;
            const lastUpdate = data.last_update
                ? new Date(data.last_update).toLocaleTimeString()
                : '--';
            const status = this.getValueStatus(data);

            row.cells[1].textContent = formattedValue;
            row.cells[4].textContent = lastUpdate;
            row.cells[5].innerHTML = `<span class="status-badge ${status.class}">${status.text}</span>`;
        }
    }

    // Sparkline Drawing
    addSparklinePoint(key, value) {
        if (value === null || value === undefined) return;

        this.sparklineData[key].push(value);
        if (this.sparklineData[key].length > this.maxSparklinePoints) {
            this.sparklineData[key].shift();
        }
    }

    drawSparkline(containerId, data, color) {
        const container = document.getElementById(containerId);
        if (!container || data.length < 2) return;

        const width = container.clientWidth || 200;
        const height = container.clientHeight || 40;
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
    updateElement(id, value) {
        const el = document.getElementById(id);
        if (el && el.textContent !== String(value)) {
            el.textContent = value;
            el.classList.add('value-updated');
            setTimeout(() => el.classList.remove('value-updated'), 500);
        }
    }

    formatValue(value, decimals = 2) {
        if (value === null || value === undefined) return '--';
        if (typeof value === 'number') {
            return value.toFixed(decimals);
        }
        return value;
    }

    // Event Listeners
    setupEventListeners() {
        // Filter change
        window.filterValues = () => {
            const nodeData = this.data[this.nodeId];
            if (nodeData && nodeData.values) {
                this.updateValuesTable(nodeData.values);
            }
        };

        // Toggle handlers
        window.handleToggle = (name, checked) => {
            this.sendWriteCommand(name, checked ? 1 : 0);
        };

        // Set value handlers
        window.handleSetValue = (name, value) => {
            const numValue = parseFloat(value);
            if (!isNaN(numValue)) {
                this.sendWriteCommand(name, numValue);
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
            case 'success': return '✓';
            case 'error': return '✕';
            case 'warning': return '⚠';
            default: return 'ℹ';
        }
    }
}

// Initialize application when DOM is ready
document.addEventListener('DOMContentLoaded', () => {
    window.bmsMonitor = new BMSMonitor();
});
