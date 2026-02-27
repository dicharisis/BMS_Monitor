"""
CANopen SDO Client Thread.
Handles SDO read/write operations based on YAML configuration.
"""

import threading
import time
import struct
import logging
from typing import Dict, Any, Optional, List
from dataclasses import dataclass
from datetime import datetime

import yaml

try:
    import canopen
    CANOPEN_AVAILABLE = True
except ImportError:
    CANOPEN_AVAILABLE = False
    canopen = None

from .data_store import DataStore, SDOValue, BitDefinition, data_store

logger = logging.getLogger(__name__)


@dataclass
class SDOTask:
    """Represents a scheduled SDO operation."""
    name: str
    node_id: int
    index: int
    subindex: int
    operation: str
    data_type: str
    size: int
    poll_interval: float
    next_poll: float = 0.0
    pending_write: bool = False
    write_value: Any = None


class DataTypeConverter:
    """Converts between raw bytes and Python types."""

    TYPE_FORMATS = {
        "uint8": ("<B", 1),
        "int8": ("<b", 1),
        "uint16": ("<H", 2),
        "int16": ("<h", 2),
        "uint32": ("<I", 4),
        "int32": ("<i", 4),
        "uint64": ("<Q", 8),
        "int64": ("<q", 8),
        "float32": ("<f", 4),
        "float64": ("<d", 8),
    }

    @classmethod
    def decode(cls, raw_data: bytes, data_type: str) -> Any:
        """Decode raw bytes to Python value."""
        if data_type == "string":
            # Decode string, strip null bytes
            return raw_data.rstrip(b'\x00').decode('utf-8', errors='replace')

        if data_type in cls.TYPE_FORMATS:
            fmt, size = cls.TYPE_FORMATS[data_type]
            if len(raw_data) >= size:
                return struct.unpack(fmt, raw_data[:size])[0]
        return None

    @classmethod
    def encode(cls, value: Any, data_type: str, size: int) -> bytes:
        """Encode Python value to raw bytes."""
        if data_type == "string":
            encoded = str(value).encode('utf-8')
            return encoded[:size].ljust(size, b'\x00')

        if data_type in cls.TYPE_FORMATS:
            fmt, _ = cls.TYPE_FORMATS[data_type]
            return struct.pack(fmt, value)
        return b''


class CANopenSDOClient(threading.Thread):
    """
    CANopen SDO Client that runs in a separate thread.
    Performs periodic SDO reads and handles write requests.
    """

    def __init__(self, config_path: str, store: DataStore = None,
                 simulation_mode: bool = False):
        super().__init__(daemon=True)
        self.config_path = config_path
        self.store = store or data_store
        self.simulation_mode = simulation_mode
        self._stop_event = threading.Event()
        self._network: Optional['canopen.Network'] = None
        self._nodes: Dict[int, Any] = {}
        self._tasks: List[SDOTask] = []
        self._config: Dict = {}
        self._write_queue: List[tuple] = []  # (node_id, name, value)
        self._write_lock = threading.Lock()
        self._min_sdo_interval: float = 0.015  # 15 ms default
        self._last_sdo_time: float = 0.0  # timestamp of last SDO transaction

        # Simulation state
        self._sim_values: Dict[str, Any] = {}

    def load_config(self) -> bool:
        """Load configuration from YAML file."""
        try:
            with open(self.config_path, 'r') as f:
                self._config = yaml.safe_load(f)
            logger.info(f"Loaded configuration from {self.config_path}")
            return True
        except Exception as e:
            logger.error(f"Failed to load configuration: {e}")
            return False

    @staticmethod
    def _parse_data_decompose(decompose_config: List[Dict]) -> List[BitDefinition]:
        """Parse data_decompose configuration into BitDefinition objects."""
        bit_defs = []
        for item in decompose_config:
            values_raw = item.get('values', {})
            # Ensure keys are integers (YAML may parse them as int already)
            values = {int(k): v for k, v in values_raw.items()}
            bit_def = BitDefinition(
                bit=item['bit'],
                name=item['name'],
                description=item.get('description', ''),
                values=values,
                factor=item.get('factor', 1.0),
                num_bits=item.get('num_bits', 1),
            )
            bit_defs.append(bit_def)
        return bit_defs

    def _setup_data_store(self):
        """Set up the data store with configured SDO values."""
        # Load minimum SDO interval from config (default 15 ms)
        self._min_sdo_interval = self._config.get('min_sdo_interval', 0.015)
        logger.info(f"Minimum SDO interval: {self._min_sdo_interval * 1000:.1f} ms")

        # Configure logging
        log_config = self._config.get('logging', {})
        log_all_sdo = log_config.get('log_all_sdo', False)
        self.store.configure_logging(
            enabled=log_config.get('enabled', True),
            file_path=log_config.get('file_path', 'logs/canopen_data.log'),
            format=log_config.get('format', 'csv'),
            buffer_size=log_config.get('buffer_size', 100),
            flush_interval=log_config.get('flush_interval', 5.0),
            log_all_sdo=log_all_sdo,
        )
        if log_all_sdo:
            logger.info("SDO logging: ALL operations will be logged (log_all_sdo=true)")
        else:
            logger.info("SDO logging: only operations with log_enabled: true will be logged")

        # Set up nodes and SDO values
        for node_config in self._config.get('nodes', []):
            node_id = node_config['node_id']
            node_name = node_config.get('name', f'Node_{node_id}')
            device_category = node_config.get('device_category', '')
            sdo_timeout = node_config.get('sdo_timeout', 1.0)

            # Add node to data store
            self.store.add_node(node_id, node_name, device_category, sdo_timeout)

            # Add SDO values
            for sdo_config in node_config.get('sdo_operations', []):
                # Parse data_decompose if present
                decompose_defs = []
                if 'data_decompose' in sdo_config:
                    decompose_defs = self._parse_data_decompose(
                        sdo_config['data_decompose']
                    )

                sdo_value = SDOValue(
                    name=sdo_config['name'],
                    index=sdo_config['index'],
                    subindex=sdo_config['subindex'],
                    data_type=sdo_config.get('data_type', 'uint32'),
                    size=sdo_config.get('size', 4),
                    description=sdo_config.get('description', ''),
                    unit=sdo_config.get('unit', ''),
                    scale=sdo_config.get('scale', 1.0),
                    min_value=sdo_config.get('min_value'),
                    max_value=sdo_config.get('max_value'),
                    operation=sdo_config.get('operation', 'read'),
                    poll_interval=sdo_config.get('poll_interval', 1.0),
                    log_enabled=sdo_config.get('log_enabled', False),
                    category=sdo_config.get('category', ''),
                    log_group=sdo_config.get('log_group', ''),
                    data_decompose=decompose_defs,
                )

                # Set default value for write operations
                if sdo_value.operation == 'write':
                    sdo_value.value = sdo_config.get('default_value')

                self.store.add_sdo_value(node_id, sdo_value)

                # Create SDO task for scheduling
                task = SDOTask(
                    name=sdo_config['name'],
                    node_id=node_id,
                    index=sdo_config['index'],
                    subindex=sdo_config['subindex'],
                    operation=sdo_config.get('operation', 'read'),
                    data_type=sdo_config.get('data_type', 'uint32'),
                    size=sdo_config.get('size', 4),
                    poll_interval=sdo_config.get('poll_interval', 1.0),
                )
                self._tasks.append(task)

                # Initialize simulation values
                if self.simulation_mode:
                    key = f"{node_id}:{sdo_config['name']}"
                    default = sdo_config.get('default_value', 0)
                    self._sim_values[key] = default

        logger.info(f"Configured {len(self._tasks)} SDO tasks")

    def _connect_can(self) -> bool:
        """Connect to CAN interface."""
        if self.simulation_mode:
            logger.info("Running in simulation mode - no CAN connection")
            return True

        if not CANOPEN_AVAILABLE:
            logger.error("canopen library not available")
            return False

        try:
            can_config = self._config.get('can_interface', {})
            interface = can_config.get('interface', 'pcan')
            channel = can_config.get('channel', 'PCAN_USBBUS1')
            bitrate = can_config.get('bitrate', 500000)

            self._network = canopen.Network()
            self._network.connect(interface=interface, channel=channel,
                                 bitrate=bitrate)
            logger.info(f"Connected to CAN interface: {interface}:{channel}")

            # Add nodes to network
            for node_config in self._config.get('nodes', []):
                node_id = node_config['node_id']
                node = self._network.add_node(node_id)
                self._nodes[node_id] = node
                logger.info(f"Added node {node_id} to network")

            return True
        except Exception as e:
            logger.error(f"Failed to connect to CAN interface: {e}")
            return False

    def _disconnect_can(self):
        """Disconnect from CAN interface."""
        if self._network:
            try:
                self._network.disconnect()
                logger.info("Disconnected from CAN interface")
            except Exception as e:
                logger.error(f"Error disconnecting from CAN: {e}")

    def _sdo_read(self, task: SDOTask) -> tuple:
        """Perform SDO read operation. Returns (value, raw_data, error)."""
        if self.simulation_mode:
            return self._simulate_read(task)

        try:
            node = self._nodes.get(task.node_id)
            if not node:
                return None, b'', f"Node {task.node_id} not found"

            # Perform SDO read
            raw_data = node.sdo.upload(task.index, task.subindex)
            value = DataTypeConverter.decode(raw_data, task.data_type)

            return value, raw_data, None
        except Exception as e:
            return None, b'', str(e)

    def _sdo_write(self, task: SDOTask, value: Any) -> Optional[str]:
        """Perform SDO write operation. Returns error message or None."""
        if self.simulation_mode:
            return self._simulate_write(task, value)

        try:
            node = self._nodes.get(task.node_id)
            if not node:
                return f"Node {task.node_id} not found"

            # Encode value
            raw_data = DataTypeConverter.encode(value, task.data_type, task.size)

            # Perform SDO write
            node.sdo.download(task.index, task.subindex, raw_data)
            return None
        except Exception as e:
            return str(e)

    def _simulate_read(self, task: SDOTask) -> tuple:
        """Simulate SDO read for testing without hardware."""
        import random

        key = f"{task.node_id}:{task.name}"

        # Generate realistic simulated values based on name/type
        if 'voltage' in task.name.lower():
            if 'cell' in task.name.lower():
                value = random.uniform(3200, 4100)  # mV
            else:
                value = random.uniform(48, 56)  # V
        elif 'current' in task.name.lower():
            value = random.uniform(-50, 100)  # A
        elif 'temperature' in task.name.lower():
            value = random.uniform(200, 350)  # 0.1 C -> 20-35 C
        elif 'soc' in task.name.lower() or 'state_of_charge' in task.name.lower():
            # Slowly discharge
            current = self._sim_values.get(key, 85)
            value = max(0, current - random.uniform(0, 0.1))
            self._sim_values[key] = value
        elif 'soh' in task.name.lower() or 'state_of_health' in task.name.lower():
            value = 98
        elif 'error' in task.name.lower():
            value = 0
        elif 'device_type' in task.name.lower():
            value = 0x00020192
        elif 'enable' in task.name.lower():
            value = self._sim_values.get(key, 0)
        elif 'status' in task.name.lower() or 'fault' in task.name.lower():
            # Simulate a status register with some bits set
            value = self._sim_values.get(key, None)
            if value is None:
                # Random initial status: charging active + communication ok
                value = random.choice([0b10000001, 0b10000011, 0b10000101, 0b00000000])
                self._sim_values[key] = value
            else:
                # Occasionally toggle a bit
                if random.random() < 0.05:
                    bit_to_toggle = random.randint(0, 7)
                    value = value ^ (1 << bit_to_toggle)
                    self._sim_values[key] = value
        else:
            # Use stored or default value
            value = self._sim_values.get(key, 0)

        # Convert to integer for integer types
        if task.data_type in ['uint8', 'int8', 'uint16', 'int16', 'uint32', 'int32']:
            value = int(value)

        raw_data = DataTypeConverter.encode(value, task.data_type, task.size)
        return value, raw_data, None

    def _simulate_write(self, task: SDOTask, value: Any) -> Optional[str]:
        """Simulate SDO write for testing without hardware."""
        key = f"{task.node_id}:{task.name}"
        self._sim_values[key] = value
        logger.debug(f"Simulated write: {key} = {value}")
        return None

    def _wait_sdo_interval(self):
        """Wait until at least min_sdo_interval has elapsed since last SDO."""
        elapsed = time.time() - self._last_sdo_time
        remaining = self._min_sdo_interval - elapsed
        if remaining > 0:
            time.sleep(remaining)

    def queue_write(self, node_id: int, name: str, value: Any):
        """Queue a write operation to be executed in the CANopen thread."""
        with self._write_lock:
            self._write_queue.append((node_id, name, value))

    def _process_write_queue(self):
        """Process pending write operations."""
        with self._write_lock:
            writes = self._write_queue.copy()
            self._write_queue.clear()

        for node_id, name, value in writes:
            # Find the task
            for task in self._tasks:
                if task.node_id == node_id and task.name == name:
                    if task.operation == 'write':
                        self._wait_sdo_interval()
                        error = self._sdo_write(task, value)
                        self._last_sdo_time = time.time()
                        self.store.update_value(node_id, name, value, error=error)
                        if error:
                            logger.error(f"Write failed for {name}: {error}")
                        else:
                            logger.info(f"Write successful: {name} = {value}")
                    break

    def run(self):
        """Main thread loop - execute SDO operations."""
        if not self.load_config():
            logger.error("Failed to load configuration, stopping")
            return

        self._setup_data_store()

        if not self._connect_can():
            logger.error("Failed to connect to CAN, stopping")
            return

        logger.info("CANopen SDO Client started")

        try:
            while not self._stop_event.is_set():
                current_time = time.time()

                # Process any pending write requests
                self._process_write_queue()

                # Check each task for due operations
                for task in self._tasks:
                    if current_time >= task.next_poll:
                        if task.operation == 'read':
                            # Enforce minimum interval between SDO requests
                            self._wait_sdo_interval()
                            # Perform read
                            value, raw_data, error = self._sdo_read(task)
                            self._last_sdo_time = time.time()
                            self.store.update_value(
                                task.node_id, task.name, value,
                                raw_value=raw_data, error=error
                            )
                            if error:
                                logger.debug(f"Read error {task.name}: {error}")

                        # Schedule next poll
                        task.next_poll = current_time + task.poll_interval

                # Small sleep to prevent busy-waiting
                time.sleep(0.01)

        except Exception as e:
            logger.error(f"CANopen thread error: {e}")
        finally:
            self._disconnect_can()
            self.store.flush_logs()
            logger.info("CANopen SDO Client stopped")

    def stop(self):
        """Stop the CANopen client thread."""
        logger.info("Stopping CANopen SDO Client...")
        self._stop_event.set()

    def is_running(self) -> bool:
        """Check if the client is running."""
        return self.is_alive() and not self._stop_event.is_set()
