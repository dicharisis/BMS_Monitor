"""
Thread-safe data store for CANopen SDO values.
Provides concurrent read/write access to SDO data from multiple threads.
"""

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Callable
from datetime import datetime
from collections import deque, OrderedDict
import json
import csv
import os


@dataclass
class BitDefinition:
    """Defines how one or more contiguous bits in a decomposed value are interpreted."""
    bit: int              # starting bit position
    name: str
    description: str = ""
    values: Dict[int, Any] = field(default_factory=dict)  # {raw_val: mapped_val}
    factor: float = 1.0
    num_bits: int = 1     # number of contiguous bits (1 = single-bit, >1 = multi-bit field)


@dataclass
class DecomposedBitValue:
    """Runtime state of a decomposed bit field (single or multi-bit)."""
    bit: int
    name: str
    description: str
    bit_value: int = 0          # extracted raw value from the bit field
    assigned_value: Any = 0     # value mapped from extracted value
    factor: float = 1.0
    computed_value: float = 0.0  # assigned_value * factor (logged)
    num_bits: int = 1           # number of contiguous bits in this field

    def to_dict(self) -> Dict:
        return {
            "bit": self.bit,
            "num_bits": self.num_bits,
            "name": self.name,
            "description": self.description,
            "bit_value": self.bit_value,
            "assigned_value": self.assigned_value,
            "factor": self.factor,
            "computed_value": self.computed_value,
        }


@dataclass
class SDOValue:
    """Represents a single SDO value with metadata."""
    name: str
    index: int
    subindex: int
    value: Any = None
    raw_value: bytes = b''
    data_type: str = "uint32"
    size: int = 4
    description: str = ""
    unit: str = ""
    scale: float = 1.0
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    operation: str = "read"  # read or write
    poll_interval: float = 1.0
    log_enabled: bool = False
    last_update: Optional[datetime] = None
    last_error: Optional[str] = None
    error_count: int = 0
    read_count: int = 0
    write_count: int = 0
    category: str = ""
    log_group: str = ""
    data_decompose: List[BitDefinition] = field(default_factory=list)
    decomposed_values: List[DecomposedBitValue] = field(default_factory=list)

    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        result = {
            "name": self.name,
            "index": hex(self.index),
            "subindex": hex(self.subindex),
            "value": self.value,
            "scaled_value": self.get_scaled_value(),
            "data_type": self.data_type,
            "description": self.description,
            "unit": self.unit,
            "operation": self.operation,
            "poll_interval": self.poll_interval,
            "last_update": self.last_update.isoformat() if self.last_update else None,
            "last_error": self.last_error,
            "error_count": self.error_count,
            "read_count": self.read_count,
            "write_count": self.write_count,
            "min_value": self.min_value,
            "max_value": self.max_value,
            "category": self.category,
            "log_group": self.log_group,
        }
        if self.decomposed_values:
            result["decomposed"] = [dv.to_dict() for dv in self.decomposed_values]
        return result

    def get_scaled_value(self) -> Any:
        """Get the value with scale applied."""
        if self.value is None:
            return None
        if isinstance(self.value, (int, float)) and self.scale != 1.0:
            return self.value * self.scale
        return self.value

    def decompose_value(self) -> List[DecomposedBitValue]:
        """Decompose the current uint value into bit fields."""
        if not self.data_decompose or self.value is None:
            return []

        raw_int = int(self.value)
        results = []
        for bit_def in self.data_decompose:
            mask = (1 << bit_def.num_bits) - 1
            bit_val = (raw_int >> bit_def.bit) & mask
            assigned = bit_def.values.get(bit_val, bit_val)
            computed = assigned * bit_def.factor

            dv = DecomposedBitValue(
                bit=bit_def.bit,
                name=bit_def.name,
                description=bit_def.description,
                bit_value=bit_val,
                assigned_value=assigned,
                factor=bit_def.factor,
                computed_value=computed,
                num_bits=bit_def.num_bits,
            )
            results.append(dv)

        self.decomposed_values = results
        return results


@dataclass
class NodeData:
    """Represents all data for a single CANopen node."""
    node_id: int
    name: str
    device_category: str = ""
    sdo_timeout: float = 1.0
    values: Dict[str, SDOValue] = field(default_factory=dict)
    is_connected: bool = False
    last_communication: Optional[datetime] = None

    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization."""
        return {
            "node_id": self.node_id,
            "name": self.name,
            "device_category": self.device_category,
            "is_connected": self.is_connected,
            "last_communication": self.last_communication.isoformat() if self.last_communication else None,
            "values": {k: v.to_dict() for k, v in self.values.items()}
        }


class DataLogger:
    """Handles logging of SDO data to files."""

    def __init__(self, file_path: str, format: str = "csv",
                 buffer_size: int = 100, flush_interval: float = 5.0):
        self.file_path = file_path
        self.format = format
        self.buffer_size = buffer_size
        self.flush_interval = flush_interval
        self.buffer: List[Dict] = []
        self.lock = threading.Lock()
        self.last_flush = time.time()
        self._ensure_log_directory()

    def _ensure_log_directory(self):
        """Ensure the log directory exists."""
        log_dir = os.path.dirname(self.file_path)
        if log_dir and not os.path.exists(log_dir):
            os.makedirs(log_dir)

    def log(self, node_id: int, sdo_value: SDOValue,
            timestamp: Optional[datetime] = None):
        """Add a log entry to the buffer.

        When *timestamp* is provided (e.g. a shared group timestamp) that value
        is used for all entries produced by this call instead of ``datetime.now()``.
        """
        ts = timestamp if timestamp is not None else datetime.now()
        entry = {
            "timestamp": ts.isoformat(),
            "node_id": node_id,
            "name": sdo_value.name,
            "index": hex(sdo_value.index),
            "subindex": hex(sdo_value.subindex),
            "value": sdo_value.value,
            "scaled_value": sdo_value.get_scaled_value(),
            "unit": sdo_value.unit,
            "operation": sdo_value.operation,
        }

        with self.lock:
            self.buffer.append(entry)

            # If this value has decomposed bits, log each bit separately
            if sdo_value.decomposed_values:
                for dv in sdo_value.decomposed_values:
                    bit_entry = {
                        "timestamp": ts.isoformat(),
                        "node_id": node_id,
                        "name": f"{sdo_value.name}.{dv.name}",
                        "index": hex(sdo_value.index),
                        "subindex": hex(sdo_value.subindex),
                        "value": dv.bit_value,
                        "scaled_value": dv.computed_value,
                        "unit": "",
                        "operation": sdo_value.operation,
                    }
                    self.buffer.append(bit_entry)

            if len(self.buffer) >= self.buffer_size or \
               (time.time() - self.last_flush) >= self.flush_interval:
                self._flush()

    def _flush(self):
        """Flush the buffer to file."""
        if not self.buffer:
            return

        if self.format == "csv":
            self._flush_csv()
        else:
            self._flush_json()

        self.buffer.clear()
        self.last_flush = time.time()

    def _flush_csv(self):
        """Flush buffer to CSV file."""
        file_exists = os.path.exists(self.file_path)
        with open(self.file_path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=self.buffer[0].keys())
            if not file_exists:
                writer.writeheader()
            writer.writerows(self.buffer)

    def _flush_json(self):
        """Flush buffer to JSON lines file."""
        with open(self.file_path, "a", encoding="utf-8") as f:
            for entry in self.buffer:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def flush_now(self):
        """Force flush the buffer immediately."""
        with self.lock:
            self._flush()


class DataStore:
    """
    Thread-safe data store for all CANopen SDO values.
    Provides concurrent access from the CANopen thread and web server.
    """

    def __init__(self):
        self._lock = threading.RLock()
        self._nodes: Dict[int, NodeData] = {}
        self._subscribers: List[Callable[[int, str, SDOValue], None]] = []
        self._history: Dict[str, deque] = {}  # name -> deque of (timestamp, value)
        self._history_max_len = 1000
        self._logger: Optional[DataLogger] = None
        self._logging_enabled = False
        self._log_all_sdo = False

        # Log-group support: values sharing the same log_group are flushed
        # together with a single shared timestamp once every member of the
        # group has been updated in the current polling cycle.
        # _group_members  : group_name -> frozenset of value names
        # _group_node_ids : group_name -> {value_name: node_id}
        # _group_buffer   : group_name -> {value_name: SDOValue} (current cycle)
        self._group_members: Dict[str, set] = {}
        self._group_node_ids: Dict[str, Dict[str, int]] = {}
        self._group_buffer: Dict[str, Dict[str, 'SDOValue']] = {}

    def configure_logging(self, enabled: bool, file_path: str = "logs/canopen_data.log",
                         format: str = "csv", buffer_size: int = 100,
                         flush_interval: float = 5.0, log_all_sdo: bool = False):
        """Configure data logging.

        When log_all_sdo is True every SDO operation is logged regardless of
        the individual log_enabled flag on each sdo_operations entry.
        When False (default) only entries with log_enabled: true are logged.
        """
        self._logging_enabled = enabled
        self._log_all_sdo = log_all_sdo
        if enabled:
            self._logger = DataLogger(file_path, format, buffer_size, flush_interval)

    def add_node(self, node_id: int, name: str, device_category: str = "",
                 sdo_timeout: float = 1.0) -> NodeData:
        """Add a new node to the data store."""
        with self._lock:
            node = NodeData(node_id=node_id, name=name,
                           device_category=device_category,
                           sdo_timeout=sdo_timeout)
            self._nodes[node_id] = node
            return node

    def get_node(self, node_id: int) -> Optional[NodeData]:
        """Get a node by ID."""
        with self._lock:
            return self._nodes.get(node_id)

    def add_sdo_value(self, node_id: int, sdo_value: SDOValue):
        """Add an SDO value definition to a node."""
        with self._lock:
            if node_id not in self._nodes:
                raise ValueError(f"Node {node_id} not found")
            self._nodes[node_id].values[sdo_value.name] = sdo_value
            # Initialize history for this value
            history_key = f"{node_id}:{sdo_value.name}"
            self._history[history_key] = deque(maxlen=self._history_max_len)

            # Register in log group if specified
            if sdo_value.log_group:
                group = sdo_value.log_group
                if group not in self._group_members:
                    self._group_members[group] = set()
                    self._group_node_ids[group] = {}
                    self._group_buffer[group] = {}
                self._group_members[group].add(sdo_value.name)
                self._group_node_ids[group][sdo_value.name] = node_id

    def update_value(self, node_id: int, name: str, value: Any,
                    raw_value: bytes = b'', error: Optional[str] = None):
        """Update an SDO value. Thread-safe."""
        with self._lock:
            if node_id not in self._nodes:
                return
            node = self._nodes[node_id]
            if name not in node.values:
                return

            sdo_value = node.values[name]
            sdo_value.value = value
            sdo_value.raw_value = raw_value
            sdo_value.last_update = datetime.now()

            if error:
                sdo_value.last_error = error
                sdo_value.error_count += 1
            else:
                sdo_value.last_error = None
                if sdo_value.operation == "read":
                    sdo_value.read_count += 1
                else:
                    sdo_value.write_count += 1

            # Decompose value into bits if configured
            if sdo_value.data_decompose and error is None:
                sdo_value.decompose_value()

            # Update node communication status
            node.is_connected = error is None
            if error is None:
                node.last_communication = datetime.now()

            # Store in history
            history_key = f"{node_id}:{name}"
            if history_key in self._history:
                self._history[history_key].append((datetime.now(), value))

            # Log if enabled: respect log_all_sdo override or per-value log_enabled
            should_log = self._log_all_sdo or sdo_value.log_enabled
            if self._logging_enabled and self._logger and should_log and error is None:
                if sdo_value.log_group:
                    # Buffer this value; flush the whole group once every member
                    # has been updated in the current polling cycle.
                    group = sdo_value.log_group
                    self._group_buffer[group][sdo_value.name] = sdo_value
                    if self._group_members[group].issubset(
                            self._group_buffer[group].keys()):
                        # All group members ready – log with a single shared ts
                        shared_ts = datetime.now()
                        for member_name, member_sv in self._group_buffer[group].items():
                            member_nid = self._group_node_ids[group][member_name]
                            self._logger.log(member_nid, member_sv,
                                             timestamp=shared_ts)
                        self._group_buffer[group].clear()
                else:
                    self._logger.log(node_id, sdo_value)

            # Notify subscribers
            for callback in self._subscribers:
                try:
                    callback(node_id, name, sdo_value)
                except Exception:
                    pass

    def get_value(self, node_id: int, name: str) -> Optional[SDOValue]:
        """Get an SDO value by node ID and name."""
        with self._lock:
            if node_id not in self._nodes:
                return None
            return self._nodes[node_id].values.get(name)

    def set_write_value(self, node_id: int, name: str, value: Any) -> bool:
        """Set a value to be written. Returns True if successful."""
        with self._lock:
            if node_id not in self._nodes:
                return False
            node = self._nodes[node_id]
            if name not in node.values:
                return False
            sdo_value = node.values[name]
            if sdo_value.operation != "write":
                return False
            sdo_value.value = value
            return True

    def get_all_values(self, node_id: Optional[int] = None) -> Dict:
        """Get all values, optionally filtered by node ID."""
        with self._lock:
            if node_id is not None:
                if node_id not in self._nodes:
                    return {}
                return self._nodes[node_id].to_dict()
            return {nid: node.to_dict() for nid, node in self._nodes.items()}

    def get_categories(self, node_id: Optional[int] = None) -> List[str]:
        """Get ordered list of unique categories across all SDO values."""
        with self._lock:
            categories = OrderedDict()
            nodes = self._nodes.values()
            if node_id is not None and node_id in self._nodes:
                nodes = [self._nodes[node_id]]
            for node in nodes:
                for sdo_value in node.values.values():
                    cat = sdo_value.category or "Uncategorized"
                    categories[cat] = True
            return list(categories.keys())

    def get_values_by_category(self, node_id: int) -> Dict[str, List[Dict]]:
        """Get values grouped by category for a node."""
        with self._lock:
            if node_id not in self._nodes:
                return {}
            result = OrderedDict()
            for sdo_value in self._nodes[node_id].values.values():
                cat = sdo_value.category or "Uncategorized"
                if cat not in result:
                    result[cat] = []
                result[cat].append(sdo_value.to_dict())
            return result

    def get_read_values(self, node_id: int) -> List[SDOValue]:
        """Get all read operation values for a node."""
        with self._lock:
            if node_id not in self._nodes:
                return []
            return [v for v in self._nodes[node_id].values.values()
                    if v.operation == "read"]

    def get_write_values(self, node_id: int) -> List[SDOValue]:
        """Get all write operation values for a node."""
        with self._lock:
            if node_id not in self._nodes:
                return []
            return [v for v in self._nodes[node_id].values.values()
                    if v.operation == "write"]

    def get_history(self, node_id: int, name: str,
                   limit: int = 100) -> List[tuple]:
        """Get value history for a specific SDO value."""
        with self._lock:
            history_key = f"{node_id}:{name}"
            if history_key not in self._history:
                return []
            history = list(self._history[history_key])
            return history[-limit:]

    def subscribe(self, callback: Callable[[int, str, SDOValue], None]):
        """Subscribe to value updates."""
        with self._lock:
            self._subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[int, str, SDOValue], None]):
        """Unsubscribe from value updates."""
        with self._lock:
            if callback in self._subscribers:
                self._subscribers.remove(callback)

    def get_nodes(self) -> List[int]:
        """Get list of all node IDs."""
        with self._lock:
            return list(self._nodes.keys())

    def flush_logs(self):
        """Force flush any pending log entries."""
        if self._logger:
            self._logger.flush_now()


# Global data store instance
data_store = DataStore()
