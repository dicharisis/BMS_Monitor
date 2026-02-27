# BMS Monitor

A real-time Battery Management System (BMS) monitoring application with CANopen SDO client and modern web interface.

## Features

- **CANopen SDO Client**: Configurable SDO read/write operations via YAML configuration
- **PCAN Support**: Works with Peak Systems PCAN USB interfaces
- **Real-time Web Dashboard**: Modern, responsive UI with WebSocket updates
- **Data Logging**: CSV or JSON logging of configurable parameters
- **Thread-safe Architecture**: Concurrent CANopen communication and web serving
- **Simulation Mode**: Test without CAN hardware

## Project Structure

```
BMS_Monitor/
├── config/
│   ├── sdo_config.yaml          # SDO operations configuration
│   └── eds_config_tool/         # Web app for generating sdo_config.yaml
│       ├── app.py               # FastAPI server
│       ├── eds_parser.py        # CANopen EDS file parser
│       ├── index.html           # Single-page UI
│       └── requirements.txt
├── src/
│   ├── __init__.py
│   ├── canopen_client.py    # CANopen SDO client thread
│   ├── data_store.py        # Thread-safe data storage
│   ├── main.py              # Application entry point
│   └── web_server.py        # FastAPI web server
├── static/
│   ├── css/
│   │   └── styles.css       # Dashboard styles
│   └── js/
│       └── app.js           # Frontend application
├── templates/
│   └── index.html           # Dashboard HTML template
├── logs/                    # Data log files
├── requirements.txt
└── README.md
```

## Installation

1. Clone the repository:
```bash
git clone <repository-url>
cd BMS_Monitor
```

2. Create a virtual environment:
```bash
python -m venv venv
source venv/bin/activate  # Linux/macOS
# or
venv\Scripts\activate     # Windows
```

3. Install dependencies:
```bash
pip install -r requirements.txt
```

4. For PCAN support on Linux, install the PCAN driver:
```bash
# Download and install from Peak Systems website
# https://www.peak-system.com/linux/
```

## Usage

### Running with Hardware

```bash
python -m src.main -c config/sdo_config.yaml
```

### Running in Simulation Mode (No Hardware)

```bash
python -m src.main -c config/sdo_config.yaml --simulation
```

### Command Line Options

```
usage: python -m src.main [-h] [-c CONFIG] [-H HOST] [-p PORT] [-s] [-v]

options:
  -h, --help            Show help message
  -c, --config CONFIG   Path to YAML configuration file (default: config/sdo_config.yaml)
  -H, --host HOST       Web server host (default: 0.0.0.0)
  -p, --port PORT       Web server port (default: 8080)
  -s, --simulation      Run in simulation mode (no CAN hardware required)
  -v, --verbose         Enable verbose logging
```

### Accessing the Dashboard

Open your browser and navigate to:
```
http://localhost:8080
```

## EDS Config Tool

The **EDS Config Tool** is a browser-based helper app that generates the
`sdo_config.yaml` configuration file from a CANopen EDS (Electronic Data Sheet)
file. Instead of writing the YAML by hand, you upload the device's `.eds` file,
select which objects to monitor, tweak parameters, and download a ready-to-use
config.

### Installation

The tool shares the same dependencies as the main project. Install them once
from either requirements file:

```bash
pip install -r config/eds_config_tool/requirements.txt
```

### Starting the Tool

```bash
cd config/eds_config_tool
uvicorn app:app --host 0.0.0.0 --port 8888 --reload
```

Then open **http://localhost:8888** in your browser.

### Workflow

#### Step 1 – Upload an EDS File

1. Click **"Choose .eds file"** and select the EDS file for your CANopen device.
2. Click **"Parse EDS"**. The tool parses the file and populates the object list.

#### Step 2 – Configure the CAN Interface

Fill in the global settings at the top of the page:

| Field | Default | Description |
|-------|---------|-------------|
| Interface | `pcan` | CAN driver (`pcan`, `socketcan`, …) |
| Channel | `PCAN_USBBUS1` | Interface channel |
| Bitrate | `500000` | CAN bus bitrate in bps |
| Min SDO Interval | `0.015` | Minimum time between SDO requests (seconds) |

#### Step 3 – Select and Configure SDO Operations

The parsed object list shows every entry from the EDS file. For each object:

1. **Check the box** next to any object/subindex you want to monitor or control.
2. Adjust the fields that appear:
   - **Name** – Python-safe identifier used in the YAML and dashboard.
   - **Operation** – `read` (poll the device) or `write` (send a value).
   - **Poll Interval** – How often to read the value, in seconds (read ops only).
   - **Unit** – Display unit shown on the dashboard (e.g. `V`, `A`, `°C`).
   - **Scale** – Optional multiplier applied to the raw value before display.
   - **Min / Max** – Expected value range for out-of-range alerting.
   - **Log Enabled** – Toggle CSV/JSON logging for this parameter.
   - **Category** – Grouping label for the web dashboard.

#### Step 4 – Configure Logging

In the **Logging** section at the bottom:

| Field | Default | Description |
|-------|---------|-------------|
| Enabled | `true` | Enable data logging |
| File Path | `logs/canopen_data.log` | Output log path |
| Format | `csv` | `csv` or `json` |
| Buffer Size | `100` | Records buffered before flush |
| Flush Interval | `5.0` | Seconds between buffer flushes |

#### Step 5 – Generate and Download

Click **"Generate YAML"**. The browser downloads `sdo_config.yaml`. Place it in
the `config/` directory (replacing the existing file if present) and start the
main application:

```bash
python -m src.main -c config/sdo_config.yaml
```

### EDS Config Tool API

The tool also exposes a REST API if you need to automate config generation:

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/parse-eds` | POST | Upload a `.eds` file; returns parsed object dict as JSON |
| `/api/generate-yaml` | POST | Accept a JSON config payload; returns `sdo_config.yaml` |

Example – parse an EDS file from the command line:

```bash
curl -X POST http://localhost:8888/api/parse-eds \
     -F "file=@my_device.eds" | python -m json.tool
```

---

## Configuration

The SDO operations are configured via YAML file (`config/sdo_config.yaml`).

### CAN Interface Configuration

```yaml
can_interface:
  interface: pcan          # CAN interface type
  channel: PCAN_USBBUS1    # PCAN channel
  bitrate: 500000          # CAN bitrate
```

### Node Configuration

```yaml
nodes:
  - node_id: 1
    name: "BMS_Controller"
    sdo_timeout: 1.0

    sdo_operations:
      - name: "battery_voltage"
        index: 0x2000
        subindex: 0x01
        operation: read        # read or write
        data_type: float32     # uint8, int8, uint16, int16, uint32, int32, float32, float64, string
        size: 4                # Size in bytes
        description: "Battery Pack Voltage"
        poll_interval: 0.5     # Polling interval in seconds
        log_enabled: true      # Enable data logging
        unit: "V"              # Display unit
        min_value: 0           # Optional: minimum expected value
        max_value: 100         # Optional: maximum expected value
```

### Supported Data Types

| Type | Size | Description |
|------|------|-------------|
| `uint8` | 1 | Unsigned 8-bit integer |
| `int8` | 1 | Signed 8-bit integer |
| `uint16` | 2 | Unsigned 16-bit integer |
| `int16` | 2 | Signed 16-bit integer |
| `uint32` | 4 | Unsigned 32-bit integer |
| `int32` | 4 | Signed 32-bit integer |
| `float32` | 4 | 32-bit floating point |
| `float64` | 8 | 64-bit floating point |
| `string` | var | Variable length string |

### Logging Configuration

```yaml
logging:
  enabled: true
  file_path: "logs/canopen_data.log"
  format: "csv"           # csv or json
  buffer_size: 100        # Buffer before flush
  flush_interval: 5.0     # Flush interval in seconds
```

## API Endpoints

### REST API

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/status` | GET | System status |
| `/api/nodes` | GET | All nodes data |
| `/api/nodes/{id}` | GET | Specific node data |
| `/api/nodes/{id}/values/{name}` | GET | Specific value |
| `/api/nodes/{id}/values/{name}/history` | GET | Value history |
| `/api/write` | POST | Write a value |
| `/api/config` | GET | Configuration summary |

### WebSocket

Connect to `/ws` for real-time updates.

**Message Types:**
- `initial`: Initial full data on connection
- `full_update`: Periodic full data update
- `update`: Single value update
- `write`: Write request from client
- `ping`/`pong`: Keep-alive

## Web Dashboard Features

- **Overview Cards**: Battery voltage, current, SoC, SoH with sparkline charts
- **Cell Voltages**: Individual cell monitoring with visual indicators
- **Temperature Monitoring**: Temperature sensors with status indicators
- **Controls**: Toggle switches and input fields for writable parameters
- **Values Table**: Complete data view with filtering and status
- **Real-time Updates**: WebSocket-based live data streaming

## Development

### Running Tests

```bash
pip install pytest pytest-asyncio httpx
pytest tests/
```

### Adding New SDO Operations

1. Edit `config/sdo_config.yaml`
2. Add new operation under the appropriate node
3. Restart the application

## Troubleshooting

### No CAN Connection

- Verify PCAN driver is installed
- Check USB connection
- Ensure correct channel in configuration
- Use simulation mode for testing: `--simulation`

### WebSocket Disconnections

- Check network stability
- Increase ping timeout in browser
- Check server logs for errors

### Data Not Updating

- Verify SDO indices match device
- Check poll intervals
- Review error counts in dashboard
- Enable verbose logging: `--verbose`

## License

MIT License
