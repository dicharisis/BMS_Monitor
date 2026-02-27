"""
EDS (Electronic Data Sheet) parser for CANopen devices.

Parses .eds files (INI-format) and extracts the object dictionary,
mapping CANopen data types to the internal types used by sdo_config.yaml.
"""

import configparser
import re
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# CANopen data-type codes → (internal_name, byte_size)
# ---------------------------------------------------------------------------
CANOPEN_DATA_TYPES: Dict[int, Tuple[str, int]] = {
    0x0001: ("uint8",   1),   # BOOLEAN
    0x0002: ("int8",    1),   # INTEGER8
    0x0003: ("int16",   2),   # INTEGER16
    0x0004: ("int32",   4),   # INTEGER32
    0x0005: ("uint8",   1),   # UNSIGNED8
    0x0006: ("uint16",  2),   # UNSIGNED16
    0x0007: ("uint32",  4),   # UNSIGNED32
    0x0008: ("float32", 4),   # REAL32
    0x0009: ("string",  0),   # VISIBLE_STRING  (variable length)
    0x000A: ("string",  0),   # OCTET_STRING
    0x000B: ("string",  0),   # UNICODE_STRING
    0x000F: ("string",  0),   # DOMAIN
    0x0010: ("int32",   3),   # INTEGER24  → widened to int32
    0x0011: ("float64", 8),   # REAL64
    0x0015: ("int64",   5),   # INTEGER40  → widened to int64
    0x0016: ("int64",   6),   # INTEGER48
    0x0017: ("int64",   7),   # INTEGER56
    0x0018: ("int64",   8),   # INTEGER64
    0x0019: ("uint32",  3),   # UNSIGNED24 → widened to uint32
    0x001B: ("uint64",  5),   # UNSIGNED40 → widened to uint64
    0x001C: ("uint64",  6),   # UNSIGNED48
    0x001D: ("uint64",  7),   # UNSIGNED56
    0x001E: ("uint64",  8),   # UNSIGNED64
}

# CANopen object types
OBJECT_TYPES: Dict[int, str] = {
    0x00: "NULL",
    0x01: "DOMAIN",
    0x02: "DEFTYPE",
    0x03: "DEFSTRUCT",
    0x05: "DEFVAL",
    0x07: "VAR",
    0x08: "ARRAY",
    0x09: "RECORD",
}

# AccessType → internal name
ACCESS_MAP: Dict[str, str] = {
    "ro":    "read",
    "wo":    "write",
    "rw":    "readwrite",
    "rwr":   "read",
    "rww":   "write",
    "const": "read",
}

# Section-name patterns
_OBJ_RE = re.compile(r"^([0-9A-Fa-f]{4})$")
_SUB_RE = re.compile(r"^([0-9A-Fa-f]{4})sub([0-9A-Fa-f]+)$", re.IGNORECASE)

# Subindex-0 meta-names to strip from RECORD/ARRAY
_META_SUB0_NAMES = {
    "highest sub-index supported",
    "number of mapped objects",
    "number of receive pdos",
    "number of transmit pdos",
    "highest subindex supported",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_int(value: Optional[str]) -> Optional[int]:
    """Parse a decimal or 0x-prefixed hex string; return None on failure."""
    if not value:
        return None
    v = value.strip()
    try:
        return int(v, 16) if v.lower().startswith("0x") else int(v)
    except (ValueError, TypeError):
        return None


def _parse_default(raw: str, data_type: str) -> Any:
    """Convert an EDS DefaultValue string to a typed Python value."""
    if not raw or not raw.strip():
        return None
    raw = raw.strip()
    try:
        if data_type in ("float32", "float64"):
            return float(raw)
        if data_type == "string":
            return raw
        parsed = _parse_int(raw)
        return parsed if parsed is not None else raw
    except (ValueError, TypeError):
        return raw


# ---------------------------------------------------------------------------
# Main parser
# ---------------------------------------------------------------------------

def parse_eds(content: str) -> dict:
    """
    Parse an EDS file and return a structured representation.

    Returns
    -------
    {
        "file_info":   { key: value, ... },
        "device_info": { key: value, ... },
        "objects": [
            {
                "index":       <int>,
                "index_hex":   "0xNNNN",
                "name":        <str>,
                "object_type": "VAR" | "ARRAY" | "RECORD",
                "subindices": [
                    {
                        "subindex":     <int>,
                        "subindex_hex": "0xNN",
                        "name":         <str>,
                        "data_type":    <str>,   # e.g. "uint32"
                        "size":         <int>,   # bytes
                        "access":       "read" | "write" | "readwrite",
                        "default_value": <Any>,
                        "pdo_mapping":   <bool>,
                    },
                    ...
                ],
            },
            ...
        ],
    }
    """
    cfg = configparser.RawConfigParser()
    cfg.optionxform = str  # keep original casing

    # EDS files sometimes have duplicate keys; RawConfigParser handles that
    # gracefully (last value wins).
    try:
        cfg.read_string(content)
    except configparser.Error as exc:
        raise ValueError(f"Cannot parse EDS file: {exc}") from exc

    result: dict = {"file_info": {}, "device_info": {}, "objects": []}

    # ---- metadata sections -------------------------------------------------
    for section_name, target in (("FileInfo", "file_info"), ("DeviceInfo", "device_info")):
        if cfg.has_section(section_name):
            for k, v in cfg.items(section_name):
                result[target][k] = v

    # ---- collect object / subindex sections --------------------------------
    # objects_raw: {index_int: {name, object_type, subindices: {sub_int: {...}}}}
    objects_raw: Dict[int, dict] = {}

    for section in cfg.sections():
        obj_m = _OBJ_RE.match(section)
        sub_m = _SUB_RE.match(section)

        if obj_m:
            index = int(section, 16)
            obj_type_raw = _parse_int(cfg.get(section, "ObjectType", fallback="0x07")) or 0x07
            obj_type = OBJECT_TYPES.get(obj_type_raw, "VAR")
            name = cfg.get(section, "ParameterName", fallback=f"Object_{section}")

            if index not in objects_raw:
                objects_raw[index] = {"name": name, "object_type": obj_type, "subindices": {}}
            else:
                objects_raw[index]["name"] = name
                objects_raw[index]["object_type"] = obj_type

            # VAR objects are their own sub-0
            if obj_type == "VAR":
                dt_raw = _parse_int(cfg.get(section, "DataType", fallback="0x0007")) or 0x0007
                data_type, size = CANOPEN_DATA_TYPES.get(dt_raw, ("uint32", 4))
                access = ACCESS_MAP.get(
                    cfg.get(section, "AccessType", fallback="ro").lower().strip(), "read"
                )
                default_raw = cfg.get(section, "DefaultValue", fallback="")
                pdo = cfg.get(section, "PDOMapping", fallback="0").strip() == "1"
                objects_raw[index]["subindices"][0] = {
                    "subindex": 0,
                    "name": name,
                    "data_type": data_type,
                    "size": size,
                    "access": access,
                    "default_value": _parse_default(default_raw, data_type),
                    "pdo_mapping": pdo,
                }

        elif sub_m:
            index = int(sub_m.group(1), 16)
            subindex = int(sub_m.group(2), 16)

            if index not in objects_raw:
                objects_raw[index] = {
                    "name": f"Object_{sub_m.group(1)}",
                    "object_type": "RECORD",
                    "subindices": {},
                }

            dt_raw = _parse_int(cfg.get(section, "DataType", fallback="0x0007")) or 0x0007
            data_type, size = CANOPEN_DATA_TYPES.get(dt_raw, ("uint32", 4))
            sub_name = cfg.get(section, "ParameterName", fallback=f"Sub_{subindex}")
            access = ACCESS_MAP.get(
                cfg.get(section, "AccessType", fallback="ro").lower().strip(), "read"
            )
            default_raw = cfg.get(section, "DefaultValue", fallback="")
            pdo = cfg.get(section, "PDOMapping", fallback="0").strip() == "1"

            objects_raw[index]["subindices"][subindex] = {
                "subindex": subindex,
                "name": sub_name,
                "data_type": data_type,
                "size": size,
                "access": access,
                "default_value": _parse_default(default_raw, data_type),
                "pdo_mapping": pdo,
            }

    # ---- build output list -------------------------------------------------
    for index in sorted(objects_raw):
        raw = objects_raw[index]
        obj_type = raw["object_type"]
        subindices_dict = raw["subindices"]

        # For RECORD/ARRAY, drop sub-0 "Highest Sub-index Supported" meta entry
        subs = sorted(subindices_dict.values(), key=lambda s: s["subindex"])
        if obj_type in ("RECORD", "ARRAY") and len(subs) > 1:
            subs = [
                s for s in subs
                if not (s["subindex"] == 0 and s["name"].lower() in _META_SUB0_NAMES)
            ]

        if not subs:
            continue  # skip empty objects

        obj_dict = {
            "index":       index,
            "index_hex":   f"0x{index:04X}",
            "name":        raw["name"],
            "object_type": obj_type,
            "subindices": [
                {
                    "subindex":      s["subindex"],
                    "subindex_hex":  f"0x{s['subindex']:02X}",
                    "name":          s["name"],
                    "data_type":     s["data_type"],
                    "size":          s["size"],
                    "access":        s["access"],
                    "default_value": s["default_value"],
                    "pdo_mapping":   s["pdo_mapping"],
                }
                for s in subs
            ],
        }
        result["objects"].append(obj_dict)

    return result
